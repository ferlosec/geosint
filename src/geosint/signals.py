"""Signals: one row per clue or check, with one ID used everywhere.

The web console, the terminal, the reports and the AI summary all read these rows, so an ID such as C3 means
the same thing on the photo box, the map line, the evidence row and a summary citation.

IDs: C<n> for clue n (the photo box tag). Checks of a clue share its row. Signals that come from no clue
(EXIF GPS, a named place the scene resembles, GeoCLIP, the file time zone, ...) get the next free numbers.

Each row has one outcome per possible place:
  MATCH        evidence supports the place
  NOT FOUND    the source has no record; neutral
  CONFLICT     evidence contradicts the place
  CAN'T CHECK  no source covers the clue, or the source could not be read; neutral
Several checks of one clue merge into one outcome: a contradiction first, then a name match, a type match,
not found, can't check.
"""

from __future__ import annotations

import re

from geosint import strings as S
from geosint.geo import fmt_radius
from geosint.models import CANT_CHECK, CONFLICT, FIXED, INFO, MATCH, NARROWED, NOT_FOUND, Result

# engines whose rows are checks against a source
CHECK_ENGINES = ("overpass", "overture", "brand", "satellite", "skyline", "sun", "weather", "gps", "claim", "timezone", "landmark", "visual",
                 "landcover", "climate", "terrain", "water")
# engines whose rows are suggestions, not checks: listed, never counted
SUGGEST_ENGINES = ("geoclip", "reverse")
NAMES = {"sun": "sun position", "weather": "weather record", "gps": "EXIF GPS", "timezone": "file time zone",
         "landmark": "named place", "overture": "Overture Maps", "brand": "brand list", "satellite": "satellite", "skyline": "skyline", "reverse": "reverse image search", "visual": "photo match", "landcover": "land cover", "climate": "climate zone",
         "terrain": "terrain", "water": "water", "geoclip": "GeoCLIP"}
SOURCES = {"overpass": "OpenStreetMap", "solar": "NOAA sun position", "open-meteo": "Open-Meteo weather record",
           "exif": "EXIF", "knowledge base": "knowledge base"}
# strongest first: a matching photo, a named place, a named map feature, then the rest
RANK = {"visual": 0, "landmark": 1, "overpass": 2, "overture": 2, "brand": 3, "satellite": 5, "skyline": 3, "water": 3, "terrain": 4, "landcover": 5, "climate": 6,
        "sun": 7, "weather": 8, "gps": 9, "timezone": 10, "claim": 11}
ORDER = {MATCH: 0, CONFLICT: 1, NOT_FOUND: 2, CANT_CHECK: 3}
ALL = "*"  # key of a check that is not tied to one place (a name that no source knows)


def source_name(s: str) -> str:
    return SOURCES.get(s, s)


def _named(ck: dict) -> bool:
    return ck["engine"] in ("landmark", "visual") or (ck.get("detail") or {}).get("feature", "").startswith("name:")


def _best(ck: dict) -> tuple:
    d = ck.get("detail") or {}
    dist = d.get("distance_m")
    return (-float(d.get("specificity") or 0), dist if dist is not None else float("inf"))


def merge(checks: list[dict]) -> dict:
    """One outcome for the checks of one clue at one place: {"result", "text", "source", "check"}."""
    for result, key in ((CONFLICT, None), (MATCH, _named), (MATCH, None), (NOT_FOUND, _named), (NOT_FOUND, None), (CANT_CHECK, None)):
        pool = [c for c in checks if c["result"] == result and (key is None or key(c))]
        if pool:
            ck = min(pool, key=_best)  # the rarest feature, then the nearest: one check stands for the clue
            return {"result": result, "text": ck["check"], "source": ck["source"], "check": ck}
    return {"result": CANT_CHECK, "text": "no check gave a result", "source": "", "check": None}


def _points(chosen: dict) -> list[dict]:
    """Map points of one row: one per place, from the check that stands for the clue there.

    A clue can fit several mapped features of a place. One line is drawn, so one ID never labels two things.
    """
    out: list[dict] = []
    for k, o in chosen.items():
        ck = o.get("check") or {}
        d = ck.get("detail") or {}
        if o["result"] not in (MATCH, CONFLICT) or "lat" not in d or "lon" not in d:
            continue
        same = next((p for p in out if (p["lat"], p["lon"], p["result"]) == (d["lat"], d["lon"], o["result"])), None)
        if same:
            same["candidates"].append(k)
        else:
            out.append({"lat": d["lat"], "lon": d["lon"], "name": d.get("name") or ck.get("clue", ""),
                        "distance_m": d.get("distance_m"), "result": o["result"], "candidates": [k]})
    return out


def at(row: dict, rank: int | str) -> dict | None:
    """The row's outcome at a possible place, or None when no check of this clue ran there."""
    return row["at"].get(rank) or row["at"].get(ALL)


def outcome(row: dict, rank: int | str = 1) -> str:
    o = at(row, rank)
    return o["result"] if o else CANT_CHECK


def strength(row: dict, rank: int | str = 1) -> tuple:
    """Sort key: matches first, then conflicts, not found, can't check; inside each the strongest engine."""
    engines = [c["engine"] for c in row["checks"]] or ["~"]
    best = min(RANK.get(e, 20) for e in engines) - (0.5 if any(_named(c) for c in row["checks"]) else 0)
    return (ORDER[outcome(row, rank)], best, _num(row["id"]))


def _clue_of(r: Result, e) -> int:
    ids = (e.detail or {}).get("clues") or []
    if ids:
        n = int(ids[0])
        return n if 1 <= n <= len(r.clues) else 0  # a partial result may not hold the clue yet
    kind = {"sun": "shadow", "weather": "weather"}.get(e.engine)
    if kind:
        return next((i for i, c in enumerate(r.clues, start=1) if c.kind == kind), 0)
    return 0


def _key(e) -> str:
    """Rows without a clue: one per engine and subject (each named place, each GeoCLIP area is its own signal)."""
    subject = e.clue if e.engine in ("landmark", "visual", "geoclip") else ""
    if e.engine == "visual":
        subject = e.clue.replace("looks like a photo of ", "resembles ")
    return f"{e.engine}:{subject}"


def what(c) -> str:
    return f'"{c.value}"' if c.kind == "text" and c.value else c.label


def rows(r: Result) -> list[dict]:
    """Every signal once. Keys: id, what, kind, clue, source, checks (all, for expand), at (outcome per place),
    points (map lines: matches and conflicts with coordinates)."""
    n_clues = len(r.clues)
    groups: dict[str, dict] = {}
    order: list[str] = []
    extra: dict[str, str] = {}  # subject key -> id
    for e in r.evidence:
        if e.engine not in CHECK_ENGINES + SUGGEST_ENGINES:
            continue
        n = _clue_of(r, e)
        if n:
            rid = f"C{n}"
        else:
            k = _key(e)
            if e.engine == "visual":  # a photo of a named place belongs to that place's row
                k = next((x for x in extra if x.startswith("landmark:") and x.split(":", 1)[1] == k.split(":", 1)[1]), k)
            if k not in extra:
                extra[k] = f"C{n_clues + len(extra) + 1}"
            rid = extra[k]
        if rid not in groups:
            order.append(rid)
            c = r.clues[n - 1] if n else None
            groups[rid] = {"id": rid, "what": what(c) if c else e.clue, "sources": [], "checks": [], "per": {}, "points": [],
                           "kind": c.kind if c else e.engine, "clue": n}
        g = groups[rid]
        if e.source and source_name(e.source) not in g["sources"]:
            g["sources"].append(source_name(e.source))
        keys = ["claim"] if e.engine == "claim" else list(e.candidates) or [ALL]
        result = e.result
        text = e.check
        if e.engine in SUGGEST_ENGINES:
            result, text = CANT_CHECK, "a suggestion, not a check"
        elif result == INFO:  # a check that ran and decided nothing
            result = CANT_CHECK
        ck = {"clue": e.clue, "check": text, "source": source_name(e.source), "result": result, "candidates": keys,
              "engine": e.engine, "name": NAMES.get(e.engine, ""), "detail": e.detail or {}}
        g["checks"].append(ck)
        if result in ORDER:
            for k in keys:
                g["per"].setdefault(k, []).append(ck)
    out = []
    for rid in order:
        g = groups[rid]
        chosen = {k: merge(v) for k, v in g["per"].items()}
        out.append({"id": rid, "what": g["what"], "source": ", ".join(g["sources"]), "checks": g["checks"],
                    "at": chosen, "points": _points(chosen), "kind": g["kind"], "clue": g["clue"]})
    seen = {o["clue"] for o in out if o["clue"]}
    for n, c in enumerate(r.clues, start=1):
        if n not in seen:
            out.append({"id": f"C{n}", "what": what(c), "source": ", ".join(c.providers), "checks": [], "points": [], "kind": c.kind,
                        "clue": n, "at": {ALL: {"result": CANT_CHECK, "text": why_unchecked(c), "source": "", "check": None}}})
    return sorted(out, key=lambda o: _num(o["id"]))


def _num(rid: str) -> int:
    m = re.fullmatch(r"C(\d+)", rid)
    return int(m.group(1)) if m else 10**6


def why_unchecked(c) -> str:
    """Plain reason a clue had no data check."""
    if c.kind == "text":
        return "no place with this text was searched" if not c.value else "text not searched as a name on the map"
    if c.kind in ("sky", "weather", "shadow"):
        return "needs a capture date"
    return "no map data for this kind of clue"


def checked(rows_: list[dict], rank: int | str = 1) -> list[dict]:
    """Rows with a real outcome at the place: match, not found or conflict."""
    return [r for r in rows_ if outcome(r, rank) != CANT_CHECK]


def cant_check(rows_: list[dict], rank: int | str = 1) -> tuple[int, str, list[dict]]:
    """(count, short reasons, rows) for the "Can't check: <n>" row."""
    un = [r for r in rows_ if outcome(r, rank) == CANT_CHECK]
    reasons: dict[str, int] = {}
    for r in un:
        why = (at(r, rank) or {}).get("text") or "no check gave a result"
        reasons[why] = reasons.get(why, 0) + 1
    return len(un), "; ".join(f"{k} ({v})" if v > 1 else k for k, v in sorted(reasons.items(), key=lambda x: -x[1])), un


def tally(rows_: list[dict], rank: int | str = 1) -> dict[str, int]:
    """Outcomes at a place: matched, not_found, conflicts, cant."""
    res = [outcome(r, rank) for r in rows_]
    return {"matched": res.count(MATCH), "not_found": res.count(NOT_FOUND), "conflicts": res.count(CONFLICT), "cant": res.count(CANT_CHECK)}


def ids(rows_: list[dict]) -> set[str]:
    return {r["id"] for r in rows_}


def where(r: Result) -> list[tuple[str, str]]:
    """Where the photo is, for the top of the result: place, city, country, coordinates.

    With no match, the closest candidate is named and marked as below every level.
    """
    out: list[tuple[str, str]] = []
    if r.verdict in (FIXED, NARROWED):
        if r.level != "country":
            head = r.place.split(",")[0].strip() if r.place else ""
            if head and head != r.city:
                out.append((S.F_PLACE, head))
            if r.city:
                out.append((S.F_CITY, r.city))
        cname, cc = r.country_name, r.country
        if cname or cc:
            out.append((S.F_COUNTRY, f"{cname} ({cc})" if cname and cc else cname or cc))
        if r.lat is not None and r.lon is not None:
            out.append((S.F_COORDS, f"{r.lat:.6f}, {r.lon:.6f}" + (f"  {fmt_radius(r.radius_m)}" if r.radius_m else "")))
        else:
            out.append((S.F_COORDS, S.COUNTRY_ONLY))
    elif r.verdict and r.candidates:
        c = r.candidates[0]
        out.append((S.F_CLOSEST, f"{c.name} ({S.NOT_CONFIRMED})"))
        out.append((S.F_COORDS, f"{c.lat:.6f}, {c.lon:.6f} ({S.NOT_CONFIRMED})"))
    if out and r.candidates and r.candidates[0].agree:
        from geosint.clues import ensemble

        out.append((S.F_MODELS, ensemble.backed_by(r.candidates[0])))
    return out
