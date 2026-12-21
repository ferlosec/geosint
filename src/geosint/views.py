"""Data for the advanced views, computed from the Result only. Each builder returns None when the
analysis has no data for that view: the view is then hidden, never filled with anything made up.

Used by the web console and the HTML report.
"""

from __future__ import annotations

import math
from typing import Any

from geosint import signals
from geosint.geo import haversine
from geosint.models import CANT_CHECK, CONFLICT, MATCH, NOT_FOUND, Result

TONE = {MATCH: "match", CONFLICT: "conflict", NOT_FOUND: "none", CANT_CHECK: "none"}
HEAT_PX = 160  # side of the heat raster
HEAT_MIN_SIGMA_M = 150.0


# ----------------------------------------------------------------- possible-area heat
def heat_sources(r: Result, checked: bool = True) -> list[dict]:
    """Weighted areas behind the heat: every possible place (weight: its fit after the checks, or the
    model's stated confidence before them) and every GeoCLIP area. lat, lon, sigma_m, weight."""
    out = []
    for c in r.candidates:
        w = c.score if checked and c.score else c.model_confidence
        if w and w > 0:
            out.append({"lat": c.lat, "lon": c.lon, "sigma_m": max(c.radius_m or 0, HEAT_MIN_SIGMA_M), "weight": float(w)})
    for e in r.evidence:
        d = e.detail or {}
        if e.engine == "geoclip" and d.get("lat") is not None and d.get("prob"):
            out.append({"lat": d["lat"], "lon": d["lon"], "sigma_m": max(float(d.get("spread_km") or 2) * 1000, 2000.0),
                        "weight": float(d["prob"])})
    return out


def heat(r: Result, checked: bool = True) -> dict | None:
    """A probability surface over the possible places: bounds, a PNG (RGBA, data URI) and the percent at
    each legend stop. Weights are normalised so the surface sums to 100 %."""
    src = heat_sources(r, checked)
    if not src:
        return None
    import base64
    import io

    import numpy as np
    from PIL import Image

    lat0 = sum(s["lat"] * s["weight"] for s in src) / sum(s["weight"] for s in src)
    lon0 = sum(s["lon"] * s["weight"] for s in src) / sum(s["weight"] for s in src)
    ext = max(max(haversine(lat0, lon0, s["lat"], s["lon"]) + 3 * s["sigma_m"] for s in src), 1000.0)
    dlat = ext / 111_320
    dlon = ext / (111_320 * max(0.05, math.cos(math.radians(lat0))))
    ys = np.linspace(lat0 + dlat, lat0 - dlat, HEAT_PX)
    xs = np.linspace(lon0 - dlon, lon0 + dlon, HEAT_PX)
    gx, gy = np.meshgrid(xs, ys)
    k = math.cos(math.radians(lat0))
    z = np.zeros_like(gx)
    total = sum(s["weight"] for s in src)
    px_m = 2 * ext / HEAT_PX
    for s in src:  # drawn no narrower than two raster cells, so a small area stays visible far out
        sig = max(s["sigma_m"], 2 * px_m)
        d2 = ((gy - s["lat"]) * 111_320) ** 2 + ((gx - s["lon"]) * 111_320 * k) ** 2
        g = np.exp(-d2 / (2 * sig ** 2))
        if g.sum() > 0:
            z += (s["weight"] / total) * g / g.sum()
    if z.max() <= 0:
        return None
    top = float(z.max())
    a = z / top
    rgba = np.zeros((HEAT_PX, HEAT_PX, 4), dtype=np.uint8)
    # one hue (amber), opacity by probability: a soft surface that never hides the map
    rgba[..., 0], rgba[..., 1], rgba[..., 2] = 245, 158, 11
    rgba[..., 3] = (np.clip(a, 0, 1) ** 0.8 * 190).astype(np.uint8)
    buf = io.BytesIO()
    Image.fromarray(rgba, "RGBA").save(buf, "PNG")
    # share of the probability inside each possible place's radius, the number people read
    shares = [{"rank": i, "name": c.name, "pct": round(_mass(src, total, c.lat, c.lon, max(c.radius_m or 0, HEAT_MIN_SIGMA_M)) * 100)}
              for i, c in enumerate(r.candidates[:5], start=1)]
    return {"bounds": [[float(ys[-1]), float(xs[0])], [float(ys[0]), float(xs[-1])]],
            "png": "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode(),
            "shares": shares, "checked": checked}


def _mass(src: list[dict], total: float, lat: float, lon: float, radius_m: float, n: int = 41) -> float:
    """Share of the surface inside a circle: the mixture of Gaussians integrated on a fine local grid."""
    import numpy as np

    k = math.cos(math.radians(lat))
    off = np.linspace(-radius_m, radius_m, n)
    dx, dy = np.meshgrid(off, off)
    inside = dx ** 2 + dy ** 2 <= radius_m ** 2
    cell = (off[1] - off[0]) ** 2
    dens = np.zeros_like(dx)
    for s in src:
        sx = (lon - s["lon"]) * 111_320 * k + dx
        sy = (lat - s["lat"]) * 111_320 + dy
        sig = s["sigma_m"]
        dens += (s["weight"] / total) * np.exp(-(sx ** 2 + sy ** 2) / (2 * sig ** 2)) / (2 * math.pi * sig ** 2)
    return float(min(1.0, (dens * inside).sum() * cell))


# ----------------------------------------------------------------- comparisons
def comparisons(r: Result) -> list[dict]:
    """Every matched comparison with an image: street-level or reference photos, with matched points."""
    out = []
    for e in r.evidence:
        d = e.detail or {}
        if e.engine == "visual" and e.result == MATCH and d.get("thumb"):
            out.append({"title": d.get("name") or e.check, "thumb": d["thumb"], "url": d.get("url", ""), "source": e.source,
                        "distance_m": d.get("distance_m"), "pairs": d.get("pairs") or [], "inliers": d.get("inliers"),
                        "similarity": d.get("clip"), "rank": (e.candidates or [1])[0], "licence": d.get("licence", "")})
    return out


# ----------------------------------------------------------------- skyline
def skyline(r: Result) -> dict | None:
    """The photo's ridge line and the terrain horizon at the fitted heading, with the correlation."""
    for e in sorted(r.evidence, key=lambda e: e.result != MATCH):
        d = e.detail or {}
        if e.engine == "skyline" and d.get("photo") and d.get("terrain"):
            return {"photo": d["photo"], "terrain": d["terrain"], "azimuths": d.get("azimuths") or [], "r": d.get("r"),
                    "heading": d.get("heading"), "fov": d.get("fov"), "result": e.result, "rank": (e.candidates or [1])[0],
                    "check": e.check}
    return None


def camera(r: Result, rank: int = 1) -> dict | None:
    """The camera fix for a place: position, radius, heading, field of view, the features behind it."""
    for e in r.evidence:
        d = e.detail or {}
        if e.engine == "camera" and e.result == MATCH and rank in (e.candidates or [1]):
            return {k: d.get(k) for k in ("lat", "lon", "radius_m", "heading", "fov", "lines", "points", "rms_deg")}
    for e in r.evidence:  # no sight lines: the position where the skyline fits best
        d = e.detail or {}
        if e.engine == "skyline" and e.result == MATCH and rank in (e.candidates or [1]) and d.get("camera"):
            return {**d["camera"], "heading": d.get("heading"), "fov": d.get("fov"), "lines": 0, "points": [], "rms_deg": None}
    return None


def skyline_fits(r: Result, n: int = 3) -> list[dict]:
    """Terrain horizons to draw on the photo: the fit at each possible place, then the region scan's best,
    strongest first, n at most: {"label", "r", "heading", "overlay", "lat", "lon"}."""
    out = []
    for e in r.evidence:
        d = e.detail or {}
        if not d.get("overlay"):
            continue
        if e.engine == "skyline":
            out.append({"label": f"place {(e.candidates or [1])[0]}", "r": d.get("r"), "heading": d.get("heading"), "overlay": d["overlay"],
                        "match": e.result == MATCH})
        elif e.engine == "skyline scan":
            out.append({"label": f"scan {d.get('rank_in_scan')}", "r": d.get("r"), "heading": d.get("heading"), "overlay": d["overlay"],
                        "lat": d.get("lat"), "lon": d.get("lon"), "match": bool(d.get("strong"))})
    out.sort(key=lambda x: -(x["r"] or 0))
    return out[:n]


def skyline_svg(sk: dict, w: int = 640, h: int = 220) -> str:
    """Both lines on one chart: terrain horizon (grey) and the photo's ridge (accent), degrees on the side."""
    p, t = sk["photo"], sk["terrain"]
    lo = min(min(p), min(t))
    hi = max(max(p), max(t))
    span = max(hi - lo, 0.5)
    pad = 28

    def path(vals: list[float]) -> str:
        n = len(vals)
        return " ".join(f"{'M' if i == 0 else 'L'}{pad + i * (w - 2 * pad) / max(1, n - 1):.1f},{h - pad - (v - lo) / span * (h - 2 * pad):.1f}"
                        for i, v in enumerate(vals))

    az = sk.get("azimuths") or []
    ticks = ""
    if az:
        for i in (0, len(az) // 2, len(az) - 1):
            x = pad + i * (w - 2 * pad) / max(1, len(az) - 1)
            ticks += f'<text x="{x:.0f}" y="{h - 6}" text-anchor="middle" class="ax">{az[i]:.0f}°</text>'
    return (f'<svg viewBox="0 0 {w} {h}" role="img" aria-label="Skyline: photo ridge line against the terrain horizon" class="gs-chart">'
            f'<line x1="{pad}" y1="{h - pad}" x2="{w - pad}" y2="{h - pad}" class="grid"/>'
            f'<text x="4" y="{pad}" class="ax">+{hi:.1f}°</text><text x="4" y="{h - pad}" class="ax">{lo:.1f}°</text>'
            f'<path d="{path(t)}" class="terrain"/><path d="{path(p)}" class="photo"/>{ticks}</svg>')


# ----------------------------------------------------------------- sun and shadows
def sun(r: Result) -> dict | None:
    """Sun position at the place and time against what the shadows show; None without a shadow check."""
    rows = [e for e in r.evidence if e.engine in ("sun", "time") and (e.detail or {}).get("azimuth") is not None]
    t = r.time
    if not rows and t.sun_azimuth is None:
        return None
    el = next((e for e in rows if (e.detail or {}).get("estimate") is not None), None)
    az = next((e for e in rows if (e.detail or {}).get("expected_azimuth") is not None), None)
    return {
        "azimuth": (el.detail if el else az.detail if az else {}).get("azimuth", t.sun_azimuth),
        "elevation": (el.detail if el else {}).get("elevation", t.sun_elevation),
        "estimate": (el.detail if el else {}).get("estimate", t.estimate_deg),
        "tolerance": (el.detail if el else {}).get("tolerance", t.tolerance_deg),
        "expected_azimuth": (az.detail if az else {}).get("expected_azimuth"),
        "elevation_result": el.result if el else "",
        "azimuth_result": az.result if az else "",
        "window": t.window_local, "date": t.date, "rank": ((el or az).candidates or [1])[0] if (el or az) else 1,
    }


def band_polygons(rects: list[list[float]]) -> list[list[list[list[float]]]]:
    """Sun band rectangles [south, west, north, east] as one multipolygon for the map."""
    return [[[[s, w], [s, e], [n, e], [n, w]]] for s, w, n, e in rects]


def sun_band(r: Result) -> dict | None:
    """The sun band, or what is needed to draw one: {"needs_time": True} when shadows show but no time is known."""
    return r.sun_band or None


# ----------------------------------------------------------------- weather
def weather(r: Result) -> list[dict]:
    """What the photo shows next to the recorded conditions, per possible place."""
    return [{"photo": e.clue, "record": e.check, "result": e.result, "rank": (e.candidates or [1])[0]}
            for e in r.evidence if e.engine == "weather" and e.result in (MATCH, CONFLICT, NOT_FOUND)]


# ----------------------------------------------------------------- source agreement
def agreement(r: Result, places: int = 5) -> dict | None:
    """Rows = possible places, columns = sources (each model, each data source), cells = outcome.

    A model's cell is MATCH when it named the place. A data source's cell is its strongest outcome there.
    """
    cands = r.candidates[:places]
    if not cands:
        return None
    from geosint.clues import catalog

    models = list(dict.fromkeys(p for c in cands for p in c.votes))
    rows_ = signals.rows(r)
    data_sources: list[str] = []
    cells: dict[tuple[int, str], dict] = {}
    for x in rows_:
        for ck in x["checks"]:
            if ck["result"] not in (MATCH, CONFLICT, NOT_FOUND):
                continue
            src = ck["source"] or ck["engine"]
            if src not in data_sources:
                data_sources.append(src)
            for k in ck["candidates"]:
                if not isinstance(k, int) or k > len(cands):
                    continue
                cur = cells.get((k, src))
                order = {CONFLICT: 0, MATCH: 1, NOT_FOUND: 2}
                if cur is None or order[ck["result"]] < order[cur["result"]]:
                    cells[(k, src)] = {"result": ck["result"], "row": x["id"], "text": f"{x['what']}: {ck['check']}"}
    for i, c in enumerate(cands, start=1):
        for m in models:
            if m in c.votes:
                conf, rank = c.votes[m]
                cells[(i, m)] = {"result": MATCH, "row": "", "text": f"named this place, rank {int(rank)}, {round(conf * 100)}%"}
    cols = [{"key": m, "label": catalog.label(m), "model": True} for m in models] + [{"key": s, "label": s, "model": False} for s in data_sources]
    if len(cols) < 2:
        return None
    return {"places": [{"rank": i, "name": c.name, "fit": round(c.score * 100)} for i, c in enumerate(cands, start=1)],
            "cols": cols, "cells": {f"{k[0]}|{k[1]}": v for k, v in cells.items()}}


# ----------------------------------------------------------------- investigation trace
STEP_WORDS = {"provenance": "Read the file", "faces": "Hide faces", "knowledge base": "Score countries", "first": "First read",
              "clues": "Read clues", "candidates": "Find places", "check": "Check places", "photo": "Compare photos",
              "overpass": "Map check", "nature": "Land check", "weather": "Weather check", "sun": "Sun check",
              "skyline": "Skyline check", "streetlevel": "Street photo check", "commons": "Find reference photos",
              "models": "Test model", "geoclip": "GeoCLIP", "geocode": "Look up places", "search": "Search the web"}


def step_words(step: str) -> str:
    """An engine step as words: 'overpass:2' is 'Map check at place 2', 'models:ollama' is 'Test model: ollama'."""
    head, _, tail = step.partition(":")
    words = STEP_WORDS.get(head, head.replace("_", " ").capitalize())
    if not tail:
        return words
    return f"{words} at place {tail}" if tail.isdigit() else f"{words}: {tail}"


def trace(r: Result) -> list[dict]:
    """The investigation, step by step: each step with its time and how it ended, then each query sent
    (readable), what it returned and whether the answer came from the cache."""
    out: list[dict] = []
    for t in r.timings or []:
        try:
            step, secs, ended = t[0], float(t[1]), t[2]
        except (TypeError, IndexError, ValueError):
            continue
        out.append({"kind": "step", "what": step_words(str(step)), "seconds": secs, "ended": ended})
    for q in r.requests or []:
        out.append({"kind": "query", "what": _readable(q), "service": q.get("engine") or "", "status": q.get("status"),
                    "cached": bool(q.get("cached")), "seconds": q.get("ms", 0) / 1000 if q.get("ms") else None})
    return out


def _readable(q: dict) -> str:
    from urllib.parse import parse_qs, urlsplit

    url = str(q.get("url") or "")
    parts = urlsplit(url)
    host = parts.netloc
    qs = parse_qs(parts.query)
    for k in ("q", "query", "search", "data", "srsearch", "text"):
        if qs.get(k):
            v = " ".join(qs[k][0].split())
            return f"{host}: {v[:160]}"
    return f"{q.get('method', 'GET')} {host}{parts.path[:80]}"


# ----------------------------------------------------------------- file analysis
def file_analysis(r: Result) -> dict[str, Any]:
    """Provenance as a list: camera or generator, editing software, platform traces, content credentials."""
    a = r.authenticity
    groups: dict[str, list[dict]] = {}
    for e in a.checks or a.signals:
        groups.setdefault(_file_group(e.clue, e.engine), []).append(
            {"what": e.clue, "found": e.check, "source": e.source, "result": e.result})
    return {"verdict": a.verdict, "generator": a.generator, "vendor": a.vendor, "camera": a.camera, "method": a.method,
            "groups": groups}


def _file_group(clue: str, engine: str) -> str:
    c = clue.lower()
    if "c2pa" in c or "credential" in c or "iptc" in c:
        return "Content credentials"
    if "editor" in c or "edit" in c or "history" in c or "crop" in c:
        return "Editing"
    if "platform" in c or "thumbnail" in c:
        return "Platform traces"
    if "camera" in c or "jpeg" in c or "encoder" in c:
        return "Camera and encoder"
    return "AI generation"


def available(r: Result) -> list[str]:
    """Keys of the advanced views that have data for this result, in tab order."""
    out = []
    if heat_sources(r):
        out.append("heat")
    if comparisons(r) or skyline_fits(r):
        out.append("compare")
    if skyline(r):
        out.append("skyline")
    if sun(r) or r.sun_band:
        out.append("sun")
    if weather(r):
        out.append("weather")
    if agreement(r):
        out.append("agreement")
    if trace(r):
        out.append("trace")
    out.append("file")
    return out


VIEW_LABEL = {"map": "Answer", "heat": "Possible area", "compare": "Photo match", "skyline": "Skyline", "sun": "Sun and shadows",
              "weather": "Weather", "agreement": "Source agreement", "trace": "Trace", "file": "File"}
