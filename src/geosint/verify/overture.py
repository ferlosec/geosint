"""Overture Maps places and buildings around a point, read from the public GeoParquet release with duckdb.

Overture places include many businesses that OpenStreetMap lacks: a name on a sign is looked up
here as well as on the map. Data: https://docs.overturemaps.org, places CDLA-Permissive-2.0,
buildings ODbL (OpenStreetMap) plus the licences of each source dataset, recorded per row.
Only the rows inside the bounding box are read (parquet row-group statistics on bbox).
"""

from __future__ import annotations

import re
import threading

from geosint import text
from geosint.geo import haversine
from geosint.net import Net

BUCKET = "overturemaps-us-west-2"
LIST = f"https://{BUCKET}.s3.amazonaws.com/?prefix=release/&delimiter=/&list-type=2"
PLACES = "s3://" + BUCKET + "/release/{release}/theme=places/type=place/*"
BUILDINGS = "s3://" + BUCKET + "/release/{release}/theme=buildings/type=building/*"
MAX_ROWS = 5000
NAME_MATCH = 0.8  # text.similar of distinctive name parts, as for map names
_LOCK = threading.Lock()  # one duckdb query at a time: each reads many remote files
_CON = None


def available() -> bool:
    import importlib.util

    return importlib.util.find_spec("duckdb") is not None


def release(net: Net) -> str:
    """The newest Overture release, from the bucket listing."""
    res = net.request("GET", LIST, engine="overture")
    found = re.findall(r"<Prefix>release/([0-9]{4}-[0-9]{2}-[0-9]{2}\.[0-9]+)/</Prefix>", res.get("text") or "")
    if not found:
        raise RuntimeError("no Overture release listed")
    return sorted(found)[-1]


def _con():
    global _CON
    if _CON is None:
        import duckdb

        con = duckdb.connect()
        con.execute("INSTALL httpfs; LOAD httpfs; INSTALL spatial; LOAD spatial;")
        con.execute("SET s3_region='us-west-2'; SET http_timeout=60000; SET http_retries=2;")
        _CON = con
    return _CON


def _box(lat: float, lon: float, radius_m: float) -> tuple[float, float, float, float]:
    import math

    d = radius_m / 111_320
    dl = d / max(0.05, math.cos(math.radians(lat)))
    return round(lon - dl, 5), round(lat - d, 5), round(lon + dl, 5), round(lat + d, 5)


def places(net: Net, lat: float, lon: float, radius_m: float) -> list[dict]:
    """Named places in the box: name, category, brand, lat, lon, licence."""
    rel = release(net)
    w, s, e, n = _box(lat, lon, radius_m)

    def query() -> list[dict]:
        sql = f"""SELECT names."primary", basic_category, brand.names."primary", ST_Y(geometry), ST_X(geometry),
                         sources[1].license
                  FROM read_parquet('{PLACES.format(release=rel)}', hive_partitioning=1)
                  WHERE bbox.xmin >= ? AND bbox.xmax <= ? AND bbox.ymin >= ? AND bbox.ymax <= ? LIMIT {MAX_ROWS}"""
        with _LOCK:
            rows = _con().execute(sql, [w, e, s, n]).fetchall()
        return [{"name": a or "", "category": b or "", "brand": c or "", "lat": d, "lon": f, "licence": g or ""}
                for a, b, c, d, f, g in rows if a]

    return net.cached_call("overture", f"Overture places {rel} {w},{s},{e},{n}", [rel, w, s, e, n], query)


def buildings(net: Net, lat: float, lon: float, radius_m: float) -> list[dict]:
    """Building footprints in the box: outline (lon, lat ring), height, floors, source dataset."""
    rel = release(net)
    w, s, e, n = _box(lat, lon, radius_m)

    def query() -> list[dict]:
        sql = f"""SELECT ST_AsText(geometry), height, num_floors, sources[1].dataset
                  FROM read_parquet('{BUILDINGS.format(release=rel)}', hive_partitioning=1)
                  WHERE bbox.xmin >= ? AND bbox.xmax <= ? AND bbox.ymin >= ? AND bbox.ymax <= ? LIMIT {MAX_ROWS}"""
        with _LOCK:
            rows = _con().execute(sql, [w, e, s, n]).fetchall()
        return [{"wkt": a, "height": b, "floors": c, "source": d or ""} for a, b, c, d in rows]

    return net.cached_call("overture", f"Overture buildings {rel} {w},{s},{e},{n}", [rel, w, s, e, n], query)


def find_names(rows: list[dict], names: list[str], lat: float, lon: float) -> dict[str, dict]:
    """For each name read in the photo, the nearest Overture place whose name or brand matches it."""
    out = {}
    for want in names:
        best = None
        for p in rows:
            score = max(text.similar(want, p["name"]), text.similar(want, p["brand"]) if p["brand"] else 0.0)
            if score < NAME_MATCH:
                continue
            d = haversine(lat, lon, p["lat"], p["lon"])
            if best is None or d < best["distance_m"]:
                best = {**p, "distance_m": round(d), "score": round(score, 2)}
        if best:
            out[want] = best
    return out
