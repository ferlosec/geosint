"""The sun band: every place where the sun stood as the photo's shadows show, at the time it was taken.

At one moment the sun is at one elevation along a ring around the point where it is overhead. Shadows
in the photo put the sun above the horizon, and the model's shadow reading gives an elevation range. With
a camera heading from the file, the shadow direction gives the sun's azimuth too. When the time is local
with no UTC offset, every offset is tried and each keeps only the longitudes its time zone can cover.

The band is a grid mask (data/sunband.toml) drawn as rectangles. "Sun up" is decisive: a place in night
at that time is ruled out. The elevation range from a model reading is shown, never decisive.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

from geosint.verify import sun

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

with open(Path(__file__).parent.parent / "data" / "sunband.toml", "rb") as _fh:
    SETTINGS = tomllib.load(_fh)


@dataclass
class Band:
    when: str  # the time as used, in words
    source: str  # where the time came from
    elev_lo: float
    elev_hi: float
    azimuth: float | None
    az_tol: float
    cell: float
    up: np.ndarray = field(repr=False)  # sun above the horizon: decisive
    fit: np.ndarray = field(repr=False)  # elevation (and azimuth) as the shadows show
    offsets: list[float] = field(default_factory=list)

    def _ij(self, lat: float, lon: float) -> tuple[int, int]:
        i = int(min(self.up.shape[0] - 1, max(0, (90 - lat) // self.cell)))
        j = int(((lon + 180) % 360) // self.cell) % self.up.shape[1]
        return i, j

    def sun_up(self, lat: float, lon: float) -> bool:
        return bool(self.up[self._ij(lat, lon)])

    def inside(self, lat: float, lon: float) -> bool:
        return bool(self.fit[self._ij(lat, lon)])

    def share(self, mask: np.ndarray) -> float:
        """Share of the Earth's surface in the mask."""
        lat = 90 - (np.arange(mask.shape[0]) + 0.5) * self.cell
        w = np.cos(np.radians(lat))[:, None] * np.ones(mask.shape)
        return float((w * mask).sum() / w.sum())

    def to_dict(self) -> dict:
        return {"when": self.when, "source": self.source, "elev_lo": round(self.elev_lo, 1), "elev_hi": round(self.elev_hi, 1),
                "azimuth": self.azimuth, "az_tol": self.az_tol, "cell": self.cell, "offset_known": len(self.offsets) == 1,
                "share_up": round(self.share(self.up), 3), "share_fit": round(self.share(self.fit), 3),
                "rects": rects(self.fit, self.cell), "rects_up": rects(self.up, self.cell)}


def _centres(cell: float) -> tuple[np.ndarray, np.ndarray]:
    lats = 90 - (np.arange(int(round(180 / cell))) + 0.5) * cell
    lons = -180 + (np.arange(int(round(360 / cell))) + 0.5) * cell
    return lats, lons


def compute(local: datetime, offset: timedelta | None, source: str, elev: float | None, tol: float | None,
            azimuth: float | None = None, az_tol: float = 60.0) -> Band:
    """The band at a local time. offset None: the offset is unknown and every one in the settings is tried."""
    s = SETTINGS
    cell = float(s["cell_deg"])
    lats, lons = _centres(cell)
    lo_ = max(float(s["min_elevation"]), (elev - tol) if elev is not None and tol is not None else float(s["min_elevation"]))
    hi_ = min(90.0, (elev + tol) if elev is not None and tol is not None else 90.0)
    up = np.zeros((lats.size, lons.size), bool)
    fit = np.zeros_like(up)
    naive = local.replace(tzinfo=None)
    offs = [offset.total_seconds() / 3600] if offset is not None else [float(o) for o in s["offsets"]]
    for o in offs:
        el, az = sun.grid(naive.replace(tzinfo=timezone(timedelta(hours=o))), lats, lons)
        ok = el > float(s["min_elevation"])
        if offset is None:  # the time zone must be able to cover the longitude
            zone = np.abs((lons - 15 * o + 180) % 360 - 180) <= float(s["zone_tol_deg"])
            ok = ok & zone[None, :]
        f = ok & (el >= lo_) & (el <= hi_)
        if azimuth is not None:
            f = f & (np.abs((az - azimuth + 180) % 360 - 180) <= az_tol)
        up |= ok
        fit |= f
    when = naive.strftime("%Y-%m-%d %H:%M") + (f" UTC{_fmt(offset)}" if offset is not None else " local, UTC offset unknown")
    return Band(when=when, source=source, elev_lo=lo_, elev_hi=hi_, azimuth=azimuth, az_tol=az_tol, cell=cell, up=up, fit=fit,
                offsets=offs)


def _fmt(off: timedelta) -> str:
    m = int(off.total_seconds() // 60)
    sign = "+" if m >= 0 else "-"
    return f"{sign}{abs(m) // 60:02d}:{abs(m) % 60:02d}"


def rects(mask: np.ndarray, cell: float) -> list[list[float]]:
    """The mask as rectangles [south, west, north, east]: runs per row, merged down identical rows."""
    out: list[list[float]] = []
    open_: dict[tuple[int, int], list[float]] = {}
    for i in range(mask.shape[0]):
        row = mask[i]
        runs, j = [], 0
        while j < row.size:
            if row[j]:
                k = j
                while k < row.size and row[k]:
                    k += 1
                runs.append((j, k))
                j = k
            else:
                j += 1
        north, south = 90 - i * cell, 90 - (i + 1) * cell
        nxt: dict[tuple[int, int], list[float]] = {}
        for a, b in runs:
            r = open_.pop((a, b), None)
            if r is None:
                r = [south, -180 + a * cell, north, -180 + b * cell]
            else:
                r[0] = south
            nxt[(a, b)] = r
        out.extend(open_.values())
        open_ = nxt
    out.extend(open_.values())
    cap = int(SETTINGS["max_rects"])
    return [[round(v, 3) for v in r] for r in out[:cap]]


def parse_when(text: str) -> tuple[datetime, timedelta | None]:
    """'YYYY-MM-DD HH:MM' with an optional '+HH:MM', '-HH:MM' or 'Z' -> (local time, offset or None)."""
    t = text.strip().replace("T", " ")
    off = None
    if t.endswith("Z"):
        t, off = t[:-1].strip(), timedelta(0)
    elif len(t) > 6 and t[-6] in "+-" and t[-3] == ":":
        sign = 1 if t[-6] == "+" else -1
        off = sign * timedelta(hours=int(t[-5:-3]), minutes=int(t[-2:]))
        t = t[:-6].strip()
    return datetime.strptime(t, "%Y-%m-%d %H:%M"), off
