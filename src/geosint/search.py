"""Region search: find where the photo could have been taken, not only check the places named.

1. Region: a circle around the seed place (the first read, GeoCLIP, a sun band or the analyst).
2. Objects: one Overpass query for every map object of the clue features in the region.
3. Rarity: a feature found n times in the region has bits = -log2(n * view area / region area).
4. Points: candidate camera points at the objects of the rarest features.
5. Score: each point scores the bits of every clue feature with an object within view.
6. Filter: points with too few clue features in view are dropped; points close together merge.
7. Detail: the best points also get land cover, terrain and horizon checks.
8. Keep: the best points become possible places and go through the normal checks.

Every stage records how many items went in and came out and how long it took. Budgets for time,
requests and objects stop a stage early; what was found so far is kept. Settings: data/search.toml.
"""

from __future__ import annotations

import math
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from geosint.geo import haversine
from geosint.net import Net, OfflineMiss
from geosint.verify import overpass

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

SETTINGS = Path(__file__).parent / "data" / "search.toml"
EARTH_R = 6_371_000.0


def settings() -> dict:
    with open(SETTINGS, "rb") as fh:
        return tomllib.load(fh)


@dataclass
class Filters:
    """What the analyst can change before a search runs again."""

    radius_km: float = 0.0  # 0: from the seed place
    view_m: float = 0.0
    min_share: float = -1.0
    keep: int = 0
    features: list[str] = field(default_factory=list)  # feature keys to use; empty: all
    lat: float | None = None  # region centre set by the analyst
    lon: float | None = None

    @classmethod
    def from_dict(cls, d: dict | None) -> Filters:
        d = d or {}
        names = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in d.items() if k in names})

    def resolved(self, s: dict) -> Filters:
        """Unset values filled from the settings file."""
        return Filters(radius_km=self.radius_km, view_m=self.view_m or s["sample"]["view_m"],
                       min_share=self.min_share if self.min_share >= 0 else s["sample"]["min_share"],
                       keep=self.keep or s["sample"]["keep"], features=list(self.features), lat=self.lat, lon=self.lon)


@dataclass
class Stage:
    name: str
    n_in: int
    n_out: int
    seconds: float
    note: str = ""


@dataclass
class Point:
    lat: float
    lon: float
    bits: float
    hits: dict[str, list] = field(default_factory=dict)  # feature key -> [lat, lon, name] of the nearest object in view
    detail: dict = field(default_factory=dict)  # land cover, terrain, horizon results


@dataclass
class Search:
    lat: float
    lon: float
    radius_m: float
    source: str  # what set the region
    filters: dict = field(default_factory=dict)
    rarity: dict[str, dict] = field(default_factory=dict)  # feature key -> {"label", "count", "bits"}
    stages: list[Stage] = field(default_factory=list)
    points: list[Point] = field(default_factory=list)
    stopped: str = ""  # why it ended early, if it did

    def to_dict(self) -> dict:
        return asdict(self)


class Budget:
    def __init__(self, net: Net, s: dict, cancelled: Callable[[], bool]):
        self.net, self.start, self.sent0 = net, time.monotonic(), len(net.log)
        self.seconds, self.requests = float(s["budget"]["seconds"]), int(s["budget"]["requests"])
        self.cancelled = cancelled

    def over(self) -> str:
        if self.cancelled():
            return "cancelled"
        if time.monotonic() - self.start > self.seconds:
            return f"time budget ({self.seconds:.0f} s)"
        if len(self.net.log) - self.sent0 >= self.requests:
            return f"request budget ({self.requests})"
        return ""


def _local(lat0: float, lon0: float, lat, lon):
    k = math.cos(math.radians(lat0))
    return np.radians(np.asarray(lon) - lon0) * EARTH_R * k, np.radians(np.asarray(lat) - lat0) * EARTH_R


def bits(count: int, view_m: float, radius_m: float, cap: float) -> float:
    """Rarity of a feature in the region: how unlikely a random point is to have one in view."""
    if count <= 0:
        return 0.0
    p = min(1.0, count * math.pi * view_m**2 / (math.pi * radius_m**2))
    return min(cap, -math.log2(p)) if p > 0 else cap


def objects(net: Net, feats: list[overpass.Feature], lat: float, lon: float, radius: float, limit: int,
            timeout: int) -> dict[str, list[tuple[float, float, str]]]:
    """Every mapped object of the features in the region, one query."""
    around = f"(around:{int(radius)},{lat:.6f},{lon:.6f})"
    body = "\n".join(sel + around + ";" for ft in feats for sel in ft.selectors)
    q = f"[out:json][timeout:{timeout}];\n(\n{body}\n);\nout center tags {limit};"
    entry: dict = {}
    for url, wait in overpass.schedule(getattr(net, "overpass", None)):
        if wait and entry:
            time.sleep(wait)
        try:
            entry = net.request("POST", url, data={"data": q}, engine="search", key_url=overpass.URL, valid=overpass._valid,
                                timeout=timeout + 15, retries=0)
        except OfflineMiss:
            raise
        except Exception as exc:  # noqa: BLE001 - next endpoint
            entry = {"status": None, "error": str(exc)[:200]}
        if entry.get("status") == 200:
            break
    if entry.get("status") != 200:
        raise RuntimeError(entry.get("error") or f"HTTP {entry.get('status')}")
    found: dict[str, list[tuple[float, float, str]]] = {}
    for el in (entry.get("json") or {}).get("elements", []):
        tags = el.get("tags") or {}
        pt = (el["lat"], el["lon"]) if "lat" in el else ((el["center"]["lat"], el["center"]["lon"]) if "center" in el else None)
        if pt is None:
            continue
        for ft in feats:
            hit = overpass.name_match(ft.tokens, tags) if ft.tokens else any(overpass._matches(s, tags, el.get("type", "")) for s in ft.selectors)
            if hit:
                found.setdefault(ft.key, []).append((pt[0], pt[1], tags.get("name", "")))
    return found


def score_points(pts: np.ndarray, found: dict[str, np.ndarray], rarity: dict[str, float], view_m: float,
                 names: dict[str, list[str]]) -> tuple[np.ndarray, list[dict]]:
    """Bits per point and, per point, the nearest object of each feature in view. Coordinates in metres."""
    total = np.zeros(len(pts))
    hits: list[dict] = [{} for _ in range(len(pts))]
    for key, objs in found.items():
        if not len(objs):
            continue
        cell = view_m
        grid: dict[tuple[int, int], list[int]] = {}
        for j, (x, y) in enumerate(objs):
            grid.setdefault((int(x // cell), int(y // cell)), []).append(j)
        for i, (x, y) in enumerate(pts):
            cx, cy = int(x // cell), int(y // cell)
            best, bj = view_m, -1
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for j in grid.get((cx + dx, cy + dy), ()):
                        d = math.hypot(objs[j][0] - x, objs[j][1] - y)
                        if d <= best:
                            best, bj = d, j
            if bj >= 0:
                total[i] += rarity[key]
                hits[i][key] = (bj, round(best))
    return total, hits


def run(net: Net, feats: list[overpass.Feature], lat: float, lon: float, radius_m: float, source: str, flt: Filters,
        cancelled: Callable[[], bool] = lambda: False,
        detail: Callable[[float, float, dict], dict] | None = None) -> Search:
    """The search. detail(lat, lon, hits) -> {"bits": float, ...} adds land cover, terrain, horizon and geometry checks."""
    s = settings()
    flt = flt.resolved(s)
    if flt.features:
        feats = [ft for ft in feats if ft.key in flt.features]
    out = Search(lat=lat, lon=lon, radius_m=radius_m, source=source, filters=asdict(flt))
    budget = Budget(net, s, cancelled)
    if not feats:
        out.stopped = "no clue feature to search for"
        return out

    t = time.monotonic()
    try:
        found = objects(net, feats, lat, lon, radius_m, int(s["budget"]["max_objects"]), int(s["budget"]["overpass_timeout"]))
    except OfflineMiss:
        out.stopped = "offline: the region query is not in the cache"
        return out
    except Exception as exc:  # noqa: BLE001 - reported, the normal checks go on
        out.stopped = f"map query failed ({str(exc)[:80]})"
        return out
    n_obj = sum(len(v) for v in found.values())
    out.stages.append(Stage("objects", len(feats), n_obj, time.monotonic() - t, f"{len(found)} of {len(feats)} features mapped in the region"))
    cap = float(s["score"]["max_bits"])
    label = {ft.key: ft.label for ft in feats}
    rarity = {k: bits(len(v), flt.view_m, radius_m, cap) for k, v in found.items()}
    out.rarity = {k: {"label": label.get(k, k), "count": len(found.get(k, [])), "bits": round(rarity.get(k, 0.0), 2)} for k in label}
    if not found:
        out.stopped = "none of the clue features is mapped in the region"
        return out

    # points: at the objects of the rarest features first, up to the budget
    t = time.monotonic()
    max_points = int(s["budget"]["max_points"])
    order = sorted(found, key=lambda k: -rarity[k])
    seeds: list[tuple[float, float]] = []
    for k in order:
        objs = found[k]
        room = max_points - len(seeds)
        if room <= 0:
            break
        step = max(1, math.ceil(len(objs) / room))
        seeds += [(o[0], o[1]) for o in objs[::step]]
    out.stages.append(Stage("points", n_obj, len(seeds), time.monotonic() - t, "camera points at the objects of the rarest features"))

    # score
    t = time.monotonic()
    px, py = _local(lat, lon, [p[0] for p in seeds], [p[1] for p in seeds])
    pts = np.column_stack([px, py])
    fxy = {k: np.column_stack(_local(lat, lon, [o[0] for o in v], [o[1] for o in v])) for k, v in found.items()}
    total, hits = score_points(pts, fxy, rarity, flt.view_m, {})
    need = max(1, math.ceil(flt.min_share * len(feats)))
    keep_i = [i for i in range(len(seeds)) if len(hits[i]) >= need]
    out.stages.append(Stage("clues in view", len(seeds), len(keep_i), time.monotonic() - t,
                            f"at least {need} of {len(feats)} clue features within {flt.view_m:.0f} m"))
    stop = budget.over()

    # merge points close together, best first
    t = time.monotonic()
    keep_i.sort(key=lambda i: -total[i])
    merged: list[int] = []
    dd = float(s["sample"]["dedupe_m"])
    for i in keep_i:
        if all(math.hypot(*(pts[i] - pts[j])) > dd for j in merged):
            merged.append(i)
    out.stages.append(Stage("merged", len(keep_i), len(merged), time.monotonic() - t, f"points within {dd:.0f} m are one"))

    def point(i: int) -> Point:
        return Point(lat=seeds[i][0], lon=seeds[i][1], bits=round(float(total[i]), 2),
                     hits={k: [found[k][j][0], found[k][j][1], found[k][j][2], dist] for k, (j, dist) in hits[i].items()})

    best = [point(i) for i in merged]

    # detail on the best few: land cover, terrain, horizon
    n_detail = int(s["score"]["detail"])
    if detail is not None and best and not stop:
        t = time.monotonic()
        done = 0
        for p in best[:n_detail]:
            stop = budget.over()
            if stop:
                break
            try:
                p.detail = detail(p.lat, p.lon, p.hits) or {}
            except OfflineMiss:
                p.detail = {}
            except Exception as exc:  # noqa: BLE001 - this point keeps its map score
                p.detail = {"error": type(exc).__name__}
            p.bits = round(p.bits + float(p.detail.get("bits", 0.0)), 2)
            done += 1
        best[:n_detail] = sorted(best[:n_detail], key=lambda p: -p.bits)
        out.stages.append(Stage("land, terrain, horizon, bearings", min(len(best), n_detail), done, time.monotonic() - t,
                                "checked at the best points"))
    out.points = sorted(best, key=lambda p: -p.bits)[: flt.keep]
    out.stages.append(Stage("kept", len(best), len(out.points), 0.0, f"best {flt.keep} go to the normal checks"))
    out.stopped = stop
    return out


def region(cands, flt: Filters, s: dict | None = None) -> tuple[float, float, float, str] | None:
    """(lat, lon, radius m, source) of the region to search: the analyst's centre, else the best possible place."""
    s = s or settings()
    lo, hi = float(s["region"]["min_km"]) * 1000, float(s["region"]["max_km"]) * 1000
    if flt.lat is not None and flt.lon is not None:
        r = (flt.radius_km * 1000) or float(s["region"]["default_km"]) * 1000
        return flt.lat, flt.lon, min(hi, max(lo, r)), "set by the analyst"
    if not cands:
        return None
    c = cands[0]
    r = (flt.radius_km * 1000) or max(float(s["region"]["default_km"]) * 1000, c.radius_m or 0.0)
    return c.lat, c.lon, min(hi, max(lo, r)), f"around {c.name}"


def near_any(lat: float, lon: float, cands, metres: float) -> bool:
    return any(haversine(lat, lon, c.lat, c.lon) <= metres for c in cands)
