"""Overpass checks: are the clue features present around a candidate?

One query per candidate. Elements are classified client-side against the same selectors,
so each feature gets its own MATCH or CONFLICT. The point that best fits all matched features
gives the anchor and the spread (worst distance to the nearest instance of each feature).
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

from geosint import refdata
from geosint import text as textnorm
from geosint.geo import haversine
from geosint.net import Net, OfflineMiss

URL = "https://overpass-api.de/api/interpreter"
# (endpoint, seconds to wait before trying it). The main instance first, again after a pause,
# then public mirrors. Responses are validated, so an error page is never taken as "nothing found".
SCHEDULE = (
    (URL, 0),
    ("https://overpass.openstreetmap.fr/api/interpreter", 2),
    ("https://overpass.kumi.systems/api/interpreter", 2),
    (URL, 8),
    ("https://maps.mail.ru/osm/tools/overpass/api/interpreter", 2),
    ("https://overpass.private.coffee/api/interpreter", 2),
    (URL, 20),
)
RETRY = {429, 502, 503, 504}
MIRROR_WAIT_S = 2


def schedule(endpoints: list[str] | None) -> tuple:
    """The endpoints to try, in order: the list from config.toml (`overpass = [...]`), else the built-in one."""
    if not endpoints:
        return SCHEDULE
    return tuple((u, 0 if i == 0 else MIRROR_WAIT_S) for i, u in enumerate(endpoints))
# one condition: ["key"], ["key"="v"], ["key"~"v",i]; values are quoted and may contain ] and escaped quotes
_COND = r'\["[^"]+"(?:(?:=|~|!=)"(?:[^"\\]|\\.)*")?(?:,i)?\]'
SEL = re.compile(r'^(nwr|node|way|relation)((?:' + _COND + r')+)$')
COND = re.compile(r'\["([^"]+)"(?:(=|~|!=)"((?:[^"\\]|\\.)*)")?(,i)?\]')
MAX_NAMES = 4


DEFAULT_SPECIFICITY = 0.5
GENERIC_MAX = 0.3  # at or below: found almost anywhere (squares, forests, bollards)
GENERIC_CAP = 0.3  # generic features together add at most this to a candidate's strength


def strength(passed: list[Feature]) -> float:
    """Specificity sum of the features found. Generic features are capped and count only next to a specific one."""
    specific = sum(ft.specificity for ft in passed if ft.specificity > GENERIC_MAX)
    if not specific:
        return 0.0
    return round(specific + min(GENERIC_CAP, sum(ft.specificity for ft in passed if ft.specificity <= GENERIC_MAX)), 2)


def possible(feats: list[Feature]) -> float:
    """Strength if every feature were found."""
    return strength(feats)


@dataclass
class Feature:
    key: str  # osm feature key or name:<text>
    label: str
    selectors: list[str]
    specificity: float = DEFAULT_SPECIFICITY  # 0-1: how few places have it; names 1.0
    text: str = ""  # the name as the model wrote it (name features only)
    tokens: list[str] = field(default_factory=list)  # landmark names: stems that must all occur in some name tag
    clues: list[int] = field(default_factory=list)  # 1-based indexes of the clues this feature came from


@dataclass
class CandidateCheck:
    found: dict[str, list[tuple[float, float, str]]] = field(default_factory=dict)  # key -> [(lat, lon, name)]
    radius_m: float = 0.0
    anchor: tuple[float, float] | None = None
    spread_m: float | None = None
    cached: bool = False
    error: str = ""


def features_for(clues) -> list[Feature]:
    data = refdata.load("osm_features.toml")
    table, spec = data["features"], data.get("specificity", {})
    out: dict[str, Feature] = {}
    for n, c in enumerate(clues, start=1):
        for k in c.osm:
            if k in table and k not in out:
                out[k] = Feature(k, k.replace("_", " "), list(table[k]), float(spec.get(k, DEFAULT_SPECIFICITY)))
            if k in out and n not in out[k].clues:
                out[k].clues.append(n)
    names = 0
    for n, c in enumerate(clues, start=1):
        for attr in ("brand", "name"):
            text = textnorm.spaced(str((c.attrs or {}).get(attr) or ""))
            if len(text) < 4 or names >= MAX_NAMES or not _proper_name(text, c.label):
                continue
            key = f"name:{textnorm.fold(text)}"
            if key in out:
                if n not in out[key].clues:
                    out[key].clues.append(n)
                continue
            if not name_stems(text):
                continue  # only generic words ("<beach word> BEACH", "Hotel"): not a name
            stems = name_stems(text) if attr == "name" and c.kind != "text" else []
            if stems:
                # landmark names: any language tag, word order and inflection free (an English name finds the
                # local name with an inflected surname, and name:en); the longest stem drives the query
                rx = textnorm.name_regex(max(stems, key=len))
                sel = [f'nwr[~"{NAME_TAGS}"~"{rx}",i]']
            else:
                rx = textnorm.name_regex(text)
                sel = [f'nwr["name"~"{rx}",i]', f'nwr["brand"~"{rx}",i]', f'nwr["operator"~"{rx}",i]']
            out[key] = Feature(key, f'"{text}"', specificity=1.0, selectors=sel, text=text, tokens=stems, clues=[n])
            names += 1
    return list(out.values())


NAME_TAGS = "^(name|name:[a-z]{2,3}|alt_name|old_name|official_name|short_name|int_name)$"
_NAME_TAG = re.compile(NAME_TAGS)
# words that describe a landmark rather than name it, in the languages models answer in
STOP = set(["the", "of", "and", "at", "in", "on", "de", "del", "della", "di", "da", "do", "dos", "das", "du", "des", "la", "le", "les", "el", "los", "las", "lo", "il", "der", "die", "das", "den", "dem", "van", "von", "het", "een", "st", "saint", "sankt", "san", "santa", "santo", "sv", "sveti", "svetega", "statue", "memorial", "monument", "church", "cathedral", "basilica", "chapel", "abbey", "temple", "mosque", "synagogue", "shrine", "square", "plaza", "piazza", "platz", "place", "street", "road", "avenue", "boulevard", "lane", "bridge", "tower", "gate", "hall", "house", "palace", "castle", "fort", "museum", "gallery", "theatre", "theater", "station", "market", "park", "garden", "fountain", "building", "old", "new", "upper", "lower", "north", "south", "east", "west"])

# generic place nouns: a sign that reads "<beach word> BEACH" or "Hotel" names nothing
STOP |= set(["beach", "spiaggia", "playa", "plage", "strand", "praia", "plaža", "plaja", "lido", "coast", "port", "porto", "puerto", "harbour", "harbor", "marina", "pier", "lake", "lago", "lac", "see", "river", "fiume", "rio", "island", "isola", "isla", "hill", "mountain", "monte", "berg", "valley", "bay", "baia", "bahia", "hotel", "hostel", "restaurant", "ristorante", "cafe", "caffe", "bar", "pub", "pizzeria", "bakery", "pharmacy", "apotheke", "farmacia", "lekarna", "bank", "supermarket", "shop", "store", "mall", "center", "centre", "centro", "centrum", "zentrum", "city", "town", "village", "downtown", "via", "rue", "calle", "strasse", "straße", "ulica", "utca", "carrer", "rua", "kirche", "chiesa", "iglesia", "igreja", "dom", "duomo", "kostel", "welcome", "entrance", "exit", "parking", "open", "closed", "sale"])


def name_stems(name: str) -> list[str]:
    """Distinctive words of a landmark name, cut to tolerate inflection: 'Statue of <First> <Last>' -> ['<first>', '<last>']."""
    out = []
    for w in textnorm.words(name):
        w = w.casefold()
        if len(w) < 3 or w in STOP:
            continue
        out.append(w[: max(3, len(w) - 2)] if len(w) > 5 else w)
    return out


def name_match(stems: list[str], tags: dict[str, str]) -> bool:
    blob = " ".join(v for k, v in tags.items() if _NAME_TAG.match(k)).casefold()
    return bool(blob) and all(s in blob for s in stems)


GENERIC = re.compile(r"\b(sign|signs|inscription|text|statue|building|church|street|shop|store|banner|logo|poster|plaque)\b", re.I)


def _proper_name(name: str, label: str) -> bool:
    """A name worth a map search: written with a capital or a non-Latin letter, not the clue's own description."""
    if textnorm.fold(name) == textnorm.fold(label):
        return False
    if not any(ch.isupper() or (ch.isalpha() and ord(ch) > 0x24F) for ch in name):
        return False
    return not (GENERIC.search(name) and name[:1].islower())


def build_query(feats: list[Feature], lat: float, lon: float, radius: float) -> str:
    around = f"(around:{int(radius)},{lat:.6f},{lon:.6f})"
    lines = [sel + around + ";" for f in feats for sel in f.selectors]
    return "[out:json][timeout:25];\n(\n" + "\n".join(lines) + "\n);\nout center tags 2000;"


def _valid(entry: dict) -> bool:
    d = entry.get("json")
    if not isinstance(d, dict) or "elements" not in d:
        return False
    remark = str(d.get("remark") or "")
    return "error" not in remark.lower() and "timed out" not in remark.lower()


def _matches(sel: str, tags: dict[str, str], etype: str) -> bool:
    m = SEL.match(sel)
    if not m:
        return False
    kind = m.group(1)
    if kind != "nwr" and kind != etype:
        return False
    for key, op, val, icase in COND.findall(m.group(2)):
        have = tags.get(key)
        if not op:
            if have is None:
                return False
            continue
        val = val.replace('\\"', '"')
        if op == "=" and have != val:
            return False
        if op == "!=" and have == val:
            return False
        if op == "~":
            if have is None:
                return False
            pat = val.replace("\\\\", "\\")
            if not re.search(pat, have, re.I if icase else 0):
                return False
    return True


def check(net: Net, feats: list[Feature], lat: float, lon: float, radius: float) -> CandidateCheck:
    res = CandidateCheck(radius_m=radius)
    if not feats:
        return res
    q = build_query(feats, lat, lon, radius)
    entry: dict = {}
    for url, wait in schedule(getattr(net, "overpass", None)):
        if wait and entry:
            time.sleep(wait)
        try:
            entry = net.request("POST", url, data={"data": q}, engine="overpass", key_url=URL, valid=_valid, timeout=30, retries=0)
        except OfflineMiss as exc:
            res.error = f"offline, not cached: {exc}"[:200]
            return res
        except Exception as exc:  # noqa: BLE001
            entry = {"status": None, "error": str(exc)[:200], "cached": False}
        if entry.get("status") not in RETRY and entry.get("status") is not None:
            break
    if entry.get("status") is None:
        res.error = entry.get("error", "no response")
        return res
    res.cached = entry["cached"]
    if entry.get("status") != 200:
        res.error = f"HTTP {entry.get('status')}"
        return res
    elements = (entry.get("json") or {}).get("elements", [])
    for el in elements:
        tags = el.get("tags") or {}
        if "lat" in el:
            pt = (el["lat"], el["lon"])
        elif "center" in el:
            pt = (el["center"]["lat"], el["center"]["lon"])
        else:
            continue
        for f in feats:
            if name_match(f.tokens, tags) if f.tokens else any(_matches(s, tags, el.get("type", "")) for s in f.selectors):
                res.found.setdefault(f.key, []).append((pt[0], pt[1], tags.get("name", "")))
    res.anchor, res.spread_m = best_fit(res.found)
    return res


def best_fit(found: dict[str, list[tuple[float, float, str]]]) -> tuple[tuple[float, float] | None, float | None]:
    """Point among matched elements minimising the max distance to the nearest instance of every feature."""
    keys = [k for k, v in found.items() if v]
    if not keys:
        return None, None
    if len(keys) == 1:
        lat, lon, _ = found[keys[0]][0]
        return (lat, lon), None
    rarest = min(keys, key=lambda k: len(found[k]))
    best: tuple[float, tuple[float, float]] | None = None
    for lat, lon, _ in found[rarest][:200]:
        worst = 0.0
        for k in keys:
            if k == rarest:
                continue
            d = min(haversine(lat, lon, a, b) for a, b, _ in found[k][:500])
            worst = max(worst, d)
        if best is None or worst < best[0]:
            best = (worst, (lat, lon))
    assert best is not None
    return best[1], best[0]


def nearest(net: Net, selectors: list[str], lat: float, lon: float, radius: float) -> tuple[dict | None, bool]:
    """Closest mapped object matching any selector within radius: {lat, lon, name, distance_m} or None."""
    from geosint.geo import haversine

    res = check(net, [Feature(key="nearest", label="nearest", selectors=list(selectors))], lat, lon, radius)
    if res.error:
        raise RuntimeError(res.error)
    hits = res.found.get("nearest") or []
    if not hits:
        return None, res.cached
    la, lo, name = min(hits, key=lambda h: haversine(lat, lon, h[0], h[1]))
    return {"lat": la, "lon": lo, "name": name, "distance_m": haversine(lat, lon, la, lo)}, res.cached


COVERAGE_M = 500  # radius of the coverage count: what is mapped right around the place
SPARSE_PER_KM2 = 250  # mapped objects (nodes, ways, relations) per km² below which the map cannot show absence


def coverage(net: Net, lat: float, lon: float, radius: float) -> tuple[int, float] | None:
    """(objects mapped, radius in m) around a point, or None when Overpass does not answer."""
    r = min(radius, COVERAGE_M)
    q = f"[out:json][timeout:25];nwr(around:{int(r)},{lat:.6f},{lon:.6f});out count;"
    for url, wait in schedule(getattr(net, "overpass", None)):
        if wait:
            time.sleep(wait)
        try:
            entry = net.request("POST", url, data={"data": q}, engine="overpass", key_url=URL, valid=_valid, timeout=30, retries=0)
        except OfflineMiss:
            return None
        except Exception:  # noqa: BLE001 - next endpoint
            continue
        if entry.get("status") == 200:
            els = (entry.get("json") or {}).get("elements") or []
            tags = (els[0].get("tags") or {}) if els else {}
            try:
                return int(tags.get("total", 0)), r
            except (TypeError, ValueError):
                return None
        if entry.get("status") not in RETRY:
            return None
    return None


def sparse(count: int, radius: float) -> bool:
    return count / (3.141592653589793 * (radius / 1000) ** 2) < SPARSE_PER_KM2
