"""Skyline match: the ridge line in the photo against the horizon computed from elevation data.

1. The photo: per column, the first strong edge below the sky gives the skyline. Only a skyline with
   real relief (mountains, hills) is used.
2. The place: from the possible place, the highest elevation angle per azimuth out to MAX_DIST_M, from
   AWS Terrain Tiles (terrarium), with Earth curvature and refraction.
3. The match: Pearson correlation of the two shapes over every heading and a few fields of view (from
   the EXIF 35 mm focal length when the file has one). Camera tilt is unknown, so only the shape counts.

Runs only when a clue reports hills or mountains. Measured on 49 local benchmark photos (2026-12-21):
38 passed the photo gate, the fit was strong at the true place once and at a wrong place never; the
correlation at the true place was not better on average. A strong, unique fit is a MATCH. Anything else is NOT FOUND, never a conflict: heading, field of view
and lens distortion are unknown, so a poor fit says nothing against the place. Thresholds are set by
hand, not calibrated.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageFilter

from geosint import terrain
from geosint.net import Net

ZOOM = 11  # terrarium zoom: about 76 m per pixel at the equator
BLOCK = 5  # tiles across, centred on the place
MAX_DIST_M = 40_000
MIN_DIST_M = 150
EYE_M = 2.0
STEP_DEG = 0.5
EARTH_R = 6_371_000.0
REFRACTION = 0.13  # standard terrestrial refraction coefficient
FOVS = (40.0, 55.0, 70.0, 85.0)  # horizontal fields of view tried when the file gives no focal length
WIDTH = 480  # the photo is read at this width
SKY_DIFF = 0.15  # difference from the sky tone at the top of the column (0-1 grey scale) that ends the sky
MIN_PHOTO_RELIEF = 0.06  # skyline height range as a share of the image height: below, no relief to match
MIN_DEM_RELIEF_DEG = 1.0
MATCH_R = 0.9
UNIQUE_GAP = 0.1  # the best heading must beat the best one elsewhere by this much
ROLLS = (-1.0, 0.0, 1.0)  # camera roll in degrees tried: a hand-held photo is rarely level
LOCATE_N = 9  # positions per side searched around the place
LOCATE_MIN_M = 600.0
LOCATE_MAX_M = 4000.0
LOCATE_DROP = 0.01  # positions within this much of the best correlation count in the spread


@dataclass
class Fit:
    r: float
    second: float
    heading: float
    fov: float
    strong: bool
    roll: float = 0.0


def photo_skyline(img: Image.Image) -> tuple[np.ndarray, int] | None:
    """Skyline row per column in pixels at WIDTH (0 at the top) and the image height, or None without relief."""
    w = WIDTH
    h = max(2, round(img.height * w / img.width))
    g = np.asarray(img.convert("L").resize((w, h)).filter(ImageFilter.GaussianBlur(1.5)), dtype=np.float32) / 255
    top = max(1, h // 20)
    sky = np.median(g[:top], axis=0)  # sky tone per column
    rows = np.full(w, np.nan)
    for x in range(w):
        hit = np.nonzero(np.abs(g[top:, x] - sky[x]) > SKY_DIFF)[0]
        if hit.size and hit[0] + top < h * 0.9:
            rows[x] = hit[0] + top
    good = np.isfinite(rows)
    if good.mean() < 0.8 or np.nanmean(g[: max(1, h // 20)]) < 0.35:  # a sky at the top, a line across the photo
        return None
    rows = np.interp(np.arange(w), np.nonzero(good)[0], rows[good])
    rows = np.convolve(np.pad(rows, 3, mode="edge"), np.ones(7) / 7, mode="valid")  # remove single-column spikes
    rel = (np.percentile(rows, 95) - np.percentile(rows, 5)) / h
    return (rows, h) if rel >= MIN_PHOTO_RELIEF else None


def heights(net: Net, lat: float, lon: float, block: int = BLOCK) -> tuple[np.ndarray, float, float, float]:
    """Elevation grid around the place: (heights, metres per pixel, pixel x, pixel y of the place)."""
    fx, fy = terrain._tile_xy(lat, lon, ZOOM)
    x0, y0 = int(fx) - block // 2, int(fy) - block // 2
    rows = []
    for dy in range(block):
        row = []
        for dx in range(block):
            import io

            t = Image.open(io.BytesIO(terrain._cached(net, terrain.ELEVATION.format(z=ZOOM, x=x0 + dx, y=y0 + dy)))).convert("RGB")
            a = np.asarray(t, dtype=np.float64)
            row.append(a[..., 0] * 256 + a[..., 1] + a[..., 2] / 256 - 32768)
        rows.append(np.hstack(row))
    m = terrain.EARTH * math.cos(math.radians(lat)) / (terrain.TILE * 2**ZOOM)
    return np.vstack(rows), m, (fx - x0) * terrain.TILE, (fy - y0) * terrain.TILE


def horizon(grid: np.ndarray, m_px: float, px: float, py: float, max_dist: float = MAX_DIST_M) -> np.ndarray:
    """Highest elevation angle (degrees) per azimuth, 0 = north, clockwise, STEP_DEG apart."""
    az = np.radians(np.arange(0, 360, STEP_DEG))
    dist = np.geomspace(MIN_DIST_M, max_dist, 160)
    xs = px + np.outer(np.sin(az), dist) / m_px
    ys = py - np.outer(np.cos(az), dist) / m_px
    inside = (xs >= 0) & (ys >= 0) & (xs < grid.shape[1] - 1) & (ys < grid.shape[0] - 1)
    z = grid[np.clip(ys.astype(int), 0, grid.shape[0] - 1), np.clip(xs.astype(int), 0, grid.shape[1] - 1)]
    h0 = grid[int(py), int(px)] + EYE_M
    drop = dist ** 2 * (1 - REFRACTION) / (2 * EARTH_R)
    ang = np.degrees(np.arctan2(z - h0 - drop, dist))
    ang[~inside] = -90
    return ang.max(axis=1)


def _scores(a: np.ndarray, off: np.ndarray, prof: np.ndarray) -> np.ndarray:
    """Pearson correlation of the photo elevations a against the profile at every heading."""
    grid = (np.arange(prof.size)[:, None] * STEP_DEG + off[None]) % 360
    seg = np.interp(grid, np.arange(0, 360, STEP_DEG), prof, period=360)
    b = seg - seg.mean(axis=1, keepdims=True)
    sb = b.std(axis=1)
    r = (b * (a - a.mean())[None]).mean(axis=1) / (a.std() * np.where(sb < 1e-6, 1.0, sb))
    return np.where((sb < 1e-6) | (np.ptp(seg, axis=1) < MIN_DEM_RELIEF_DEG), -1.0, r)


def match(rows: np.ndarray, height: int, prof: np.ndarray, fovs: tuple[float, ...], rolls: tuple[float, ...] = ROLLS) -> Fit:
    """Best fit of the photo skyline (rows in pixels, image height) in the horizon profile, over every
    heading, field of view and camera roll."""
    n = rows.size
    best = Fit(-1.0, -1.0, 0.0, 0.0, False)
    for fov in fovs:
        f = (n / 2) / math.tan(math.radians(fov / 2))
        cols = np.arange(n) - (n - 1) / 2
        off = np.degrees(np.arctan(cols / f))  # azimuth offset of each column
        elev = np.degrees(np.arctan((height / 2 - rows) / f))  # above the image centre; the unknown tilt drops out
        for roll in rolls:
            a = elev + math.tan(math.radians(roll)) * off  # a rolled camera tilts the ridge line by the roll angle
            if a.std() == 0:
                continue
            scores = _scores(a, off, prof)
            k = int(np.argmax(scores))
            if scores[k] > best.r:
                away = np.abs(((np.arange(prof.size) - k) * STEP_DEG + 180) % 360 - 180) > fov / 2
                second = float(scores[away].max()) if away.any() else -1.0
                best = Fit(float(scores[k]), second, k * STEP_DEG, fov, False, roll)
    best.strong = best.r >= MATCH_R and best.r - best.second >= UNIQUE_GAP
    return best


def locate(rows: np.ndarray, height: int, grid: np.ndarray, m_px: float, px: float, py: float, fit: Fit,
           radius_m: float) -> tuple[float, float, float, float] | None:
    """Where around the place the skyline fits best: (east m, north m, correlation, spread m), on a
    LOCATE_N x LOCATE_N grid over the radius with the fitted field of view and roll. Spread: the
    furthest position within LOCATE_DROP of the best correlation; None when the centre is best."""
    span = min(max(radius_m, LOCATE_MIN_M), LOCATE_MAX_M)
    steps = np.linspace(-span, span, LOCATE_N)
    found = []
    for de in steps:
        for dn in steps:
            x, y = px + de / m_px, py - dn / m_px
            if not (1 <= x < grid.shape[1] - 1 and 1 <= y < grid.shape[0] - 1):
                continue
            ft = match(rows, height, horizon(grid, m_px, x, y), (fit.fov,), (fit.roll,))
            found.append((ft.r, de, dn))
    if not found:
        return None
    r, de, dn = max(found)
    if r <= fit.r or r < MATCH_R:
        return None
    spread = max((math.hypot(e - de, n - dn) for q, e, n in found if q >= r - LOCATE_DROP), default=0.0)
    return de, dn, r, max(spread, m_px)


def curves(rows: np.ndarray, height: int, prof: np.ndarray, heading: float, fov: float, n: int = 96) -> dict:
    """The photo's ridge line and the terrain horizon at the fitted heading, n samples each, in degrees
    above their own mean (the camera tilt is unknown): {"photo": [...], "terrain": [...], "azimuths": [...]}."""
    w = rows.size
    f = (w / 2) / math.tan(math.radians(fov / 2))
    cols = np.linspace(0, w - 1, n)
    off = np.degrees(np.arctan((cols - (w - 1) / 2) / f))
    elev = np.degrees(np.arctan((height / 2 - np.interp(cols, np.arange(w), rows)) / f))
    seg = np.interp((heading + off) % 360, np.arange(0, 360, STEP_DEG), prof, period=360)
    r2 = lambda a: [round(float(x), 2) for x in a]  # noqa: E731
    return {"photo": r2(elev - elev.mean()), "terrain": r2(seg - seg.mean()), "azimuths": r2((heading + off) % 360)}


def fovs_from(focal35: float | None) -> tuple[float, ...]:
    if focal35 and focal35 > 0:
        return (math.degrees(2 * math.atan(36 / (2 * focal35))),)
    return FOVS


def check(net: Net, img: Image.Image, lat: float, lon: float, focal35: float | None = None) -> Fit | None:
    """None when the photo has no skyline with relief; else the best fit."""
    sk = photo_skyline(img)
    if sk is None:
        return None
    grid, m, px, py = heights(net, lat, lon)
    return match(sk[0], sk[1], horizon(grid, m, px, py), fovs_from(focal35))


@dataclass
class ScanFit:
    lat: float
    lon: float
    r: float
    second: float
    heading: float
    fov: float
    roll: float
    strong: bool
    overlay: list[list[float]]  # the terrain horizon drawn on the photo: [x, y] as fractions of width and height


def overlay(rows: np.ndarray, height: int, prof: np.ndarray, heading: float, fov: float, roll: float, n: int = 96) -> list[list[float]]:
    """The terrain horizon at the fitted heading, field of view and roll, as points on the photo.

    The camera tilt is unknown: the line is placed so that its mean row equals the photo skyline's."""
    w = rows.size
    f = (w / 2) / math.tan(math.radians(fov / 2))
    cols = np.linspace(0, w - 1, n)
    off = np.degrees(np.arctan((cols - (w - 1) / 2) / f))
    seg = np.interp((heading + off) % 360, np.arange(0, 360, STEP_DEG), prof, period=360)
    seg = seg - math.tan(math.radians(roll)) * off  # the camera's roll tilts the line the other way
    photo = np.interp(cols, np.arange(w), rows)
    elev = np.degrees(np.arctan((height / 2 - photo) / f))
    shift = elev.mean() - seg.mean()
    y = height / 2 - f * np.tan(np.radians(seg + shift))
    return [[round(float(c / (w - 1)), 4), round(float(min(max(v / height, 0.0), 1.0)), 4)] for c, v in zip(cols, y, strict=True)]


def scan(net: Net, rows: np.ndarray, height: int, lat: float, lon: float, radius_m: float, fovs: tuple[float, ...],
         s: dict, cancelled=lambda: False) -> tuple[list[ScanFit], dict]:
    """Fit the ridge line at camera points on a grid over the region. Coarse pass with a thinned ridge
    line, no roll; the best points are fitted again in full with roll. Returns (fits, stats)."""
    import time as _time

    t0 = _time.monotonic()
    radius = min(radius_m, float(s["max_radius_km"]) * 1000)
    reach = float(s["horizon_km"]) * 1000
    tile_m = terrain.EARTH * math.cos(math.radians(lat)) / 2**ZOOM
    block = min(int(s["max_tiles_across"]), 2 * math.ceil((radius + reach) / tile_m) + 1)
    grid, m, px, py = heights(net, lat, lon, block)
    step = float(s["step_m"])
    k = max(1, int(radius // step))
    thin = rows[:: max(1, rows.size // int(s["coarse_columns"]))]
    scale = thin.size / rows.size
    coarse = []
    for i in range(-k, k + 1):
        for j in range(-k, k + 1):
            if cancelled() or _time.monotonic() - t0 > float(s["seconds"]):
                break
            de, dn = i * step, j * step
            if math.hypot(de, dn) > radius:
                continue
            x, y = px + de / m, py - dn / m
            if not (1 <= x < grid.shape[1] - 1 and 1 <= y < grid.shape[0] - 1):
                continue
            prof = horizon(grid, m, x, y, reach)
            ft = match(thin, max(2, round(height * scale)), prof, fovs, (0.0,))
            coarse.append((ft.r, de, dn))
    coarse.sort(reverse=True)
    stats = {"points": len(coarse), "tiles": block * block, "seconds": 0.0, "step_m": step, "radius_m": radius}
    out: list[ScanFit] = []
    for _, de, dn in coarse[: int(s["refine"])]:
        x, y = px + de / m, py - dn / m
        prof = horizon(grid, m, x, y, reach)
        ft = match(rows, height, prof, fovs)
        plat, plon = lat + math.degrees(dn / EARTH_R), lon + math.degrees(de / (EARTH_R * math.cos(math.radians(lat))))
        out.append(ScanFit(plat, plon, ft.r, ft.second, ft.heading, ft.fov, ft.roll, ft.strong,
                           overlay(rows, height, prof, ft.heading, ft.fov, ft.roll)))
    out.sort(key=lambda f_: -f_.r)
    kept: list[ScanFit] = []
    for f_ in out:
        if all(math.hypot(*_en(lat, lon, f_.lat, f_.lon, o.lat, o.lon)) >= float(s["dedupe_m"]) for o in kept):
            kept.append(f_)
    stats["seconds"] = round(_time.monotonic() - t0, 1)
    return kept[: int(s["keep"])], stats


def _en(lat0: float, lon0: float, lat1: float, lon1: float, lat2: float, lon2: float) -> tuple[float, float]:
    k = math.cos(math.radians(lat0))
    return math.radians(lon1 - lon2) * EARTH_R * k, math.radians(lat1 - lat2) * EARTH_R
