"""geosint bench: build the dataset, run systems on it, score them, and the CI smoke run."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from geosint import config
from geosint.bench import dataset, runner
from geosint.net import Net


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="geosint bench", description="Accuracy benchmark on geotagged Wikimedia Commons photos")
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="Draw a new dataset and write the manifest")
    b.add_argument("--size", type=int, default=dataset.settings()["sample"]["size"])
    b.add_argument("--seed", type=int, default=0)
    b.add_argument("--manifest", type=Path, default=dataset.MANIFEST)
    r = sub.add_parser("run", help="Run systems on the manifest and write the report")
    r.add_argument("--size", type=int, default=0, help="First N images of the manifest (default: all)")
    r.add_argument("--systems", default="geosint,top,vlm,geoclip")
    r.add_argument("--providers", default="", help="Model providers, comma-separated (default: all configured)")
    r.add_argument("--with-exif", action="store_true", help="Use the original files with their metadata (the real-world case)")
    r.add_argument("--out", type=Path, default=None, help="Run folder (default: bench/runs/<date-time>); an existing folder is resumed")
    r.add_argument("--manifest", type=Path, default=dataset.MANIFEST)
    rep = sub.add_parser("report", help="Score a run folder again")
    rep.add_argument("out", type=Path)
    s = sub.add_parser("smoke", help="Replay the recorded smoke run offline and compare with its baseline (CI)")
    s.add_argument("--record", action="store_true", help="Run live and record responses and the baseline")
    s.add_argument("--manifest", type=Path, default=dataset.MANIFEST)
    return p


def _prices() -> dict:
    """[bench.prices] from the config file: provider -> (USD per million input tokens, per million output tokens)."""
    try:
        import tomllib
    except ImportError:  # Python 3.10
        import tomli as tomllib
    f = config.config_dir() / "config.toml"
    data = tomllib.loads(f.read_text("utf-8")) if f.is_file() else {}
    return {k: tuple(v) for k, v in ((data.get("bench") or {}).get("prices") or {}).items()}


def main(argv: list[str]) -> int:
    a = parser().parse_args(argv)
    cfg = config.load()
    if a.cmd == "build":
        items, meta = dataset.build(Net(cache_days=cfg.cache_days), a.size, a.seed)
        dataset.write(items, a.manifest, meta)
        print(f"{len(items)} images -> {a.manifest}  areas {meta['areas']}  continents {meta['continents']}")
        return 0
    if a.cmd == "report":
        _, text = runner.report(a.out, _prices())
        print(text)
        return 0
    items = dataset.read(a.manifest)
    if a.cmd == "run":
        if a.size:
            items = items[: a.size]
        out = a.out or Path("bench") / "runs" / datetime.now().strftime("%Y%m%d-%H%M")
        names = [x.strip() for x in a.providers.split(",") if x.strip()] or None
        net = Net(cache_days=cfg.cache_days)
        runner.run(items, [x.strip() for x in a.systems.split(",") if x.strip()], out, cfg, net, names, a.with_exif)
        _, text = runner.report(out, _prices(), meta={"images": len(items), "providers": ", ".join(names or []) or "all configured",
                                           "models": json.dumps(cfg.models), "metadata": "original" if a.with_exif else "stripped"})
        print(text)
        return 0
    # smoke
    st = dataset.settings()["smoke"]
    items = runner.smoke_items(items, st["size"])
    base_f = runner.SMOKE / "baseline.json"
    out = runner.SMOKE / "run"
    if a.record:
        from geosint.clues import catalog, providers

        model = catalog.choose("ollama", cfg, Net(cache_days=cfg.cache_days))[0] if providers.find_ollama(cfg) else ""
        if not model:
            print("smoke --record needs a local Ollama vision model")
            return 2
        c = runner.smoke_config(cfg, model)
        if out.exists():
            import shutil

            shutil.rmtree(out)
        runner.run(items, ["geosint", "top"], out, c, Net(cache_days=cfg.cache_days), ["ollama"], record=runner.SMOKE / "fixtures")
        scores, _ = runner.report(out)
        base_f.write_text(json.dumps({"model": model, "images": len(items), "scores": scores}, indent=1) + "\n", "utf-8")
        print(f"recorded {len(items)} images with {model}")
        return 0
    if not base_f.is_file():
        print("no recorded smoke run (bench/smoke/baseline.json)")
        return 2
    base = json.loads(base_f.read_text("utf-8"))
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        c = runner.smoke_config(cfg, base["model"])
        net = Net(fixtures=runner.SMOKE / "fixtures", offline=True)
        runner.run(items, ["geosint", "top"], Path(tmp), c, net, ["ollama"], image_net=Net())
        scores, text = runner.report(Path(tmp))
    print(text)
    bad = runner.smoke_check(scores, base, st["max_drop_points"])
    for b in bad:
        print(f"accuracy dropped: {b}", file=sys.stderr)
    return 1 if bad else 0
