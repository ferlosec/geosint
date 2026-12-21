"""Street-level photos near a point, from every open source, thumbnails only.

Sources, without keys: Wikimedia Commons (geotagged files), Panoramax (federated API), KartaView
(public API v2). With MAPILLARY_TOKEN: Mapillary (Graph API). Each photo keeps its source, page and
licence. search() asks every source around one point; area() covers a region with a grid of points
and returns the photos most like the input image, each confirmed by matching keypoints.
"""

from __future__ import annotations

import io
import math
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from geosint.config import Config
from geosint.geo import haversine
from geosint.net import Net, OfflineMiss

PANORAMAX = "https://api.panoramax.xyz/api/search"  # the federated catalogue: every Panoramax instance
KARTAVIEW = "https://api.kartaview.org/2.0/photo/"
MAPILLARY = "https://graph.mapillary.com/images"
MAPILLARY_FIELDS = "id,thumb_1024_url,captured_at,compass_angle,computed_geometry,creator"
PER_SOURCE = 12  # photos asked from each source around one point
GRID_MAX = 3  # an area search uses at most GRID_MAX x GRID_MAX points
SHORTLIST = 12  # photos most like the input (image similarity) that get the keypoint check
THUMB_WIDTH = 640


@dataclass
class Photo:
    source: str
    title: str
    lat: float
    lon: float
    distance_m: float
    thumb: str
    page: str
    licence: str = ""
    heading: float | None = None
    taken: str = ""


def _bbox(lat: float, lon: float, radius_m: float) -> tuple[float, float, float, float]:
    d = radius_m / 111_320
    dl = d / max(0.05, math.cos(math.radians(lat)))
    return lon - dl, lat - d, lon + dl, lat + d


def commons(net: Net, lat: float, lon: float, radius_m: float, limit: int = PER_SOURCE) -> list[Photo]:
    from geosint.verify import commons as wc

    return [Photo("Wikimedia Commons", p.title, p.lat, p.lon, p.distance_m, p.thumb, p.page, "see file page")
            for p in wc.nearby(net, lat, lon, radius_m, limit, width=THUMB_WIDTH)]


def panoramax(net: Net, lat: float, lon: float, radius_m: float, limit: int = PER_SOURCE) -> list[Photo]:
    w, s, e, n = _bbox(lat, lon, radius_m)
    res = net.request("GET", PANORAMAX, params={"bbox": f"{w:.6f},{s:.6f},{e:.6f},{n:.6f}", "limit": limit}, engine="panoramax")
    out = []
    for f in (res.get("json") or {}).get("features") or [] if res.get("status") == 200 else []:
        co = (f.get("geometry") or {}).get("coordinates") or []
        thumb = ((f.get("assets") or {}).get("thumb") or {}).get("href") or (f.get("properties") or {}).get("geovisio:thumbnail")
        if len(co) < 2 or not thumb:
            continue
        p = f.get("properties") or {}
        page = next((x.get("href") for x in f.get("links") or [] if x.get("rel") == "self"), "")
        out.append(Photo("Panoramax", f"Panoramax {f.get('id', '')[:8]}", co[1], co[0], haversine(lat, lon, co[1], co[0]),
                         thumb, page, p.get("license", ""), p.get("view:azimuth"), str(p.get("datetime") or "")[:10]))
    return out


def kartaview(net: Net, lat: float, lon: float, radius_m: float, limit: int = PER_SOURCE) -> list[Photo]:
    res = net.request("GET", KARTAVIEW, params={"lat": f"{lat:.6f}", "lng": f"{lon:.6f}", "radius": int(radius_m),
                                                 "itemsPerPage": limit}, engine="kartaview")
    data = ((res.get("json") or {}).get("result") or {}).get("data") or [] if res.get("status") == 200 else []
    out = []
    for it in data:
        try:
            plat, plon = float(it["lat"]), float(it["lng"])
        except (KeyError, TypeError, ValueError):
            continue
        thumb = it.get("imageThUrl") or it.get("fileurlTh")
        if not thumb:
            continue
        try:
            heading = float(it.get("heading"))
        except (TypeError, ValueError):
            heading = None
        out.append(Photo("KartaView", f"KartaView {it.get('id', '')}", plat, plon, haversine(lat, lon, plat, plon), thumb,
                         f"https://kartaview.org/details/{it.get('sequenceId', '')}/{it.get('sequenceIndex', '')}",
                         "CC BY-SA 4.0", heading, str(it.get("shotDate") or "")[:10]))
    return out


def mapillary(net: Net, cfg: Config, lat: float, lon: float, radius_m: float, limit: int = PER_SOURCE) -> list[Photo]:
    token = cfg.key("mapillary")
    if not token:
        return []
    w, s, e, n = _bbox(lat, lon, radius_m)
    res = net.request("GET", MAPILLARY, params={"access_token": token, "fields": MAPILLARY_FIELDS,
                                                 "bbox": f"{w:.6f},{s:.6f},{e:.6f},{n:.6f}", "limit": limit}, engine="mapillary")
    out = []
    for it in ((res.get("json") or {}).get("data") or []) if res.get("status") == 200 else []:
        co = (it.get("computed_geometry") or {}).get("coordinates")
        if not co or not it.get("thumb_1024_url"):
            continue
        out.append(Photo("Mapillary", f"Mapillary {it['id']}", co[1], co[0], haversine(lat, lon, co[1], co[0]),
                         it["thumb_1024_url"], f"https://www.mapillary.com/app/?pKey={it['id']}", "CC BY-SA 4.0",
                         it.get("compass_angle"), str(it.get("captured_at") or "")))
    return out


def sources(cfg: Config) -> list[str]:
    return ["Wikimedia Commons", "Panoramax", "KartaView"] + (["Mapillary"] if cfg.key("mapillary") else [])


def search(net: Net, cfg: Config, lat: float, lon: float, radius_m: float, limit: int = PER_SOURCE) -> tuple[list[Photo], list[str]]:
    """Photos from every source around one point, nearest first. Also the sources that failed."""
    jobs = {"Wikimedia Commons": lambda: commons(net, lat, lon, radius_m, limit),
            "Panoramax": lambda: panoramax(net, lat, lon, radius_m, limit),
            "KartaView": lambda: kartaview(net, lat, lon, radius_m, limit)}
    if cfg.key("mapillary"):
        jobs["Mapillary"] = lambda: mapillary(net, cfg, lat, lon, radius_m, limit)
    out, failed = [], []
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        futs = {name: pool.submit(fn) for name, fn in jobs.items()}
        for name, fut in futs.items():
            try:
                out += fut.result()
            except OfflineMiss:
                pass  # offline and not in the cache: no photos, no failure
            except Exception:  # noqa: BLE001 - one source down does not stop the others; named in the result
                failed.append(name)
    seen: set[str] = set()
    out = [p for p in out if not (p.thumb in seen or seen.add(p.thumb))]
    return sorted(out, key=lambda p: p.distance_m), failed


def grid(lat: float, lon: float, radius_m: float) -> list[tuple[float, float, float]]:
    """Points that cover a circle: (lat, lon, search radius). One point for a small area, up to GRID_MAX² for a large one."""
    per = 1 if radius_m <= 1000 else 2 if radius_m <= 4000 else GRID_MAX
    if per == 1:
        return [(lat, lon, radius_m)]
    step = 2 * radius_m / per
    cell = step / math.sqrt(2) + 1
    pts = []
    for i in range(per):
        for j in range(per):
            dy = -radius_m + step * (i + 0.5)
            dx = -radius_m + step * (j + 0.5)
            pts.append((lat + dy / 111_320, lon + dx / (111_320 * max(0.05, math.cos(math.radians(lat)))), min(cell, 10_000)))
    return pts


@dataclass
class Found:
    photo: Photo
    inliers: int
    clip: float | None
    strong: bool
    pairs: list = field(default_factory=list)  # matched points [xa, ya, xb, yb], fractions of each image


def area(net: Net, cfg: Config, img, lat: float, lon: float, radius_m: float, exclude: frozenset[str] = frozenset(),
         clip: bool = True) -> tuple[Found | None, int, list[str]]:
    """The photo in the area most like the input. Returns (best, photos compared, sources that failed).

    Every thumbnail is ranked by image similarity (open_clip); the SHORTLIST best get the keypoint
    check. Without open_clip every photo gets the keypoint check.
    """
    from PIL import Image

    from geosint.verify import landmark

    photos, failed = [], set()
    for plat, plon, r in grid(lat, lon, radius_m):
        ph, bad = search(net, cfg, plat, plon, r)
        photos += ph
        failed.update(bad)
    seen: set[str] = set()
    photos = [p for p in photos if p.title not in exclude and not (p.thumb in seen or seen.add(p.thumb))]
    loaded = []
    for p in photos:
        try:
            data, _ = net.cached_bytes(p.thumb, engine="streetlevel")
            ref = Image.open(io.BytesIO(data))
            ref.load()
        except Exception:  # noqa: BLE001 - one bad download does not stop the comparison
            continue
        loaded.append((p, ref))
    use_clip = clip and landmark.clip_available()
    ranked = [(p, ref, landmark.clip_similarity(img, ref) if use_clip else None) for p, ref in loaded]
    if use_clip:
        ranked.sort(key=lambda x: -(x[2] or 0))
        ranked = ranked[:SHORTLIST]
    best = None
    for p, ref, sim in ranked:
        inl, pairs = landmark.keypoint_match(img, ref)
        strong = inl >= landmark.STRONG_INLIERS or (sim is not None and sim >= landmark.CLIP_STRONG)
        f = Found(p, inl, sim, strong, pairs)
        if best is None or (f.strong, f.inliers, f.clip or 0) > (best.strong, best.inliers, best.clip or 0):
            best = f
    return best, len(loaded), sorted(failed)


def nearest(net: Net, cfg: Config, lat: float, lon: float, radius_m: float = 200) -> dict | None:
    """The nearest street-level photo for the web console's Street view, from any source."""
    photos, _ = search(net, cfg, lat, lon, radius_m, limit=PER_SOURCE)
    if not photos:
        return None
    p = photos[0]
    return {"id": p.title, "thumb": p.thumb, "lat": p.lat, "lon": p.lon, "distance_m": round(p.distance_m),
            "heading": p.heading, "captured_at": p.taken, "page": p.page, "source": p.source, "licence": p.licence}
