"""geosint doctor: is this machine ready? Python, packages, local models, keys, Ollama, data sources, cache.

Each check returns a state and, when something is wrong, the one fix. A key is tested with a real call:
the provider's model list, then one model reads the random test image (never a user photo). Sources are
reached with one plain request each; any answer from the server means it is reachable. Keys are never
printed.
"""

from __future__ import annotations

import importlib.metadata as md
import importlib.util
import random
import re
import sys
import tempfile
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path

from geosint import config, refdata

OK, WARN, BAD, OFF = "ok", "warning", "problem", "not set"


@dataclass
class Check:
    group: str
    name: str
    state: str
    detail: str = ""
    fix: str = ""
    ms: int = 0


def _python() -> list[Check]:
    v = sys.version_info
    ok = v >= (3, 10)
    return [Check("Python", "version", OK if ok else BAD, f"{v.major}.{v.minor}.{v.micro}",
                  "" if ok else "Install Python 3.10 or newer, then reinstall geosint")]


def _requirement(req: str) -> tuple[str, str] | None:
    """('name', 'spec') from a requirement line, None for one that does not apply here."""
    if ";" in req:
        req, marker = req.split(";", 1)
        if "extra ==" in marker:
            return None
        try:
            from packaging.markers import Marker

            if not Marker(marker.strip()).evaluate():
                return None
        except Exception:  # noqa: BLE001 - without packaging, check the requirement anyway
            pass
    m = re.match(r"\s*([A-Za-z0-9_.\-]+)(?:\[[^\]]*\])?\s*(.*)", req)
    return (m.group(1), m.group(2).strip()) if m else None


def _packages() -> list[Check]:
    out = []
    try:
        reqs = md.requires("geosint") or []
    except md.PackageNotFoundError:
        return [Check("Packages", "geosint", BAD, "not installed as a package", "pip install -e . in the geosint folder")]
    for line in reqs:
        r = _requirement(line)
        if r is None:
            continue
        name, spec = r
        try:
            have = md.version(name)
        except md.PackageNotFoundError:
            out.append(Check("Packages", name, BAD, f"missing (needs {spec or 'any version'})", f'pip install "{name}{spec}"'))
            continue
        ok = True
        if spec:
            try:
                from packaging.specifiers import SpecifierSet

                ok = have in SpecifierSet(spec)
            except Exception:  # noqa: BLE001 - without packaging, an installed package counts
                ok = True
        out.append(Check("Packages", name, OK if ok else BAD, have + ("" if ok else f", needs {spec}"),
                         "" if ok else f'pip install --upgrade "{name}{spec}"'))
    return out


def _hf_cached(repo: str, filename: str) -> bool:
    try:
        from huggingface_hub import try_to_load_from_cache

        got = try_to_load_from_cache(repo, filename)
        return isinstance(got, str) and Path(got).is_file()
    except Exception:  # noqa: BLE001
        return False


def _models(cfg: config.Config) -> list[Check]:
    from geosint import faces
    from geosint.clues import geoclip, ocr

    out = [Check("Local models", "face detector (YuNet)", OK if faces.MODEL.is_file() else BAD, str(faces.MODEL.name),
                 "" if faces.MODEL.is_file() else "Reinstall geosint: the face model ships with it, and no analysis runs without it")]
    out.append(Check("Local models", "text reader (RapidOCR)", OK if ocr.available() else BAD, "installed" if ocr.available() else "missing",
                     "" if ocr.available() else 'pip install "rapidocr>=3.4" onnxruntime'))
    if not cfg.geoclip:
        out.append(Check("Local models", "GeoCLIP", OFF, "geoclip = false in the config"))
    elif not geoclip.available():
        out.append(Check("Local models", "GeoCLIP", BAD, "torch or geoclip missing", 'pip install "geoclip>=1.2" torch'))
    else:
        have = _hf_cached(*geoclip.WEIGHTS)
        out.append(Check("Local models", "GeoCLIP", OK if have else WARN,
                         "weights in the local cache" if have else "weights not downloaded yet (about 1.7 GB on the first run)",
                         "" if have else "Run one analysis online, or set geoclip = false"))
    have = importlib.util.find_spec("open_clip") is not None
    out.append(Check("Local models", "photo match (open_clip)", OK if have else BAD, "installed" if have else "missing",
                     "" if have else 'pip install "open_clip_torch>=2.24"'))
    return out


def _ollama(cfg: config.Config, net) -> list[Check]:
    from geosint import hardware
    from geosint.clues import local, providers

    hw = hardware.detect()
    out = [Check("Ollama", "this machine", OK, hw.line())]
    try:
        e = net.request("GET", f"{cfg.ollama_url}/api/version", engine="doctor", cacheable=False, retries=0, timeout=5)
        ver = (e.get("json") or {}).get("version", "")
    except Exception:  # noqa: BLE001
        out.append(Check("Ollama", "server", WARN, f"not running at {cfg.ollama_url}",
                         "Install and start Ollama (https://ollama.com/download), or add a key for a hosted model"))
        return out
    out.append(Check("Ollama", "server", OK, f"version {ver} at {cfg.ollama_url}"))
    vision = providers.ollama_vision(cfg)
    if not vision:
        out.append(Check("Ollama", "vision model", WARN, "no installed model reads images",
                         "Start geosint in a terminal or open the Keys and models drawer: it suggests one for this GPU"))
        return out
    for name in vision[:5]:
        gb = local.spec(cfg, name).size / 1e9
        where = hardware.place(hw, gb)
        light = hardware.light(hw, gb)
        state = OK if light else WARN if where else BAD
        detail = f"{gb:.1f} GB, {hardware.SPEED.get(where, 'does not fit in memory')}" + ("" if light or not where else ", over half the GPU memory")
        fix = "" if light else ("Pick a smaller model in the Keys and models drawer" if where else f"ollama rm {name}, then pick one that fits")
        out.append(Check("Ollama", name, state, detail, fix))
    return out


def _keys(cfg: config.Config, net) -> list[Check]:
    from geosint.clues import catalog

    out = []
    for p in catalog.all_providers():
        if p.api == "ollama":
            continue
        if not cfg.key(p.id):
            out.append(Check("Keys", p.label, OFF, "no key"))
            continue
        t0 = time.monotonic()
        try:
            models = catalog.discover(p, cfg, net)
        except Exception as exc:  # noqa: BLE001 - the reason is shown, never the key
            out.append(Check("Keys", p.label, BAD, f"model list refused: {str(exc)[:100]}",
                             f"Check the {p.label} key (Keys and models drawer, or the environment variable)", round((time.monotonic() - t0) * 1000)))
            continue
        if not models:
            out.append(Check("Keys", p.label, BAD, "the key works but lists no model that reads images", "Use a key with access to a vision model"))
            continue
        got = catalog.test(p, models[0], cfg, net, random.Random())
        ms = round((time.monotonic() - t0) * 1000)
        if got.error:
            out.append(Check("Keys", p.label, BAD, f"{models[0]}: {got.error[:100]}", f"Check the {p.label} key's quota and model access", ms))
        else:
            out.append(Check("Keys", p.label, OK, f"{models[0]} read the test image in {got.ms} ms", "", ms))
    return out


KEYED = {"Mapillary": "mapillary", "TinEye": "tineye"}  # sources that need a key of their own


def sources() -> list[tuple[str, str]]:
    """(name, address) of every data source, taken from the modules and data files that use them."""
    from geosint import streetlevel, terrain
    from geosint.clues import geoclip
    from geosint.report import maps
    from geosint.verify import (
        brands,
        commons,
        geocode,
        landmark,
        nature,
        overture,
        tineye,
        weather,
    )

    nat = refdata.load("nature.toml")

    def tile(u: str) -> str:
        return u.format(z=0, x=0, y=0)

    return [
        ("Nominatim", geocode.URL + "/status"),
        ("Photon", geocode.PHOTON),
        ("Overture Maps", overture.LIST),
        ("Name Suggestion Index", brands.NSI),
        ("Wikidata", landmark.WIKIDATA),
        ("Wikidata Query Service", landmark.SPARQL),
        ("Wikimedia Commons", commons.API),
        ("Open-Meteo (ERA5)", weather.URL),
        ("AWS Terrain Tiles", tile(terrain.ELEVATION)),
        ("Copernicus DEM", nature.DEM_URL.split("/Copernicus_")[0] + "/"),
        ("ESA WorldCover", nat["landcover"]["url"].split("/v200/")[0] + "/"),
        ("Sentinel-2 (Earth Search)", nat["satellite"]["url"].rsplit("/", 1)[0]),
        ("Panoramax", streetlevel.PANORAMAX),
        ("KartaView", streetlevel.KARTAVIEW),
        ("Mapillary", streetlevel.MAPILLARY),
        ("TinEye", tineye.API),
        ("OpenStreetMap tiles", tile(maps.TILE_URL)),
        ("Esri World Imagery", tile(terrain.IMAGERY)),
        ("Hugging Face (GeoCLIP weights)", f"https://huggingface.co/api/models/{geoclip.WEIGHTS[0]}"),
    ]


def _source(net, name: str, url: str) -> Check:
    t0 = time.monotonic()
    try:
        e = net.request("GET", url, engine="doctor", cacheable=False, retries=0, timeout=15)
        st = e.get("status")
    except Exception as exc:  # noqa: BLE001
        return Check("Sources", name, BAD, f"no answer: {type(exc).__name__}", "Check the network or proxy; geosint names this source in the notes when it fails",
                     round((time.monotonic() - t0) * 1000))
    ms = round((time.monotonic() - t0) * 1000)
    if st is None or st >= 500:
        return Check("Sources", name, WARN, f"HTTP {st}: the service has a problem now", "Try again later; its checks show CAN'T CHECK meanwhile", ms)
    if st == 429:
        return Check("Sources", name, WARN, "HTTP 429: rate limited", "Wait a few minutes before the next analysis", ms)
    return Check("Sources", name, OK, f"reachable, HTTP {st}", "", ms)


def _overpass(cfg: config.Config, net) -> Check:
    """The Overpass endpoints geosint tries in turn: reachable when any one answers."""
    from geosint.verify import overpass

    urls = list(dict.fromkeys(u for u, _ in overpass.schedule(cfg.overpass)))
    got = [_source(net, "Overpass API", u) for u in urls]
    up = [u for u, c in zip(urls, got, strict=True) if c.state == OK]
    host = lambda u: u.split("/")[2]  # noqa: E731
    if up:
        down = [host(u) for u in urls if u not in up]
        return Check("Sources", "Overpass API", OK, f"{len(up)} of {len(urls)} endpoints answer" + (f"; no answer from {', '.join(down)}" if down else ""))
    return Check("Sources", "Overpass API", BAD, f"none of {len(urls)} endpoints answers",
                 "Try again later, or list a reachable endpoint as overpass = [...] in config.toml")


def _sources(cfg: config.Config, net) -> list[Check]:
    srcs = [s for s in sources() if s[0] not in KEYED or cfg.key(KEYED[s[0]])]
    with ThreadPoolExecutor(max_workers=6) as pool:
        ov = pool.submit(_overpass, cfg, net)
        out = list(pool.map(lambda s: _source(net, *s), srcs))
    for i, (name, url) in enumerate(srcs):  # a source with no answer is asked once more, alone
        if out[i].state == BAD:
            out[i] = _source(net, name, url)
    out.insert(2, ov.result())
    reached = sum(c.state != BAD for c in out)
    for c in out:
        if c.state == BAD and c.name != "Overpass API":
            c.fix = ("No data source answers: check the network connection or proxy" if not reached else
                     "Only this source has no answer: it is down or blocks this network. Try again later; its checks show CAN'T CHECK meanwhile")
    out += [Check("Sources", name, OFF, "no key (optional)") for name, _ in sources() if name in KEYED and not cfg.key(KEYED[name])]
    return out


def _writable(name: str, folder: Path) -> Check:
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=folder, prefix=".doctor-", delete=True) as fh:
            fh.write(b"ok")
        return Check("Storage", name, OK, str(folder))
    except OSError as exc:
        return Check("Storage", name, BAD, f"{folder}: {exc.strerror or exc}", f"Make {folder} writable, or point GEOSINT_DATA_DIR to a writable folder")


def run(cfg: config.Config, net, offline: bool = False, progress: Callable[[str], None] = lambda _m: None) -> list[Check]:
    """Every check, in order. offline: skip the keys and the sources (no request leaves the machine)."""
    checks = _python()
    progress("packages")
    checks += _packages()
    progress("local models")
    checks += _models(cfg)
    progress("Ollama")
    checks += _ollama(cfg, net)
    if offline or cfg.offline:
        checks.append(Check("Keys", "keys", OFF, "offline: not tested"))
        checks.append(Check("Sources", "data sources", OFF, "offline: not tested"))
    else:
        progress("keys (one real call each)")
        checks += _keys(cfg, net)
        progress("data sources")
        checks += _sources(cfg, net)
    checks.append(_writable("cache", config.cache_dir()))
    checks.append(_writable("cases", config.data_home()))
    return checks


def to_json(checks: list[Check]) -> list[dict]:
    return [asdict(c) for c in checks]


def main(argv: list[str]) -> int:
    import argparse
    import json

    from rich.console import Console
    from rich.table import Table

    from geosint.net import Net

    ap = argparse.ArgumentParser(prog="geosint doctor", description="Check that this machine is ready: Python, packages, models, keys, Ollama, sources, cache")
    ap.add_argument("--offline", action="store_true", help="No network: skip the key calls and the source checks")
    ap.add_argument("--json", action="store_true", help="Print the checks as JSON")
    args = ap.parse_args(argv)
    cfg = config.load()
    net = Net(offline=False)
    con = Console(stderr=args.json, highlight=False)
    with con.status("Checking") as st:
        checks = run(cfg, net, args.offline, lambda m: st.update(f"Checking {m}"))
    net.close()
    if args.json:
        print(json.dumps(to_json(checks), indent=2))
    else:
        colour = {OK: "green", WARN: "yellow", BAD: "red", OFF: "dim"}
        t = Table(show_header=True, header_style="bold", box=None, pad_edge=False)
        for col in ("Group", "Check", "State", "Detail"):
            t.add_column(col)
        for c in checks:
            t.add_row(c.group, c.name, f"[{colour[c.state]}]{c.state}[/]", c.detail)
        con.print(t)
        fixes = [c for c in checks if c.fix and c.state in (BAD, WARN)]
        if fixes:
            con.print("\n[bold]Fixes[/bold]")
            for c in fixes:
                con.print(f"  {c.group} {c.name}: {c.fix}")
        bad = sum(c.state == BAD for c in checks)
        warn = sum(c.state == WARN for c in checks)
        con.print(f"\n{len(checks)} checks, {bad} problem{'s' if bad != 1 else ''}, {warn} warning{'s' if warn != 1 else ''}")
    return 1 if any(c.state == BAD for c in checks) else 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main(sys.argv[1:]))
