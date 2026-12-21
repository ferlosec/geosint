"""Snow seen in the photo, checked against Sentinel-2 near the capture date.

Searches the Earth Search STAC API for Sentinel-2 L2A scenes at the place within a few days of the
capture date, reads the scene classification (SCL) around the place with HTTP range reads of the
cloud-optimised GeoTIFF, and compares the snow share with the clue. Settings and sources: data/nature.toml.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta

import numpy as np

from geosint import text
from geosint.models import CANT_CHECK, CONFLICT, MATCH, Clue
from geosint.net import Net, OfflineMiss
from geosint.verify import nature


def cfg() -> dict:
    return nature.cfg()["satellite"]


def snow_clues(clues: list[Clue]) -> list[int]:
    words = set(cfg()["words"])
    return [i for i, c in enumerate(clues, start=1)
            if c.kind != "text" and words & {w for v in (c.label, *map(str, c.attrs.values())) for w in text.plain_words(v)}]


def utm(lat: float, lon: float, zone: int, south: bool) -> tuple[float, float]:
    """WGS84 to UTM easting and northing (Snyder 1987, Map Projections: A Working Manual, eq. 8-9 to 8-10)."""
    a, f, k0 = 6378137.0, 1 / 298.257223563, 0.9996
    e2 = f * (2 - f)
    ep2 = e2 / (1 - e2)
    phi, lam = math.radians(lat), math.radians(lon)
    lam0 = math.radians(zone * 6 - 183)
    n = a / math.sqrt(1 - e2 * math.sin(phi) ** 2)
    t = math.tan(phi) ** 2
    c = ep2 * math.cos(phi) ** 2
    aa = math.cos(phi) * (lam - lam0)
    m = a * ((1 - e2 / 4 - 3 * e2 ** 2 / 64 - 5 * e2 ** 3 / 256) * phi
             - (3 * e2 / 8 + 3 * e2 ** 2 / 32 + 45 * e2 ** 3 / 1024) * math.sin(2 * phi)
             + (15 * e2 ** 2 / 256 + 45 * e2 ** 3 / 1024) * math.sin(4 * phi)
             - (35 * e2 ** 3 / 3072) * math.sin(6 * phi))
    x = k0 * n * (aa + (1 - t + c) * aa ** 3 / 6 + (5 - 18 * t + t ** 2 + 72 * c - 58 * ep2) * aa ** 5 / 120) + 500000.0
    y = k0 * (m + n * math.tan(phi) * (aa ** 2 / 2 + (5 - t + 9 * c + 4 * c ** 2) * aa ** 4 / 24
                                      + (61 - 58 * t + t ** 2 + 600 * c - 330 * ep2) * aa ** 6 / 720))
    return x, y + (10_000_000.0 if south else 0.0)


def scenes(net: Net, lat: float, lon: float, when: datetime) -> list[dict]:
    s = cfg()
    d = timedelta(days=s["days"])
    body = {"collections": [s["collection"]], "intersects": {"type": "Point", "coordinates": [round(lon, 5), round(lat, 5)]},
            "datetime": f"{(when - d):%Y-%m-%dT00:00:00Z}/{(when + d):%Y-%m-%dT23:59:59Z}", "limit": 20,
            "query": {"eo:cloud_cover": {"lt": s["max_cloud"]}}}
    res = net.request("POST", s["url"], json_body=body, engine="satellite", timeout=60)
    feats = (res.get("json") or {}).get("features") or [] if res.get("status") == 200 else []
    return sorted(feats, key=lambda f: abs((datetime.fromisoformat(f["properties"]["datetime"].replace("Z", "+00:00")).replace(tzinfo=None) - when).total_seconds()))


def scl_window(net: Net, item: dict, lat: float, lon: float, radius_m: float) -> np.ndarray:
    a = item["assets"]["scl"]
    code = int(str(item["properties"].get("proj:code") or item["properties"].get("proj:epsg") or "0").split(":")[-1])
    if not (32601 <= code <= 32660 or 32701 <= code <= 32760):
        raise ValueError(f"unexpected projection EPSG:{code}")
    x, y = utm(lat, lon, code % 100, code >= 32701)
    px, _, x0, _, py, y0 = a["proj:transform"][:6]
    col, row = (x - x0) / px, (y - y0) / py
    r = radius_m / abs(px)
    tif = nature._Tiff(net, a["href"], engine="satellite")
    if not tif.ok:
        raise LookupError("scene file missing")
    return tif.window(int(col - r), int(row - r), int(col + r) + 1, int(row + r) + 1)


def check(net: Net, clues: list[Clue], lat: float, lon: float, when: datetime | None) -> list[nature.Outcome]:
    ids = snow_clues(clues)
    if not ids or when is None:
        return []
    s = cfg()
    label = clues[ids[0] - 1].label
    try:
        found = scenes(net, lat, lon, when)
    except OfflineMiss:
        return [nature.Outcome("satellite", label, ids, "Sentinel-2 L2A", "not in the cache (offline)", CANT_CHECK)]
    except Exception as exc:  # noqa: BLE001 - named in the result; the other checks stand
        return [nature.Outcome("satellite", label, ids, "Sentinel-2 L2A",
                               f"Earth Search did not answer after 3 tries ({type(exc).__name__})", CANT_CHECK)]
    for item in found:
        try:
            w = scl_window(net, item, lat, lon, s["radius_m"])
        except (LookupError, ValueError, KeyError, OfflineMiss):
            continue
        if not w.size:
            continue
        clear = ~np.isin(w, s["unclear"])
        share_clear = float(clear.mean())
        if share_clear < s["min_clear"] and not (w == s["snow_class"]).any():
            continue  # too cloudy to say anything: try the next scene
        snow = float((w[clear] == s["snow_class"]).mean()) if clear.any() else 0.0
        day = item["properties"]["datetime"][:10]
        if snow >= s["present"]:
            return [nature.Outcome("satellite", label, ids, "Sentinel-2 L2A", f"snow on {snow:.0%} of the clear area on {day}", MATCH,
                                   detail={"scene": item["id"], "date": day, "snow": round(snow, 3)})]
        if share_clear >= s["min_clear"] and snow == 0.0:
            return [nature.Outcome("satellite", label, ids, "Sentinel-2 L2A", f"no snow within {s['radius_m']} m on {day} ({share_clear:.0%} clear)",
                                   CONFLICT, detail={"scene": item["id"], "date": day, "snow": 0.0})]
    return [nature.Outcome("satellite", label, ids, "Sentinel-2 L2A", f"no clear scene within {s['days']} days of the capture date", CANT_CHECK)]
