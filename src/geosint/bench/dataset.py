"""Benchmark dataset: geotagged Wikimedia Commons photos, drawn by area type and continent.

The manifest (bench/manifest.csv) is the frozen dataset: file page, thumbnail URL, camera position, country,
continent, area type, licence and author. Images are never stored in the repository; `fetch` downloads a
thumbnail, removes location, time and caption metadata, and checks the result against the manifest hash.
"""

from __future__ import annotations

import csv
import hashlib
import html
import io
import json
import math
import random
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, fields
from datetime import date
from pathlib import Path

from geosint import config
from geosint.geo import haversine as haversine_m
from geosint.net import Net

DATA = Path(__file__).resolve().parents[1] / "data"
MANIFEST = Path("bench") / "manifest.csv"

# EXIF tags that give away where or when, or carry a caption: GPS IFD, dates, sub-seconds, time offsets,
# description, user comment, maker note (vendor blocks hold dates and positions), Windows XP title fields.
GPS_IFD, EXIF_IFD = 0x8825, 0x8769
DROP_IFD0 = {0x0132, 0x010E, 0x9C9B, 0x9C9C, 0x9C9D, 0x9C9E, 0x9C9F}
DROP_EXIF = {0x9003, 0x9004, 0x9010, 0x9011, 0x9012, 0x9290, 0x9291, 0x9292, 0x9286, 0x927C}


def settings() -> dict:
    try:
        import tomllib
    except ImportError:  # Python 3.10
        import tomli as tomllib
    return tomllib.loads((DATA / "bench.toml").read_text("utf-8"))


@dataclass
class Item:
    id: str
    file: str  # Commons file title, never shown to the tool
    page: str
    thumb: str
    original: str
    lat: float
    lon: float
    country: str  # ISO 3166-1 alpha-2, from the reverse geocoder at the camera position
    continent: str
    area: str  # urban, suburban_rural, landscape
    built_up: float  # WorldCover built-up share around the camera
    licence: str
    author: str
    sha256: str  # of the stripped thumbnail

    @property
    def name(self) -> str:
        return f"{self.id}.jpg"


def read(path: Path = MANIFEST) -> list[Item]:
    with path.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    out = []
    for r in rows:
        r["lat"], r["lon"], r["built_up"] = float(r["lat"]), float(r["lon"]), float(r["built_up"])
        out.append(Item(**{f.name: r[f.name] for f in fields(Item)}))
    return out


def write(items: list[Item], path: Path = MANIFEST, meta: dict | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=[f.name for f in fields(Item)])
        w.writeheader()
        for it in items:
            w.writerow(asdict(it))
    if meta is not None:
        path.with_suffix(".meta.json").write_text(json.dumps(meta, indent=1, ensure_ascii=False) + "\n", "utf-8")


# ---------------------------------------------------------------- metadata removal
def _clean_exif(payload: bytes) -> bytes:
    """EXIF block without position, time and caption tags; b'' when nothing useful is left."""
    from PIL import Image

    ex = Image.Exif()
    ex.load(payload)
    for t in DROP_IFD0 | {GPS_IFD}:
        ex.pop(t, None)
    sub = ex.get_ifd(EXIF_IFD)
    for t in DROP_EXIF:
        sub.pop(t, None)
    if not len(ex) and not sub:
        return b""
    data = ex.tobytes()
    return data if data.startswith(b"Exif\x00\x00") else b"Exif\x00\x00" + data


def strip(data: bytes) -> bytes:
    """JPEG with location, time and caption metadata removed. Pixel data is copied unchanged."""
    if data[:2] != b"\xff\xd8":
        raise ValueError("not a JPEG")
    out, i = [b"\xff\xd8"], 2
    while i + 4 <= len(data):
        if data[i] != 0xFF:
            raise ValueError("broken JPEG marker")
        m = data[i + 1]
        if m == 0xFF:  # fill byte
            i += 1
            continue
        if m == 0xDA:  # start of scan: the rest is image data
            out.append(data[i:])
            break
        if m == 0x01 or 0xD0 <= m <= 0xD7:
            out.append(data[i:i + 2])
            i += 2
            continue
        n = int.from_bytes(data[i + 2:i + 4], "big")
        seg = data[i:i + 2 + n]
        i += 2 + n
        if m == 0xE1 and seg[4:10] == b"Exif\x00\x00":
            body = _clean_exif(seg[4:])
            seg = b"\xff\xe1" + (len(body) + 2).to_bytes(2, "big") + body if body else b""
        elif m in (0xE1, 0xED, 0xFE) or 0xE3 <= m <= 0xEF and m != 0xEE:  # XMP, IPTC, comments, vendor APPn
            seg = b""
        out.append(seg)
    return b"".join(out)


# ---------------------------------------------------------------- images
def cache_dir() -> Path:
    return config.cache_dir() / "bench"


def fetch(it: Item, net: Net, with_exif: bool = False) -> Path:
    """Local copy of the image: the stripped thumbnail, or with_exif the original file as published."""
    d = cache_dir() / ("original" if with_exif else "stripped")
    p = d / (it.name if not with_exif else f"{it.id}{Path(it.original).suffix.lower() or '.jpg'}")
    if p.is_file():
        return p
    data, _ = net.get_bytes(it.original if with_exif else it.thumb, engine="bench")
    if not with_exif:
        data = strip(data)
        got = hashlib.sha256(data).hexdigest()
        if it.sha256 and got != it.sha256:
            raise ValueError(f"{it.id}: thumbnail changed on Commons (sha256 {got[:12]}, manifest {it.sha256[:12]})")
    d.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    return p


# ---------------------------------------------------------------- drawing the sample
def _text(v: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", v or ""))).strip()


def search(net: Net, query: str, width: int) -> list[dict]:
    """One random page of Commons search results with camera position, URLs, licence and author."""
    s = settings()["sample"]
    e = net.request("GET", s["api"], engine="bench", cacheable=False, params={
        "action": "query", "format": "json", "generator": "search", "gsrsearch": query, "gsrnamespace": 6,
        "gsrlimit": 50, "gsrsort": "random", "prop": "coordinates|imageinfo", "colimit": "max", "coprimary": "primary",
        "iiprop": "url|extmetadata|mime", "iiurlwidth": width, "iiextmetadatafilter": "LicenseShortName|Artist"})
    out = []
    for p in ((e.get("json") or {}).get("query") or {}).get("pages", {}).values():
        co, ii = (p.get("coordinates") or [{}])[0], (p.get("imageinfo") or [{}])[0]
        if "lat" not in co or not ii.get("thumburl") or ii.get("mime") != "image/jpeg" or co.get("globe", "earth") != "earth":
            continue
        meta = ii.get("extmetadata") or {}
        out.append({"file": p["title"], "page": ii.get("descriptionurl", ""), "thumb": ii["thumburl"], "original": ii.get("url", ""),
                    "lat": float(co["lat"]), "lon": float(co["lon"]),
                    "licence": _text((meta.get("LicenseShortName") or {}).get("value", "")),
                    "author": _text((meta.get("Artist") or {}).get("value", ""))[:120]})
    return out


def area_type(net: Net, lat: float, lon: float) -> tuple[str, float] | None:
    from geosint.verify import nature

    a = settings()["area"]
    shares, _ = nature.landcover_shares(net, lat, lon, radius_m=a["radius_m"])
    if not shares:
        return None
    b = shares.get(int(a["built_up_class"]), 0.0)
    return ("urban" if b >= a["urban_min"] else "landscape" if b <= a["landscape_max"] else "suburban_rural"), round(b, 3)


def quotas(size: int) -> dict[str, int]:
    shares = settings()["sample"]["areas"]
    q = {k: int(size * v) for k, v in shares.items()}
    for k in sorted(shares, key=lambda k: size * shares[k] - q[k], reverse=True)[: size - sum(q.values())]:
        q[k] += 1
    return q


def build(net: Net, size: int, seed: int = 0, progress: Callable[[str], None] = print) -> tuple[list[Item], dict]:
    """Draw `size` images: area quotas exactly, continents as even as Commons allows."""
    from geosint.verify import geocode

    s = settings()["sample"]
    conts = json.loads((DATA / "continents.json").read_text("utf-8"))["countries"]
    points = json.loads((DATA / "countries.json").read_text("utf-8"))["countries"]
    rng = random.Random(seed)
    want = quotas(size)
    cap = {a: math.ceil(n / len(s["continents"])) for a, n in want.items()}
    count: dict[tuple[str, str], int] = {}
    authors: dict[str, int] = {}
    taken: list[Item] = []
    spare: list[dict] = []  # classified but over a continent cap: used when a continent runs dry
    seen: set[str] = set()

    def area_full(a: str) -> bool:
        return sum(v for (x, _), v in count.items() if x == a) >= want[a]

    def room(cont: str) -> bool:
        return any(not area_full(a) and count.get((a, cont), 0) < cap[a] for a in want)

    def accept(c: dict) -> None:
        data, _ = net.get_bytes(c["thumb"], engine="bench")
        sha = hashlib.sha256(strip(data)).hexdigest()
        it = Item(id=f"b{len(taken) + 1:04d}", sha256=sha, **{k: c[k] for k in (
            "file", "page", "thumb", "original", "lat", "lon", "country", "continent", "area", "built_up", "licence", "author")})
        taken.append(it)
        count[(it.area, it.continent)] = count.get((it.area, it.continent), 0) + 1
        authors[it.author] = authors.get(it.author, 0) + 1
        progress(f"{len(taken)}/{size}  {it.area:<15} {it.continent}")

    for n in range(s["max_searches"]):
        if len(taken) >= size:
            break
        need = [c for c in s["continents"] if room(c)]
        if not need:
            break
        if n % 4 == 0:
            query = s["search"]
        else:  # around a random country of the continent with the most room
            cont = max(need, key=lambda c: sum(cap[a] - count.get((a, c), 0) for a in want if not area_full(a)) + rng.random())
            cc = rng.choice([k for k, v in conts.items() if v == cont and k in points])
            query = f'{s["search"]} nearcoord:{s["near_km"]}km,{points[cc]["lat"]},{points[cc]["lon"]}'
        try:
            batch = search(net, query, s["thumb_width"])
        except Exception as exc:  # noqa: BLE001 - one failed search does not end the draw
            progress(f"search failed: {exc}")
            continue
        for c in batch:
            if len(taken) >= size or c["file"] in seen:
                continue
            seen.add(c["file"])
            if authors.get(c["author"], 0) >= s["max_per_author"]:
                continue
            if any(haversine_m(c["lat"], c["lon"], t.lat, t.lon) < s["min_spacing_m"] for t in taken):
                continue
            try:
                place = geocode.reverse(net, c["lat"], c["lon"], zoom=3)
            except Exception:  # noqa: BLE001
                continue
            if place is None or not place.country:
                continue
            c["country"], c["continent"] = place.country.upper(), conts.get(place.country.upper(), "")
            if c["continent"] not in s["continents"] or not room(c["continent"]):
                continue
            try:
                at = area_type(net, c["lat"], c["lon"])
            except Exception:  # noqa: BLE001
                continue
            if at is None:
                continue
            c["area"], c["built_up"] = at
            if area_full(c["area"]):
                continue
            if count.get((c["area"], c["continent"]), 0) >= cap[c["area"]]:
                spare.append(c)
                continue
            try:
                accept(c)
            except Exception as exc:  # noqa: BLE001
                progress(f"skipped {c['file']}: {exc}")
    for c in spare:  # continents that ran dry: fill the area quota from the rest
        if len(taken) >= size:
            break
        if not area_full(c["area"]) and not any(haversine_m(c["lat"], c["lon"], t.lat, t.lon) < s["min_spacing_m"] for t in taken):
            try:
                accept(c)
            except Exception:  # noqa: BLE001
                continue
    meta = {
        "built": date.today().isoformat(), "size": len(taken), "requested": size, "seed": seed,
        "query": s["search"], "source": s["source"], "area": settings()["area"]["source"],
        "continents_source": settings()["continents"]["source"],
        "areas": {a: sum(1 for t in taken if t.area == a) for a in want},
        "continents": {c: sum(1 for t in taken if t.continent == c) for c in s["continents"]},
        "note": "Commons random order cannot be seeded; this manifest is the frozen dataset.",
    }
    return taken, meta


def check_strip(data: bytes) -> dict:
    """What is left in a stripped file, for tests and the run log."""
    from PIL import Image

    im = Image.open(io.BytesIO(data))
    ex = im.getexif()
    return {"gps": GPS_IFD in ex and bool(ex.get_ifd(GPS_IFD)), "dates": any(t in ex for t in DROP_IFD0 & {0x0132})
            or any(t in ex.get_ifd(EXIF_IFD) for t in DROP_EXIF), "xmp": b"http://ns.adobe.com/xap" in data[:65536]}
