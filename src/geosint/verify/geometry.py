"""Measurements in the photo: bearings, distances from rulers, the horizon line.

- Bearing: a box centre's horizontal offset from the image centre, through a rectilinear lens with the
  field of view from the EXIF 35 mm focal length, else from a fitted range.
- Distance: an object of known typical size (data/rulers.toml) seen at an angular size, or two of a
  kind with a known typical spacing seen at an angular gap. Every ruler is an assumption and says so.
- Horizon: a straight line fitted through the photo's skyline gives the camera's roll and, when the far
  skyline is taken as eye level, its pitch. Both are stated as assumptions.
"""

from __future__ import annotations

import math
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from geosint.verify import camera

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

with open(Path(__file__).parent.parent / "data" / "rulers.toml", "rb") as _fh:
    RULERS = tomllib.load(_fh)["ruler"]


@dataclass
class Measure:
    clue: int  # 1-based clue index
    x: float  # box centre across, 0-1
    half_w: float
    bearing: float | None  # degrees right of the heading; None without a field of view
    dist_m: float | None = None
    dist_sigma: float = 0.0
    assumed: str = ""  # every assumption behind the numbers, in words


def ruler_for(label: str) -> dict | None:
    low = f" {label.lower()} "
    for r in RULERS:
        if any(re.search(rf"\b{re.escape(w)}\b", low) for w in r["words"]):
            return r
    return None


def vfov(hfov: float, w: int, h: int) -> float:
    return math.degrees(2 * math.atan(math.tan(math.radians(hfov / 2)) * h / w))


def _angle(a: float, b: float, fov: float) -> float:
    """Angle between two image fractions along one axis, for a rectilinear lens."""
    t = math.tan(math.radians(fov / 2))
    return abs(math.degrees(math.atan((b - 0.5) * 2 * t) - math.atan((a - 0.5) * 2 * t)))


def measures(clues, w: int, h: int, fov: float | None) -> list[Measure]:
    """Bearing and, where a ruler fits, distance for every boxed clue."""
    lens_note = f"field of view {fov:.0f}° from the focal length" if fov else ""
    use = fov or float(camera.SETTINGS["lens"]["fov_assumed"])
    if not fov:
        lens_note = f"field of view assumed {use:.0f}°: the file gives no focal length"
    out: list[Measure] = []
    kinds: dict[str, list[int]] = {}
    for i, c in enumerate(clues, start=1):
        b = c.bbox
        if not b:
            continue
        x0, y0, x1, y1 = (min(1.0, max(0.0, float(v))) for v in b)
        x0, x1, y0, y1 = min(x0, x1), max(x0, x1), min(y0, y1), max(y0, y1)
        m = Measure(clue=i, x=(x0 + x1) / 2, half_w=(x1 - x0) / 2, bearing=camera.offset_deg((x0 + x1) / 2, use) if fov else None,
                    assumed=lens_note)
        r = ruler_for(c.label or "")
        if r and r.get("height_m"):
            ang = _angle(y0, y1, vfov(use, w, h))
            if ang > 0.05:
                m.dist_m = r["height_m"] / math.tan(math.radians(ang))
                m.dist_sigma = float(r["sigma"]) + (0.0 if fov else 0.25)
                m.assumed = f"{lens_note}; assumed {r['note']} {r['height_m']} m ({r['source']})"
        if r and r.get("spacing_m"):
            kinds.setdefault(r["id"], []).append(len(out))
        out.append(m)
    for rid, idx in kinds.items():  # two or more of a kind: the gap between neighbours is a ruler
        if len(idx) < 2:
            continue
        r = next(x for x in RULERS if x["id"] == rid)
        xs = sorted(idx, key=lambda j: out[j].x)
        gaps = [_angle(out[a].x, out[b].x, use) for a, b in zip(xs, xs[1:], strict=False)]
        g = float(np.median(gaps))
        if g > 0.1:
            d = r["spacing_m"] / math.tan(math.radians(g))
            for j in xs:
                if out[j].dist_m is None:
                    out[j].dist_m, out[j].dist_sigma = d, float(r["sigma"]) + (0.0 if fov else 0.25)
                    out[j].assumed = f"{lens_note}; assumed {r['note']} {r['spacing_m']} m, objects across the view ({r['source']})"
    return out


def horizon(rows: np.ndarray, height: int, fov: float | None, width: int) -> dict:
    """Roll and pitch from a straight line through the skyline: {"roll", "pitch", "assumed"}."""
    use = fov or float(camera.SETTINGS["lens"]["fov_assumed"])
    x = np.arange(rows.size)
    slope, icept = np.polyfit(x, rows, 1)
    roll = math.degrees(math.atan(slope))
    mid = icept + slope * (rows.size - 1) / 2
    f = (rows.size / 2) / math.tan(math.radians(use / 2))
    pitch = -math.degrees(math.atan((height / 2 - mid) / f))  # skyline above the centre: the camera points below eye level
    note = "the far skyline taken as eye level" + ("" if fov else f"; field of view assumed {use:.0f}°")
    return {"roll": round(roll, 2), "pitch": round(pitch, 2), "assumed": note}
