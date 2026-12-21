"""Camera position and heading from sight lines (resection).

Each feature matched on the map and boxed in the photo gives one sight line: its horizontal offset from
the image centre is an angle from the camera's heading. A ruler (an object of known typical size or
spacing, verify/geometry.py) adds a distance to the line. With three or more lines, or two plus a heading
from the skyline fit, there is one place the camera can stand. The fit is a search over positions around
the place: at each, the heading that best explains every line is solved and the errors are summed. The
error radius holds every position whose fit is within two standard errors of the best. The field of view
comes from the EXIF 35 mm focal length, else the fit tries a range.

A unique feature (a name read in the photo, a named place) has one map position. A generic feature (a
lamp, a bench) has many: at each trial position and heading, the instance that fits its sight line best is
taken. Generic lines alone need more of them. Settings: data/geometry.toml.
"""

from __future__ import annotations

import math
import sys
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from geosint.geo import haversine

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

with open(Path(__file__).parent.parent / "data" / "geometry.toml", "rb") as _fh:
    SETTINGS = tomllib.load(_fh)
_L, _S = SETTINGS["lens"], SETTINGS["solve"]
FOVS = np.arange(_L["fov_min"], _L["fov_max"] + 1e-9, _L["fov_step"])
MIN_LINES = int(_S["min_lines"])
MIN_LINES_GENERIC = int(_S["min_lines_generic"])
MIN_APART_M = float(_S["min_apart_m"])
MIN_SPREAD_DEG = float(_S["min_spread_deg"])
MAX_RANGE_M = float(_S["max_range_m"])
GRID = int(_S["grid"])
GRID_GENERIC = int(_S["grid_generic"])
HEADING_STEP = float(_S["heading_step_deg"])
MAX_INSTANCES = int(_S["max_instances"])
SIGMA_FLOOR_DEG = float(_S["sigma_floor_deg"])
MAX_RMS_DEG = float(_S["max_rms_deg"])
HEADING_SIGMA = float(_S["heading_sigma_deg"])
CHI_BAND = float(_S["chi_band"])
MAX_RADIUS_M = float(_S["max_radius_m"])
EARTH_R = 6_371_000.0


@dataclass
class Sight:
    lat: float
    lon: float
    x: float  # box centre, 0-1 across the photo
    half_w: float  # half box width, 0-1: how far the feature may lie from the centre
    name: str = ""
    clue: str = ""
    alts: list[tuple[float, float]] = field(default_factory=list)  # every map instance of a generic feature; empty: unique
    dist_m: float | None = None  # distance from a ruler, an assumption
    dist_sigma: float = 0.3  # its uncertainty, as a share of the distance

    @property
    def generic(self) -> bool:
        return len(self.alts) > 1


@dataclass
class Fix:
    lat: float
    lon: float
    heading: float  # degrees from north
    fov: float
    radius_m: float
    rms_deg: float
    lines: int
    used: list[Sight] = field(default_factory=list)
    with_heading: bool = False
    chosen: list[tuple[float, float]] = field(default_factory=list)  # the map position taken for each line


def _local(lat0: float, lon0: float, lat: float, lon: float) -> tuple[float, float]:
    k = math.cos(math.radians(lat0))
    return math.radians(lon - lon0) * EARTH_R * k, math.radians(lat - lat0) * EARTH_R


def _back(lat0: float, lon0: float, e: float, n: float) -> tuple[float, float]:
    k = math.cos(math.radians(lat0))
    return lat0 + math.degrees(n / EARTH_R), lon0 + math.degrees(e / (EARTH_R * k))


def offset_deg(x: float, fov: float) -> float:
    """Angle right of the heading at which a point x (0-1 across) appears, for a rectilinear lens."""
    return math.degrees(math.atan((x - 0.5) * 2 * math.tan(math.radians(fov / 2))))


def fov_of(focal35: float | None) -> float | None:
    if focal35 and focal35 > 0:
        return math.degrees(2 * math.atan(_L["sensor_width_35mm"] / (2 * focal35)))
    return None


def distinct(sights: list[Sight]) -> list[Sight]:
    out: list[Sight] = []
    for s in sights:
        if s.generic or all(o.generic or haversine(s.lat, s.lon, o.lat, o.lon) >= MIN_APART_M for o in out):
            out.append(s)
    return out


def enough(sights: list[Sight], heading: float | None) -> bool:
    n = len(distinct(sights)) + (1 if heading is not None else 0)
    unique = any(not s.generic for s in sights)
    return n >= (MIN_LINES if unique else MIN_LINES_GENERIC)


def _wrap(a):
    return (a + 180.0) % 360.0 - 180.0


def _sigmas(pts: list[Sight], fov: float) -> np.ndarray:
    return np.maximum(SIGMA_FLOOR_DEG, np.array([abs(offset_deg(min(1.0, s.x + s.half_w), fov) - offset_deg(s.x, fov)) / 2 for s in pts]))


def _range_chi(dist: np.ndarray, pts: list[Sight]) -> np.ndarray:
    """chi-square of the ruler distances; dist: lines x positions."""
    out = np.zeros(dist.shape[1:])
    for i, s in enumerate(pts):
        if s.dist_m:
            out = out + ((dist[i] - s.dist_m) / (s.dist_m * s.dist_sigma)) ** 2
    return out


def _grid(xy, alpha, sig, pts, cx, cy, span, heading):
    """Unique features: chi-square, heading and residuals over a square of positions centred on (cx, cy)."""
    g = np.linspace(-span, span, GRID)
    ex, ny = np.meshgrid(cx + g, cy + g)
    de = xy[:, 0][:, None, None] - ex[None]
    dn = xy[:, 1][:, None, None] - ny[None]
    want = np.degrees(np.arctan2(de, dn)) - alpha[:, None, None]  # the heading each line asks for
    w = (1.0 / sig**2)[:, None, None]
    sx, cxs = (w * np.sin(np.radians(want))).sum(0), (w * np.cos(np.radians(want))).sum(0)
    if heading is not None:  # the skyline heading is one more line
        sx = sx + math.sin(math.radians(heading)) / HEADING_SIGMA**2
        cxs = cxs + math.cos(math.radians(heading)) / HEADING_SIGMA**2
    th = np.degrees(np.arctan2(sx, cxs))
    res = _wrap(want - th[None])
    dist = np.hypot(de, dn)
    chi = ((res / sig[:, None, None]) ** 2).sum(0) + _range_chi(dist, pts)
    if heading is not None:
        chi = chi + (_wrap(th - heading) / HEADING_SIGMA) ** 2
    chi = np.where((dist > MAX_RANGE_M).any(0) | (dist < 5).any(0), np.inf, chi)
    return ex, ny, chi, th, res, None


def _grid_generic(lat0, lon0, alpha, sig, pts, cx, cy, span, heading, headings):
    """Generic features too: at each position and heading, each line takes the instance that fits it best."""
    n = GRID_GENERIC
    g = np.linspace(-span, span, n)
    ex, ny = np.meshgrid(cx + g, cy + g)
    P = ex.size
    H = headings.size
    chi = np.zeros((P, H))
    resid = np.zeros((len(pts), P, H))
    pick = np.zeros((len(pts), P, H), dtype=int)
    exf, nyf = ex.ravel(), ny.ravel()
    for i, s in enumerate(pts):
        alts = s.alts if s.generic else [(s.lat, s.lon)]
        axy = np.array([_local(lat0, lon0, a[0], a[1]) for a in alts])  # K x 2
        de = axy[:, 0][:, None] - exf[None]  # K x P
        dn = axy[:, 1][:, None] - nyf[None]
        dist = np.hypot(de, dn)
        bear = np.degrees(np.arctan2(de, dn))
        r = _wrap(bear[:, :, None] - alpha[i] - headings[None, None, :])  # K x P x H
        cost = (r / sig[i]) ** 2
        if s.dist_m:
            cost = cost + (((dist - s.dist_m) / (s.dist_m * s.dist_sigma)) ** 2)[:, :, None]
        cost = np.where(((dist > MAX_RANGE_M) | (dist < 5))[:, :, None], np.inf, cost)
        k = np.argmin(cost, axis=0)  # P x H
        chi += np.take_along_axis(cost, k[None], 0)[0]
        resid[i] = np.take_along_axis(r, k[None], 0)[0]
        pick[i] = k
    if heading is not None:
        chi += (_wrap(headings - heading) / HEADING_SIGMA)[None] ** 2
    h = np.argmin(chi, axis=1)  # best heading per position
    idx = np.arange(P)
    chi_p = chi[idx, h].reshape(ex.shape)
    th = headings[h].reshape(ex.shape)
    res = resid[:, idx, h].reshape(len(pts), *ex.shape)
    chosen = pick[:, idx, h].reshape(len(pts), *ex.shape)
    return ex, ny, chi_p, th, res, chosen


def solve(sights: list[Sight], lat0: float, lon0: float, search_m: float, focal_fov: float | None = None,
          heading: float | None = None) -> Fix | None:
    """The camera position and heading that best explain the sight lines, or None when they do not fix one.

    Without a focal length every field of view in FOVS is tried, and the error radius covers every position
    that fits within two standard errors under any of them: an unknown lens widens the radius honestly.
    """
    pts = distinct([s for s in sights if s.generic or haversine(lat0, lon0, s.lat, s.lon) <= MAX_RANGE_M + search_m])
    for s in pts:  # the nearest instances only
        if s.generic and len(s.alts) > MAX_INSTANCES:
            s.alts = sorted(s.alts, key=lambda a: haversine(lat0, lon0, a[0], a[1]))[:MAX_INSTANCES]
    if not enough(pts, heading):
        return None
    generic = any(s.generic for s in pts)
    xy = np.array([_local(lat0, lon0, s.lat, s.lon) for s in pts])
    runs = []  # (fov, ex, ny, chi, th, res, chosen)
    for fov in ([focal_fov] if focal_fov else list(FOVS)):
        alpha = np.array([offset_deg(s.x, fov) for s in pts])
        if alpha.max() - alpha.min() < MIN_SPREAD_DEG:
            continue
        sig = _sigmas(pts, fov)
        if generic:
            coarse = np.arange(0.0, 360.0, HEADING_STEP)
            got = _grid_generic(lat0, lon0, alpha, sig, pts, 0.0, 0.0, search_m, heading, coarse)
        else:
            got = _grid(xy, alpha, sig, pts, 0.0, 0.0, search_m, heading)
        ex, ny, chi = got[0], got[1], got[2]
        i = np.unravel_index(np.argmin(chi), chi.shape)
        if not np.isfinite(chi[i]):
            continue
        runs.append((fov, *got))
        span = max(10.0, 3 * search_m / (GRID_GENERIC if generic else GRID))
        if generic:  # refine position and heading around the best
            h0 = float(got[3][i])
            fine = (np.arange(-HEADING_STEP, HEADING_STEP + 1e-9, HEADING_STEP / 8) + h0) % 360
            runs.append((fov, *_grid_generic(lat0, lon0, alpha, sig, pts, float(ex[i]), float(ny[i]), span, heading, fine)))
        else:
            runs.append((fov, *_grid(xy, alpha, sig, pts, float(ex[i]), float(ny[i]), span, heading)))
    if not runs:
        return None
    fov, ex, ny, chi, th, res, chosen = min(runs, key=lambda r: float(np.min(r[3])))
    i = np.unravel_index(np.argmin(chi), chi.shape)
    bx, by, top = float(ex[i]), float(ny[i]), float(chi[i])
    rms = float(np.sqrt(np.mean(res[(slice(None), *i)] ** 2)))
    if rms > MAX_RMS_DEG:
        return None
    rad = 0.0
    for run in runs:
        ex2, ny2, chi2 = run[1], run[2], run[3]
        inside = chi2 <= top + CHI_BAND
        if inside.any():
            rad = max(rad, float(np.hypot(ex2[inside] - bx, ny2[inside] - by).max()))
    if generic and rad > MAX_RADIUS_M:  # other instances fit as well: the lines do not fix the camera
        return None
    lat, lon = _back(lat0, lon0, bx, by)
    picked = []
    for j, s in enumerate(pts):
        picked.append(s.alts[int(chosen[(j, *i)])] if (chosen is not None and s.generic) else (s.lat, s.lon))
    return Fix(lat=lat, lon=lon, heading=float(th[i]) % 360, fov=float(fov), radius_m=max(5.0, rad), rms_deg=rms,
               lines=len(pts), used=pts, with_heading=heading is not None, chosen=picked)


def fit_at(lat: float, lon: float, sights: list[Sight], focal_fov: float | None = None) -> tuple[float, float] | None:
    """(rms angle error, heading) at a fixed camera point, unique positions only, best over the fields of view."""
    if len(sights) < 2:
        return None
    best = None
    for fov in ([focal_fov] if focal_fov else list(FOVS)):
        alpha = np.array([offset_deg(s.x, fov) for s in sights])
        bear = np.array([math.degrees(math.atan2(*_local(lat, lon, s.lat, s.lon))) for s in sights])
        want = bear - alpha
        th = math.degrees(math.atan2(np.sin(np.radians(want)).sum(), np.cos(np.radians(want)).sum()))
        rms = float(np.sqrt(np.mean(_wrap(want - th) ** 2)))
        if best is None or rms < best[0]:
            best = (rms, th % 360)
    return best


def wedge(lat: float, lon: float, heading: float, fov: float, reach_m: float, steps: int = 8) -> list[list[float]]:
    """The field of view as a polygon: camera point and an arc at reach_m."""
    pts = [[lat, lon]]
    for k in range(steps + 1):
        b = math.radians(heading - fov / 2 + fov * k / steps)
        e, n = reach_m * math.sin(b), reach_m * math.cos(b)
        pts.append(list(_back(lat, lon, e, n)))
    return pts
