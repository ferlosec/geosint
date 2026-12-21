"""Named-place hypotheses ("this resembles <place>"), checked against Wikidata, OpenStreetMap and photos.

A model's landmark name is a hypothesis. It becomes a possible place only when:
1. Wikidata has an item whose label or alias matches the name on its distinctive part, with coordinates (P625);
2. the item's type (P31, with P279 subclasses) is in a family the photo's clues can show (data/type_families.toml).
OpenStreetMap then says whether the place is mapped at that spot, and geotagged Wikimedia Commons photos
around it are compared with the input image (keypoints, and open_clip when installed).

APIs: https://www.wikidata.org/w/api.php (wbsearchentities, wbgetentities), https://query.wikidata.org (SPARQL),
https://commons.wikimedia.org/w/api.php (geosearch). No keys.
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field

from geosint import refdata, text
from geosint.geo import haversine
from geosint.net import Net

WIKIDATA = "https://www.wikidata.org/w/api.php"
SPARQL = "https://query.wikidata.org/sparql"
NAME_MATCH = 0.8  # similarity of distinctive name parts (text.similar) to accept a Wikidata item
SEARCH_LIMIT = 7
FAMILY_MATCH = 0.8  # weight when the place is in the right family but not of an exact tag the photo shows
OSM_NEAR_M = 1000  # an OSM object with the name this close to the Wikidata point: mapped at that spot
MAX_AREA_KM2 = 2500  # Wikidata area (P2046) above this: a region, its point says nothing about where a photo was taken
MAX_EXTENT_M = 100_000  # OSM bounding box diagonal above this: the same
KM2 = "http://www.wikidata.org/entity/Q712226"  # square kilometre


@dataclass
class Place:
    query: str
    qid: str = ""
    label: str = ""
    description: str = ""
    lat: float | None = None
    lon: float | None = None
    families: list[str] = field(default_factory=list)
    family_ok: bool = False
    name_score: float = 0.0
    osm: str = ""  # class=type of the OSM object with that name near the point
    osm_m: float | None = None
    reason: str = ""  # why it was rejected, empty when kept
    mismatch: bool = False  # a place of another type than the photo shows: the name is not confirmed
    missing: bool = False  # no place with that name was found
    extent_m: float = 0.0  # size of the mapped feature, from its OpenStreetMap bounds
    cached: bool = False

    @property
    def url(self) -> str:
        return f"https://www.wikidata.org/wiki/{self.qid}" if self.qid else ""

    @property
    def family_label(self) -> str:
        fams = refdata.load("type_families.toml")["family"]
        return ", ".join(fams[f]["label"] for f in self.families if f in fams)


def families_for(kinds: set[str]) -> set[str]:
    """Families a photo with these clue kinds can show."""
    fams = refdata.load("type_families.toml")["family"]
    return {k for k, f in fams.items() if set(f["kinds"]) & kinds}


def _search(net: Net, name: str, lang: str) -> tuple[list[str], bool]:
    ids, cached = [], True
    for lg in dict.fromkeys([lang or "en", "en"]):
        e = net.request("GET", WIKIDATA, params={
            "action": "wbsearchentities", "search": name[:200], "language": lg, "uselang": lg, "type": "item",
            "limit": SEARCH_LIMIT, "format": "json"}, engine="landmark")
        cached &= e["cached"]
        ids += [x["id"] for x in (e.get("json") or {}).get("search", []) if x["id"] not in ids]
    return ids, cached


def _entities(net: Net, ids: list[str], props: str) -> tuple[dict, bool]:
    if not ids:
        return {}, True
    e = net.request("GET", WIKIDATA, params={"action": "wbgetentities", "ids": "|".join(ids[:50]), "props": props,
                                             "format": "json"}, engine="landmark")
    return (e.get("json") or {}).get("entities") or {}, e["cached"]


def _coords(ent: dict) -> tuple[float, float] | None:
    for cl in (ent.get("claims") or {}).get("P625", []):
        v = ((cl.get("mainsnak") or {}).get("datavalue") or {}).get("value") or {}
        if "latitude" in v:
            return float(v["latitude"]), float(v["longitude"])
    return None


def _p31(ent: dict) -> list[str]:
    out = []
    for cl in (ent.get("claims") or {}).get("P31", []):
        v = ((cl.get("mainsnak") or {}).get("datavalue") or {}).get("value") or {}
        if v.get("id"):
            out.append(v["id"])
    return out


def _area_km2(ent: dict) -> float | None:
    for cl in (ent.get("claims") or {}).get("P2046", []):
        v = ((cl.get("mainsnak") or {}).get("datavalue") or {}).get("value") or {}
        if v.get("unit") == KM2:
            try:
                return abs(float(v["amount"]))
            except (KeyError, ValueError):
                return None
    return None


def _names(ent: dict) -> list[str]:
    out = [v["value"] for v in (ent.get("labels") or {}).values()]
    out += [a["value"] for vals in (ent.get("aliases") or {}).values() for a in vals]
    return list(dict.fromkeys(out))


def _generic(net: Net, class_ids: list[str]) -> set[str]:
    """Words of the item's type labels in every language: "church", "Kirche", ... cut from names before comparing."""
    ents, _ = _entities(net, class_ids, "labels")
    return {w for ent in ents.values() for v in (ent.get("labels") or {}).values() for w in text.plain_words(v["value"])}


def _families(net: Net, qid: str) -> tuple[list[str], bool]:
    fams = refdata.load("type_families.toml")["family"]
    roots = {q: k for k, f in fams.items() for q in f["wikidata"]}
    values = " ".join(f"wd:{q}" for q in roots)
    query = f"SELECT DISTINCT ?f WHERE {{ VALUES ?f {{ {values} }} wd:{qid} wdt:P31/wdt:P279* ?f . }}"
    e = net.request("GET", SPARQL, params={"query": query, "format": "json"}, engine="landmark", timeout=60)
    rows = ((e.get("json") or {}).get("results") or {}).get("bindings") or []
    got = [roots[b["f"]["value"].rsplit("/", 1)[-1]] for b in rows if b["f"]["value"].rsplit("/", 1)[-1] in roots]
    return list(dict.fromkeys(got)), e["cached"]


def resolve(net: Net, name: str, kinds: set[str], lang: str = "", near=None) -> Place:
    """Find the named place in Wikidata and test its type against what the photo shows."""
    pl = Place(query=name)
    try:
        ids, pl.cached = _search(net, name, lang)
        ents, c2 = _entities(net, ids, "labels|aliases|claims|descriptions")
    except Exception as exc:  # noqa: BLE001 - a lookup failure leaves the name unchecked
        pl.reason = f"the Wikidata lookup did not answer ({type(exc).__name__})"
        return pl
    best = None
    for qid in ids:
        ent = ents.get(qid) or {}
        co = _coords(ent)
        if co is None:
            continue
        generic = _generic(net, _p31(ent))
        score = max((text.similar(name, n, generic) for n in _names(ent)), default=0.0)
        if near is not None:  # prefer the item close to where other signals point
            score -= 0.05 * min(1.0, haversine(near[0], near[1], *co) / 500_000)
        if best is None or score > best[0]:
            best = (score, qid, ent, co)
    if best is None or best[0] < NAME_MATCH:
        pl.reason = "no Wikidata place with that name and coordinates"
        pl.missing = True
        return pl
    pl.name_score, pl.qid, ent, (pl.lat, pl.lon) = round(best[0], 2), best[1], best[2], best[3]
    pl.label = ((ent.get("labels") or {}).get(lang) or (ent.get("labels") or {}).get("en")
                or next(iter((ent.get("labels") or {}).values()), {"value": name}))["value"]
    pl.description = ((ent.get("descriptions") or {}).get("en") or {}).get("value", "")
    area = _area_km2(ent)
    if area is not None and area > MAX_AREA_KM2:
        pl.reason = f"it covers {area:,.0f} km², too large to place a photo"
        return pl
    try:
        pl.families, c3 = _families(net, pl.qid)
    except Exception as exc:  # noqa: BLE001
        pl.reason = f"the type lookup did not answer ({type(exc).__name__})"
        return pl
    pl.cached = pl.cached and c2 and c3
    allowed = families_for(kinds)
    pl.family_ok = bool(set(pl.families) & allowed)
    if not pl.families:
        pl.reason = "its type is not a kind of place a photo can show"
    elif not pl.family_ok:
        pl.reason = f"it is a {pl.family_label}, which the photo does not show"
        pl.mismatch = True
    return pl


def osm_check(net: Net, pl: Place) -> None:
    """Is a place with this name mapped near the Wikidata point? Records the OSM class=type and distance."""
    from geosint.verify import geocode

    if pl.lat is None:
        return
    d = 0.05
    try:
        hit = geocode.search(net, pl.label, "", (pl.lat - d, pl.lat + d, pl.lon - d, pl.lon + d))
    except Exception:  # noqa: BLE001
        return
    if hit is not None:
        dist = haversine(pl.lat, pl.lon, hit.lat, hit.lon)
        if dist <= OSM_NEAR_M:
            pl.osm, pl.osm_m, pl.extent_m = hit.kind, round(dist), float(hit.extent_m())
            if hit.extent_m() > MAX_EXTENT_M:
                pl.reason = f"it is {hit.extent_m() / 1000:,.0f} km across, too large to place a photo"


def osm_family(kind: str) -> str:
    """Family of an OSM class=type, from the osm tag lists in data/type_families.toml."""
    k, _, v = kind.partition("=")
    for name, f in refdata.load("type_families.toml")["family"].items():
        for tag in f["osm"]:
            tk, _, tv = tag.partition("=")
            if tk == k and tv in (v, "*"):
                return name
    return ""


# -- visual check ---------------------------------------------------------------

STRONG_INLIERS = 40  # SIFT matches consistent with one camera geometry (MAGSAC fundamental matrix)
WEAK_INLIERS = 25  # unrelated photos give 5-19 (measured on unrelated pairs), not calibrated yet
MAX_ASPECT = 3.0  # panoramas and strips: matches on a thin band fit any geometry
MIN_SPREAD = 0.05  # inlier points must cover this share of both images (bounding box area)
# open_clip ViT-B-32 cosine similarity. Measured on test photos: photos of the same
# building 0.72-0.81, other places 0.30-0.45. Not calibrated yet.
CLIP_STRONG = 0.7
REF_WIDTH = 800
LOWE_RATIO = 0.75  # Lowe 2004, Distinctive Image Features from Scale-Invariant Keypoints, section 7.1


@dataclass
class Match:
    page: str
    thumb: str
    title: str
    lat: float
    lon: float
    distance_m: float
    inliers: int
    clip: float | None
    strong: bool
    source: str = "Wikimedia Commons"
    pairs: list = field(default_factory=list)  # matched points [xa, ya, xb, yb], fractions of each image


def _gray(img, side: int = REF_WIDTH):
    import numpy as np

    im = img.convert("L")
    im.thumbnail((side, side))
    return np.asarray(im)


MAX_PAIRS = 40  # matched point pairs kept for the comparison view


def keypoint_inliers(a, b) -> int:
    """SIFT keypoints, Lowe ratio test, RANSAC fundamental matrix: matches that fit one 3D scene seen twice."""
    return keypoint_match(a, b)[0]


def keypoint_match(a, b) -> tuple[int, list[list[float]]]:
    """(inliers, up to MAX_PAIRS matched point pairs [xa, ya, xb, yb] as fractions of each image)."""
    import cv2
    import numpy as np

    ga, gb = _gray(a), _gray(b)
    if any(max(g.shape) / max(1, min(g.shape)) > MAX_ASPECT for g in (ga, gb)):
        return 0, []
    sift = cv2.SIFT_create(nfeatures=2000)
    ka, da = sift.detectAndCompute(ga, None)
    kb, db = sift.detectAndCompute(gb, None)
    if da is None or db is None or len(ka) < 8 or len(kb) < 8:
        return 0, []
    pairs = cv2.BFMatcher(cv2.NORM_L2).knnMatch(da, db, k=2)
    good = [m for m, n in (p for p in pairs if len(p) == 2) if m.distance < LOWE_RATIO * n.distance]
    if len(good) < 8:
        return 0, []
    pa = np.float32([ka[m.queryIdx].pt for m in good])
    pb = np.float32([kb[m.trainIdx].pt for m in good])
    method = getattr(cv2, "USAC_MAGSAC", cv2.FM_RANSAC)
    _, mask = cv2.findFundamentalMat(pa, pb, method, 3.0, 0.999)
    if mask is None:
        return 0, []
    keep = mask.ravel().astype(bool)
    if not _spread(pa[keep], ga.shape) or not _spread(pb[keep], gb.shape):
        return 0, []
    pa, pb = pa[keep], pb[keep]
    step = max(1, len(pa) // MAX_PAIRS)
    pairs = [[round(float(x0) / ga.shape[1], 4), round(float(y0) / ga.shape[0], 4), round(float(x1) / gb.shape[1], 4),
              round(float(y1) / gb.shape[0], 4)] for (x0, y0), (x1, y1) in list(zip(pa, pb, strict=True))[::step][:MAX_PAIRS]]
    return int(keep.sum()), pairs


def _spread(pts, shape) -> bool:
    if len(pts) < 8:
        return False
    w = pts[:, 0].max() - pts[:, 0].min()
    h = pts[:, 1].max() - pts[:, 1].min()
    return (w * h) / float(shape[0] * shape[1]) >= MIN_SPREAD


_CLIP = None


def clip_available() -> bool:
    import importlib.util

    return importlib.util.find_spec("open_clip") is not None and importlib.util.find_spec("torch") is not None


def clip_similarity(a, b) -> float | None:
    """Cosine similarity of open_clip image embeddings; None when open_clip is not installed."""
    global _CLIP
    try:
        import open_clip
        import torch
    except ImportError:
        return None
    if _CLIP is None:
        model, _, pre = open_clip.create_model_and_transforms("ViT-B-32", pretrained="laion2b_s34b_b79k")
        _CLIP = (model.eval(), pre)
    model, pre = _CLIP
    with torch.no_grad():
        e = model.encode_image(torch.stack([pre(a.convert("RGB")), pre(b.convert("RGB"))]))
        e = e / e.norm(dim=-1, keepdim=True)
    return round(float(e[0] @ e[1]), 3)


def visual(net: Net, img, lat: float, lon: float, radius_m: float = 500, limit: int = 12, qid: str = "",
           exclude: frozenset[str] = frozenset(), clip: bool = True, cfg=None) -> tuple[Match | None, int]:
    """Best match among Commons photos of the place (depicts, P180), geotagged around it, and, with cfg,
    street-level photos around it from every open source.

    Returns (match or None, photos compared).
    """
    from PIL import Image

    from geosint.verify import commons

    photos = []
    try:
        if qid:
            photos += commons.depicts(net, qid, limit, width=REF_WIDTH, lat=lat, lon=lon)
        photos += commons.nearby(net, lat, lon, radius_m, limit, width=REF_WIDTH)
    except Exception:  # noqa: BLE001
        pass
    if cfg is not None:
        from geosint import streetlevel

        photos += [p for p in streetlevel.search(net, cfg, lat, lon, radius_m, limit)[0] if p.source != "Wikimedia Commons"]
    seen: set[str] = set()
    photos = [p for p in photos if p.title not in exclude and not (p.thumb in seen or seen.add(p.thumb))]
    best, n = None, 0
    for ph in photos:
        try:
            data, _ = net.cached_bytes(ph.thumb, engine="visual")
            ref = Image.open(io.BytesIO(data))
            ref.load()
        except Exception:  # noqa: BLE001 - one bad download does not stop the comparison
            continue
        n += 1
        inl, pairs = keypoint_match(img, ref)
        sim = clip_similarity(img, ref) if clip else None
        strong = inl >= STRONG_INLIERS or (sim is not None and sim >= CLIP_STRONG)
        m = Match(ph.page, ph.thumb, ph.title, ph.lat, ph.lon, ph.distance_m, inl, sim, strong,
                  getattr(ph, "source", "Wikimedia Commons"), pairs)
        if best is None or (m.strong, m.inliers, m.clip or 0) > (best.strong, best.inliers, best.clip or 0):
            best = m
    return best, n
