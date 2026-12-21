"""Checks that work without text: land cover, climate zone, terrain relief and water type at a possible place.

Each check compares what a clue says (a word in its label, or the relief, water and biome attributes the
model filled in) with a cited source at the place. Sources and thresholds: data/nature.toml.
"""

from __future__ import annotations

import math
import struct
import zlib
from dataclasses import dataclass, field
from datetime import date

import numpy as np

from geosint import refdata, text
from geosint.models import CANT_CHECK, CONFLICT, MATCH, NOT_FOUND, Clue
from geosint.net import Net

EARTH_M_PER_DEG = 111_320.0


@dataclass
class Outcome:
    engine: str  # landcover, climate, terrain, water
    clue: str
    clue_ids: list[int]
    source: str
    check: str
    result: str  # MATCH, CONFLICT, NOT FOUND, CAN'T CHECK
    cached: bool = False
    detail: dict = field(default_factory=dict)


def cfg() -> dict:
    return refdata.load("nature.toml")


# -- clue reading ------------------------------------------------------------------

def clue_words(c: Clue) -> set[str]:
    vals = [c.label, *(str(v) for k, v in c.attrs.items() if k in ("relief", "water", "biome", "season"))]
    return {w for v in vals for w in text.plain_words(v)}


def landcover_wanted(clues: list[Clue]) -> dict[int, list[int]]:
    """WorldCover class code -> 1-based ids of the clues that name it."""
    classes = cfg()["landcover"]["class"]
    out: dict[int, list[int]] = {}
    for i, c in enumerate(clues, start=1):
        if c.kind == "text":
            continue
        ws = clue_words(c)
        for code, k in classes.items():
            if ws & set(k["words"]):
                out.setdefault(int(code), []).append(i)
    return out


def attr_clues(clues: list[Clue], attr: str) -> dict[str, list[int]]:
    """Attribute value (relief, water, biome) -> ids of the clues that give it."""
    out: dict[str, list[int]] = {}
    for i, c in enumerate(clues, start=1):
        v = str(c.attrs.get(attr) or "").strip().lower()
        if v:
            out.setdefault(v, []).append(i)
    return out


# -- land cover: ESA WorldCover cloud-optimised GeoTIFF, read by HTTP ranges ---------------

def _tile_name(lat: float, lon: float, step: int) -> tuple[str, float, float]:
    la, lo = math.floor(lat / step) * step, math.floor(lon / step) * step
    name = f"{'N' if la >= 0 else 'S'}{abs(la):02d}{'E' if lo >= 0 else 'W'}{abs(lo):03d}"
    return name, la, lo


def float_predictor(raw: bytes, rows: int, cols: int) -> np.ndarray:
    """Undo the TIFF floating-point predictor (Technical Note 3): per row, bytes are differenced and stored
    as byte planes, most significant first."""
    b = np.cumsum(np.frombuffer(raw, dtype=np.uint8).reshape(rows, 4 * cols), axis=1, dtype=np.uint8)
    planes = b.reshape(rows, 4, cols).transpose(0, 2, 1)  # (row, pixel, byte MSB..LSB)
    return np.ascontiguousarray(planes).view(">f4").reshape(rows, cols).astype(np.float32)


class _Tiff:
    """Just enough of a tiled, deflate-compressed, little-endian classic TIFF: 8-bit classes (WorldCover,
    Sentinel-2 SCL) and 32-bit float heights with the floating-point predictor (Copernicus DEM)."""

    def __init__(self, net: Net, url: str, engine: str = "landcover"):
        self.net, self.url, self.cached, self.engine = net, url, True, engine
        head = self._get(0, 65535)
        if not head:
            self.ok = False
            return
        if head[:4] != b"II*\x00":
            raise ValueError("not a little-endian classic TIFF")
        off = struct.unpack("<I", head[4:8])[0]
        n = struct.unpack("<H", head[off:off + 2])[0]
        tags = {}
        for i in range(n):
            tag, typ, cnt, val = struct.unpack("<HHII", head[off + 2 + 12 * i: off + 14 + 12 * i])
            tags[tag] = (typ, cnt, val)
        self.width, self.height = tags[256][2], tags[257][2]
        self.tw, self.th = tags[322][2], tags[323][2]
        self.bits = tags.get(258, (0, 0, 8))[2]
        self.predictor = tags.get(317, (0, 0, 1))[2]
        if tags[259][2] not in (8, 32946) or (self.bits, self.predictor) not in ((8, 1), (8, 2), (32, 1), (32, 3)):
            raise ValueError("unsupported compression, sample size or predictor")
        self.dtype = np.uint8 if self.bits == 8 else np.float32
        self.offsets = self._longs(head, *tags[324][1:])
        self.counts = self._longs(head, *tags[325][1:])
        self.across = math.ceil(self.width / self.tw)
        self.ok = True

    def _get(self, a: int, b: int) -> bytes:
        data, cached = self.net.range_bytes(self.url, a, b, engine=self.engine)
        self.cached &= cached
        return data

    def _longs(self, head: bytes, count: int, offset: int) -> list[int]:
        raw = head[offset: offset + 4 * count] if offset + 4 * count <= len(head) else self._get(offset, offset + 4 * count - 1)
        return list(struct.unpack(f"<{count}I", raw))

    def tile(self, tx: int, ty: int) -> np.ndarray:
        i = ty * self.across + tx
        raw = zlib.decompress(self._get(self.offsets[i], self.offsets[i] + self.counts[i] - 1))
        if self.bits == 8:
            t = np.frombuffer(raw, dtype=np.uint8).reshape(self.th, self.tw)
            return np.cumsum(t, axis=1, dtype=np.uint8) if self.predictor == 2 else t  # predictor 2: horizontal differences
        if self.predictor == 1:
            return np.frombuffer(raw, dtype="<f4").reshape(self.th, self.tw)
        return float_predictor(raw, self.th, self.tw)

    def window(self, col0: int, row0: int, col1: int, row1: int) -> np.ndarray:
        col0, row0 = max(0, col0), max(0, row0)
        col1, row1 = min(self.width, col1), min(self.height, row1)
        out = np.zeros((row1 - row0, col1 - col0), dtype=self.dtype)
        for ty in range(row0 // self.th, (row1 - 1) // self.th + 1):
            for tx in range(col0 // self.tw, (col1 - 1) // self.tw + 1):
                t = self.tile(tx, ty)
                y0, x0 = ty * self.th, tx * self.tw
                ys, ye = max(row0, y0), min(row1, y0 + self.th)
                xs, xe = max(col0, x0), min(col1, x0 + self.tw)
                out[ys - row0: ye - row0, xs - col0: xe - col0] = t[ys - y0: ye - y0, xs - x0: xe - x0]
        return out


def landcover_shares(net: Net, lat: float, lon: float, radius_m: float | None = None) -> tuple[dict[int, float], bool]:
    """Share of each WorldCover class in the square of +-radius around the point. {} when there is no tile."""
    c = cfg()["landcover"]
    radius_m = radius_m or c["radius_m"]
    step = int(c["tile_deg"])
    name, la, lo = _tile_name(lat, lon, step)
    tif = _Tiff(net, c["url"].format(tile=name))
    if not tif.ok:
        return {}, tif.cached
    dlat = radius_m / EARTH_M_PER_DEG
    dlon = radius_m / (EARTH_M_PER_DEG * max(0.1, math.cos(math.radians(lat))))
    px = tif.width / step
    col0, col1 = int((lon - dlon - lo) * px), int((lon + dlon - lo) * px) + 1
    row0, row1 = int((la + step - lat - dlat) * px), int((la + step - lat + dlat) * px) + 1
    win = tif.window(col0, row0, col1, row1)  # one tile file only: a place within radius of a tile edge reads less
    vals, counts = np.unique(win[win > 0], return_counts=True)
    total = counts.sum()
    return ({int(v): float(n) / total for v, n in zip(vals, counts, strict=True)} if total else {}), tif.cached


def check_landcover(net: Net, clues: list[Clue], lat: float, lon: float) -> list[Outcome]:
    wanted = landcover_wanted(clues)
    if not wanted:
        return []
    c = cfg()["landcover"]
    try:
        shares, cached = landcover_shares(net, lat, lon)
    except Exception as exc:  # noqa: BLE001 - a failed read leaves the clues unchecked
        return [Outcome("landcover", c["class"][str(k)]["name"], ids, "ESA WorldCover", f"land cover not readable ({type(exc).__name__})", CANT_CHECK)
                for k, ids in wanted.items()]
    out = []
    km = c["radius_m"] / 1000
    for code, ids in wanted.items():
        k = c["class"][str(code)]
        share = shares.get(code, 0.0)
        if not shares:
            res, chk = CANT_CHECK, "no land cover map here"
        elif share >= c["present"]:
            res, chk = MATCH, f"{k['name']}: {share:.0%} of the area within {km:g} km"
        elif k["absent_fails"]:
            res, chk = CONFLICT, f"no {k['name']} within {km:g} km"
        else:
            res, chk = CANT_CHECK, f"little {k['name']} within {km:g} km ({share:.1%}); it can be too small for a 10 m map"
        out.append(Outcome("landcover", k["name"], ids, "ESA WorldCover", chk, res, cached,
                           {"share": round(share, 4), "class": code}))
    return out


# -- climate: Köppen-Geiger from 30 years of monthly means --------------------------------

def koppen(t: list[float], p: list[float], lat: float) -> str:
    """Köppen-Geiger class from 12 monthly mean temperatures (°C) and precipitation sums (mm).

    Peel, Finlayson, McMahon 2007, table 1. Summer is April-September in the north, October-March in the south.
    """
    tann, pann = sum(t) / 12, sum(p)
    north = lat >= 0
    summer = [3, 4, 5, 6, 7, 8] if north else [9, 10, 11, 0, 1, 2]
    winter = [m for m in range(12) if m not in summer]
    ps = sum(p[m] for m in summer)
    psdry, pswet = min(p[m] for m in summer), max(p[m] for m in summer)
    pwdry, pwwet = min(p[m] for m in winter), max(p[m] for m in winter)
    tmax, tmin = max(t), min(t)
    pthr = 2 * tann + (28 if ps >= 0.7 * pann else 0 if pann - ps >= 0.7 * pann else 14)
    if tmax < 10:
        return "EF" if tmax < 0 else "ET"
    if pann < 10 * pthr:
        return ("BW" if pann < 5 * pthr else "BS") + ("h" if tann >= 18 else "k")
    if tmin >= 18:
        pdry = min(p)
        return "Af" if pdry >= 60 else "Am" if pdry >= 100 - pann / 25 else "Aw"
    hot = sum(1 for x in t if x >= 10)
    third = "a" if tmax >= 22 else "b" if hot >= 4 else "d" if tmin < -38 else "c"
    second = "s" if psdry < 40 and psdry < pwwet / 3 else "w" if pwdry < pswet / 10 else "f"
    return ("C" if tmin > 0 else "D") + second + third


def climate_class(net: Net, lat: float, lon: float) -> tuple[str, bool]:
    c = cfg()["climate"]
    e = net.request("GET", c["url"], params={
        "latitude": f"{lat:.2f}", "longitude": f"{lon:.2f}", "start_date": c["start"], "end_date": c["end"],
        "daily": "temperature_2m_mean,precipitation_sum", "timezone": "UTC"}, engine="climate", timeout=120)
    d = (e.get("json") or {}).get("daily") or {}
    days, temps, rain = d.get("time") or [], d.get("temperature_2m_mean") or [], d.get("precipitation_sum") or []
    if not days:
        return "", e["cached"]
    tsum, tn, psum = [0.0] * 12, [0] * 12, [0.0] * 12
    years = set()
    for day, tv, pv in zip(days, temps, rain, strict=False):
        m = date.fromisoformat(day).month - 1
        years.add(day[:4])
        if tv is not None:
            tsum[m] += tv
            tn[m] += 1
        if pv is not None:
            psum[m] += pv
    if not all(tn):
        return "", e["cached"]
    n = max(1, len(years))
    return koppen([tsum[m] / tn[m] for m in range(12)], [psum[m] / n for m in range(12)], lat), e["cached"]


def check_climate(net: Net, clues: list[Clue], lat: float, lon: float) -> list[Outcome]:
    biomes = attr_clues(clues, "biome")
    table = cfg()["climate"]["biome"]
    biomes = {b: ids for b, ids in biomes.items() if b in table}
    if not biomes:
        return []
    try:
        kg, cached = climate_class(net, lat, lon)
    except Exception as exc:  # noqa: BLE001
        return [Outcome("climate", f"{b} vegetation", ids, "ERA5 climate", f"climate data not available ({type(exc).__name__})", CANT_CHECK)
                for b, ids in biomes.items()]
    out = []
    for b, ids in biomes.items():
        if not kg:
            out.append(Outcome("climate", f"{b} vegetation", ids, "ERA5 climate", "no climate data here", CANT_CHECK, cached))
            continue
        ok = any(kg.startswith(x) for x in table[b])
        out.append(Outcome("climate", f"{b} vegetation", ids, "Köppen-Geiger from ERA5 1991-2020",
                           f"climate zone {kg}" + ("" if ok else f": doesn't match {b} vegetation"), MATCH if ok else CONFLICT, cached,
                           {"koppen": kg}))
    return out


# -- terrain: relief from elevation tiles ---------------------------------------------------

DEM_URL = ("https://copernicus-dem-30m.s3.amazonaws.com/Copernicus_DSM_COG_10_{ns}{la:02d}_00_{ew}{lo:03d}_00_DEM/"
           "Copernicus_DSM_COG_10_{ns}{la:02d}_00_{ew}{lo:03d}_00_DEM.tif")


def dem_window(net: Net, lat: float, lon: float, radius_m: float) -> tuple[np.ndarray, float]:
    """Copernicus DEM GLO-30 heights in the square of +-radius around the point, and metres per pixel.

    One 1° tile; the window is cut at the tile edge. Raises when there is no tile (open sea)."""
    la, lo = math.floor(lat), math.floor(lon)
    url = DEM_URL.format(ns="N" if la >= 0 else "S", la=abs(la), ew="E" if lo >= 0 else "W", lo=abs(lo))
    tif = _Tiff(net, url, engine="dem")
    if not tif.ok:
        raise LookupError("no Copernicus DEM tile here")
    px_lat = tif.height  # pixels per degree of latitude
    px_lon = tif.width
    dlat = radius_m / EARTH_M_PER_DEG
    dlon = radius_m / (EARTH_M_PER_DEG * max(0.1, math.cos(math.radians(lat))))
    col0, col1 = int((lon - dlon - lo) * px_lon), int((lon + dlon - lo) * px_lon) + 1
    row0, row1 = int((la + 1 - lat - dlat) * px_lat), int((la + 1 - lat + dlat) * px_lat) + 1
    return tif.window(col0, row0, col1, row1), EARTH_M_PER_DEG / px_lat


def relief(net: Net, lat: float, lon: float, radius_m: float) -> tuple[float, float, float, str]:
    """(highest - lowest, lowest, highest, source) in metres within radius of the point.

    Copernicus DEM GLO-30 first; AWS Terrain Tiles where it has no tile."""
    try:
        h, m = dem_window(net, lat, lon, radius_m)
        n_y, n_x = h.shape
        yy, xx = np.mgrid[0:n_y, 0:n_x]
        r_px = radius_m / m
        mask = (yy - (n_y - 1) / 2) ** 2 + ((xx - (n_x - 1) / 2) * (n_y / max(1, n_x))) ** 2 <= r_px ** 2
        vals = h[mask] if mask.any() else h.ravel()
        vals = vals[np.isfinite(vals) & (vals > -1000)]
        if vals.size:
            return float(vals.max() - vals.min()), float(vals.min()), float(vals.max()), "Copernicus DEM GLO-30"
    except LookupError:
        pass
    from geosint import terrain

    t = terrain.load(net, lat, lon, radius_m / 2)
    h = t.heights
    n = h.shape[0]
    yy, xx = np.mgrid[0:n, 0:n]
    r_px = radius_m / t.size_m * (n - 1)
    mask = (yy - (n - 1) / 2) ** 2 + (xx - (n - 1) / 2) ** 2 <= r_px ** 2
    vals = h[mask] if mask.any() else h.ravel()
    return float(vals.max() - vals.min()), float(vals.min()), float(vals.max()), "AWS Terrain Tiles"


def check_terrain(net: Net, clues: list[Clue], lat: float, lon: float) -> list[Outcome]:
    rules = cfg()["terrain"]["relief"]
    wanted = {k: ids for k, ids in attr_clues(clues, "relief").items() if k in rules}
    out = []
    for kind, ids in wanted.items():
        rule = rules[kind]
        km = rule["radius_m"] / 1000
        try:
            rel, lo, hi, src = relief(net, lat, lon, rule["radius_m"])
        except Exception as exc:  # noqa: BLE001
            out.append(Outcome("terrain", kind, ids, "elevation tiles", f"elevation not available ({type(exc).__name__})", CANT_CHECK))
            continue
        if kind == "flat":
            res = MATCH if rel < rule["pass_below_m"] else CONFLICT if rel > rule["fail_above_m"] else CANT_CHECK
        else:
            res = MATCH if rel >= rule["pass_m"] else CONFLICT if rel < rule["fail_m"] else CANT_CHECK
        chk = f"height difference {rel:.0f} m within {km:g} km ({lo:.0f} to {hi:.0f} m)"
        chk = {CONFLICT: f"doesn't match {kind}: "}.get(res, "") + chk
        out.append(Outcome("terrain", kind, ids, src, chk, res, detail={"relief_m": round(rel), "min_m": round(lo), "max_m": round(hi)}))
    return out


# -- water type: OpenStreetMap tags ---------------------------------------------------------

def check_water(net: Net, clues: list[Clue], lat: float, lon: float) -> list[Outcome]:
    from geosint.verify import overpass

    w = cfg()["water"]
    wanted = {k: ids for k, ids in attr_clues(clues, "water").items() if k in w["type"]}
    out = []
    for kind, ids in wanted.items():
        rule = w["type"][kind]
        radius = rule.get("radius_m", w["radius_m"])
        try:
            hit, cached = overpass.nearest(net, rule["selectors"], lat, lon, radius)
        except Exception as exc:  # noqa: BLE001
            out.append(Outcome("water", kind, ids, "OpenStreetMap", f"the map query did not answer ({type(exc).__name__})", CANT_CHECK))
            continue
        km = radius / 1000
        if hit:
            d = hit["distance_m"]
            nm = f" ({hit['name']})" if hit.get("name") else ""
            out.append(Outcome("water", kind, ids, "OpenStreetMap", f"{kind}{nm} at {d:.0f} m", MATCH, cached,
                               {"lat": hit["lat"], "lon": hit["lon"], "name": hit.get("name") or kind, "distance_m": round(d)}))
        else:
            out.append(Outcome("water", kind, ids, "OpenStreetMap", f"no {kind} mapped within {km:g} km", NOT_FOUND, cached))
    return out


def check_all(net: Net, clues: list[Clue], lat: float, lon: float) -> list[Outcome]:
    out: list[Outcome] = []
    for fn in (check_terrain, check_landcover, check_climate, check_water):
        out += fn(net, clues, lat, lon)
    return out
