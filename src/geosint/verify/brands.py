"""Brand and operator names read in the photo, looked up in the Name Suggestion Index (NSI).

NSI lists where each brand operates (locationSet). A brand seen in the photo that operates only in
some countries places the photo in one of them. Data: https://nsi.guide, BSD-3-Clause; region codes
resolved with Unicode CLDR territory containment (UN M49). Both are downloaded once and cached.
"""

from __future__ import annotations

import re
import threading

from geosint import refdata, text
from geosint.net import Net

NSI = "https://cdn.jsdelivr.net/npm/name-suggestion-index@latest/dist/json/nsi.min.json"
CLDR = refdata.load("continents.json")["meta"]["url"]
GROUPS = ("brands/", "operators/")  # not transit routes or flags
MIN_LEN = 3  # shorter names match too much by chance
WORLD = "001"

_LOCK = threading.Lock()
_INDEX: dict | None = None


def _norm(s: str) -> str:
    return re.sub(r"[^0-9a-z]+", "", text.fold(s).lower())


def _containment(net: Net) -> dict[str, list[str]]:
    res = net.request("GET", CLDR, engine="brands", timeout=60)
    data = ((res.get("json") or {}).get("supplemental") or {}).get("territoryContainment") or {}
    return {k: v.get("_contains", []) for k, v in data.items() if "-status" not in k and isinstance(v, dict)}


def _countries(code, tree: dict[str, list[str]], iso3: dict[str, str]) -> set[str] | None:
    """Country codes for one locationSet entry. None: the whole world, or a form that cannot be resolved."""
    if not isinstance(code, str):
        return None  # a point with a radius: no country
    c = code.lower().removesuffix(".geojson")
    if c == WORLD:
        return None
    if re.fullmatch(r"[a-z]{2}", c):
        return {c.upper()}
    if re.fullmatch(r"[a-z]{2}-[a-z0-9]+", c):  # ISO 3166-2 subdivision or an NSI area inside one country
        return {c[:2].upper()}
    if re.fullmatch(r"[0-9]{3}", c):
        out, todo = set(), [c]
        while todo:
            for x in tree.get(todo.pop(), []):
                (out.add(x) if re.fullmatch(r"[A-Z]{2}", x) else todo.append(x))
        return out or None
    if re.fullmatch(r"[a-z]{3}", c) and c.upper() in iso3:
        return {iso3[c.upper()]}
    return None


def index(net: Net) -> dict:
    """{normalised name: [{name, group, include, exclude}]}, built once per process."""
    global _INDEX
    with _LOCK:
        if _INDEX is not None:
            return _INDEX
        res = net.request("GET", NSI, engine="brands", timeout=120)
        nsi = (res.get("json") or {}).get("nsi") or {}
        tree = _containment(net)
        iso3 = {v.get("iso3", ""): k for k, v in refdata.load("countries.json")["countries"].items() if v.get("iso3")}
        out: dict[str, list[dict]] = {}
        for group, v in nsi.items():
            if not group.startswith(GROUPS):
                continue
            for it in v.get("items") or []:
                ls = it.get("locationSet") or {}
                inc: set[str] = set()
                world = False
                for x in ls.get("include") or []:
                    got = _countries(x, tree, iso3)
                    if got is None:
                        world = True
                    else:
                        inc |= got
                exc: set[str] = set()
                for x in ls.get("exclude") or []:
                    exc |= _countries(x, tree, iso3) or set()
                names = {it.get("displayName", "")} | {v for k, v in (it.get("tags") or {}).items() if k in ("brand", "name", "operator")}
                entry = {"name": it.get("displayName", ""), "group": group, "include": None if world else sorted(inc),
                         "exclude": sorted(exc), "wikidata": (it.get("tags") or {}).get("brand:wikidata", "")}
                for n in names:
                    k = _norm(n)
                    if len(k) >= MIN_LEN:
                        out.setdefault(k, []).append(entry)
        _INDEX = out
        return out


def lookup(net: Net, name: str) -> list[dict]:
    return index(net).get(_norm(name), [])


def where(entries: list[dict]) -> tuple[set[str], bool, set[str]]:
    """Countries named by the entries that list countries, whether every entry lists countries (no
    worldwide entry), and countries every entry excludes."""
    inc: set[str] = set()
    for e in entries:
        inc |= set(e["include"] or [])
    every = bool(entries) and all(e["include"] is not None for e in entries)
    exc = set.intersection(*(set(e["exclude"]) for e in entries)) if entries else set()
    return inc, every, exc


def check(entries: list[dict], country: str) -> str:
    """MATCH: the brand operates in the country. CONFLICT: NSI lists it only elsewhere, or excludes the
    country. NOT FOUND: NSI does not restrict it to countries."""
    from geosint.models import CONFLICT, MATCH, NOT_FOUND

    inc, every, exc = where(entries)
    if country in exc:
        return CONFLICT
    if country in inc:
        return MATCH
    return CONFLICT if every and inc else NOT_FOUND
