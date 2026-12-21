"""Run systems over the benchmark manifest, score them and write the report.

Systems:
  geosint   the full pipeline; a point counts only for FIXED or NARROWED, anything else is an abstention
  top       the same run, its first possible place, never abstaining (for comparison with the baselines)
  vlm       one model call: "where was this taken", its coordinates taken as they are
  geoclip   GeoCLIP's most likely area
"""

from __future__ import annotations

import copy
import json
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from geosint import config
from geosint.bench import dataset, metrics
from geosint.geo import haversine
from geosint.net import Net

SYSTEMS = ("geosint", "top", "vlm", "geoclip")
VLM_PROMPT = (
    'Where was this photo taken? Answer with JSON only: {"place": "<place>, <country>", "lat": <latitude>, "lon": <longitude>}. '
    "Give your best estimate even when unsure."
)
SMOKE = Path("bench") / "smoke"


def _km(lat, lon, it: dataset.Item) -> float | None:
    if lat is None or lon is None:
        return None
    return round(haversine(float(lat), float(lon), it.lat, it.lon) / 1000, 3)


def _base(it: dataset.Item, system: str) -> dict:
    return {"id": it.id, "system": system, "truth_country": it.country, "area": it.area, "continent": it.continent}


def run_geosint(it: dataset.Item, path: Path, cfg: config.Config, net: Net, providers: list[str] | None) -> tuple[dict, dict]:
    from geosint.engine import Engine, Options
    from geosint.inputs import describe

    c = copy.deepcopy(cfg)
    c.exclude_files = frozenset({it.file})
    net.log.clear()
    net.tokens.clear()
    t0 = time.monotonic()
    r = Engine(c, net, provider_names=providers).run(path, describe(path, name=it.name), Options())
    dt = round(time.monotonic() - t0, 1)
    top = r.candidates[0] if r.candidates else None
    point = (r.lat, r.lon) if r.verdict in ("FIXED", "NARROWED") and r.lat is not None else (None, None)
    plat, plon = (r.lat, r.lon) if r.lat is not None else ((top.lat, top.lon) if top else (None, None))
    common = {"runtime_s": dt, "tokens": dict(net.tokens), "requests": sum(1 for e in net.log if not e.get("cached")),
              "text": any(k.kind == "text" for k in r.clues), "verdict": r.verdict, "level": r.level,
              "levels": {k: v.get("pct") for k, v in (r.levels or {}).items()},
              "place_error_km": _km(plat, plon, it), "place_country": (r.country or (top.country if top else "")).upper()}
    g = _base(it, "geosint") | common | {"lat": point[0], "lon": point[1], "error_km": _km(*point, it)}
    t = _base(it, "top") | common | {"lat": plat, "lon": plon, "error_km": _km(plat, plon, it), "levels": {}}
    return g, t


def run_vlm(it: dataset.Item, path: Path, cfg: config.Config, net: Net, provider: str) -> dict:
    from PIL import Image

    from geosint.clues import providers as prov

    net.tokens.clear()
    t0 = time.monotonic()
    img = Image.open(path)
    img.load()
    from geosint.clues import catalog

    model, why = catalog.choose(provider, cfg, net)
    if not model:
        return _base(it, "vlm") | {"lat": None, "lon": None, "error_km": None, "runtime_s": 0.0, "tokens": {}, "error": why}
    o = prov.run(provider, img, cfg, net, model=model, text=VLM_PROMPT, grounded=False)
    d = o.data or {}
    try:
        lat, lon = float(d["lat"]), float(d["lon"])
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        lat = lon = None
    return _base(it, "vlm") | {"lat": lat, "lon": lon, "error_km": _km(lat, lon, it), "runtime_s": round(time.monotonic() - t0, 1),
                               "tokens": dict(net.tokens), "error": o.error}


def run_geoclip(it: dataset.Item, path: Path) -> dict:
    from PIL import Image

    from geosint.clues import geoclip

    t0 = time.monotonic()
    img = Image.open(path)
    img.load()
    areas, _ = geoclip.predict(img)
    lat, lon = (areas[0].lat, areas[0].lon) if areas else (None, None)
    return _base(it, "geoclip") | {"lat": lat, "lon": lon, "error_km": _km(lat, lon, it), "runtime_s": round(time.monotonic() - t0, 1),
                                   "tokens": {}}


def _done(out: Path, system: str) -> set[str]:
    f = out / f"{system}.jsonl"
    if not f.is_file():
        return set()
    return {json.loads(x)["id"] for x in f.read_text("utf-8").splitlines() if x.strip()}


def _append(out: Path, row: dict) -> None:
    with (out / f"{row['system']}.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def run(items: list[dataset.Item], systems: list[str], out: Path, cfg: config.Config, net: Net,
        providers: list[str] | None = None, with_exif: bool = False, image_net: Net | None = None,
        record: Path | None = None, progress: Callable[[str], None] = print) -> None:
    """Run each system on each image, appending to <out>/<system>.jsonl; images already there are skipped (resume)."""
    from geosint.clues import geoclip
    from geosint.clues import providers as prov

    out.mkdir(parents=True, exist_ok=True)
    names = providers or prov.configured(cfg)
    if "geoclip" in systems and not (cfg.vision and geoclip.available()):
        progress("geoclip: not installed (reinstall geosint), not run")
        systems = [s for s in systems if s != "geoclip"]
    if "vlm" in systems and not names:
        progress("vlm: no model provider configured, skipped")
        systems = [s for s in systems if s != "vlm"]
    done = {s: _done(out, s) for s in systems}
    for i, it in enumerate(items, start=1):
        todo = [s for s in systems if it.id not in done[s]]
        if not todo:
            continue
        try:
            path = dataset.fetch(it, image_net or net, with_exif)
        except Exception as exc:  # noqa: BLE001 - a missing image is reported, the run goes on
            progress(f"[{i}/{len(items)}] {it.id} image not available: {exc}")
            continue
        net.log.clear()
        if "geosint" in todo or "top" in todo:
            g, t = run_geosint(it, path, cfg, net, providers)
            for row in (g, t):
                if row["system"] in todo:
                    _append(out, row)
            progress(f"[{i}/{len(items)}] {it.id} {g['verdict']:<16} " + (f"{g['error_km']:.1f} km" if g["error_km"] is not None
                     else f"no point (top place {t['error_km']:.0f} km)" if t["error_km"] is not None else "no place"))
        if "vlm" in todo:
            _append(out, run_vlm(it, path, cfg, net, names[0]))
        if "geoclip" in todo:
            _append(out, run_geoclip(it, path))
        if record is not None:
            net.export(record)


def load(out: Path) -> dict[str, list[dict]]:
    res = {}
    for s in SYSTEMS:
        f = out / f"{s}.jsonl"
        if f.is_file():
            res[s] = [json.loads(x) for x in f.read_text("utf-8").splitlines() if x.strip()]
    return res


def _pct(v) -> str:
    return "-" if v is None else f"{v * 100:.1f}"


def report(out: Path, prices: dict | None = None, meta: dict | None = None) -> tuple[dict, str]:
    """metrics.json and report.md for a run folder."""
    res = load(out)
    th = [str(k) for k in dataset.settings()["metrics"]["thresholds_km"]]
    scores = {s: metrics.summarize(rows, prices) for s, rows in res.items()}
    lines = [f"# geosint benchmark run {out.name}", ""]
    if meta:
        lines += [f"- {k}: {v}" for k, v in meta.items()] + [""]
    lines += ["## Accuracy", "", "Share of all images with a reported point within each distance. An image with no point counts as a miss.", "",
              "| System | Images | " + " | ".join(f"≤{k} km" for k in th) + " | Median km | No point | Seconds/image | Tokens in/out |",
              "|---|---:|" + "---:|" * len(th) + "---:|---:|---:|---:|"]
    for s, m in scores.items():
        med = "-" if m["median_km"] is None else f"{m['median_km']:.0f}"
        tok = f"{m['tokens_in']:.0f} / {m['tokens_out']:.0f}" if m["tokens_in"] is not None else "-"
        lines.append(f"| {s} | {m['images']} | " + " | ".join(_pct(m["within"][k]) for k in th)
                     + f" | {med} | {_pct(m['abstention'])} | {m['runtime_s']:.1f} | {tok} |")
    if "geosint" in scores:
        g = scores["geosint"]
        lines += ["", "## geosint, images with a point only", "",
                  "| Answered | " + " | ".join(f"≤{k} km" for k in th) + " |", "|---:|" + "---:|" * len(th),
                  f"| {g['answered']} | " + " | ".join(_pct(g["within_answered"][k]) for k in th) + " |"]
        if g.get("calibration"):
            lines += ["", "## Calibration of the level percentages", "",
                      "Country: is the place in the right country. City: within 25 km. Street: within 1 km. "
                      "ECE is the mean gap between the stated percentage and the share that was right (0 is perfect).", ""]
            for lv, c in g["calibration"].items():
                lines += [f"### {lv.capitalize()}, ECE {_pct(c['ece'])} points", "", "| Stated | Images | Mean stated | Right |", "|---|---:|---:|---:|"]
                lines += [f"| {b['bin']} | {b['n']} | {_pct(b['stated'])} | {_pct(b['correct'])} |" for b in c["table"] if b["n"]]
                lines.append("")
        rows = res["geosint"]
        for key, title in (("area", "Area type"), ("continent", "Continent"), ("text", "Text read by the model")):
            lines += [f"## {title}, geosint within 25 km", "", "| Group | Images | ≤25 km | No point |", "|---|---:|---:|---:|"]
            lines += [f"| {k} | {v['n']} | {_pct(v['within'])} | {_pct(v['abstention'])} |" for k, v in metrics.by(rows, key, 25).items()]
            lines.append("")
    text = "\n".join(lines).rstrip() + "\n"
    (out / "metrics.json").write_text(json.dumps(scores, indent=1) + "\n", "utf-8")
    (out / "report.md").write_text(text, "utf-8")
    return scores, text


# ---------------------------------------------------------------- CI smoke run
def smoke_items(items: list[dataset.Item], n: int) -> list[dataset.Item]:
    return items[:n]


def smoke_config(cfg: config.Config, model: str) -> config.Config:
    c = replace(copy.deepcopy(cfg), vision=False, geoclip=False, offline=False)
    c.models = dict(c.models) | {"ollama": model}
    return c


def smoke_check(scores: dict, baseline: dict, max_drop: float) -> list[str]:
    """Accuracy drops of more than max_drop points against the recorded baseline."""
    bad = []
    for s, b in baseline.get("scores", {}).items():
        now = scores.get(s)
        if now is None:
            bad.append(f"{s}: no result")
            continue
        for k, v in b["within"].items():
            if v is not None and (now["within"].get(k) or 0) * 100 < v * 100 - max_drop:
                bad.append(f"{s} ≤{k} km: {now['within'][k] * 100:.1f}% (recorded {v * 100:.1f}%)")
    return bad
