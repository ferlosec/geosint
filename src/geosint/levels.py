"""Where the result stands at three levels: country, city, street.

Each level collects the signals that point at the agreed area at that level and turns them into a percentage
with a noisy-OR: p = 1 - product(1 - w) over the signal weights. The first read of each AI model counts with
its stated confidence, so models that agree raise a level. Checks raise it further, a check that contradicts
the place lowers it. A source with no record (not found) changes nothing. A level passes at its threshold.
The verdict comes from the deepest level that passes. The street level only counts data checks.

The weights and thresholds are set by hand and are NOT calibrated. `calibrated` stays False until the
benchmark fits them (`geosint bench --train`); every view then drops the "(not yet calibrated)" mark.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

from geosint.geo import haversine
from geosint.models import CONFLICT, MATCH, Candidate

CALIBRATED = False
THRESHOLD = {"country": 0.5, "city": 0.6, "street": 0.7}

# signal weights (noisy-OR), not calibrated
W_KB = 0.8  # times the top country's share of the knowledge-base score (text language, plates, driving side ...)
W_MODEL_COUNTRY = 0.7  # times the confidence an AI model states for a place in this country
W_MODEL_CITY = 0.5  # times the confidence an AI model states for a place in this city
W_LANDMARK = 0.4  # a named place of the right type, found in Wikidata
W_LANDMARK_UNSEEN = 0.15  # the same, when photos of the place were compared and none looks like the input
W_PHOTO = 0.6  # a Commons photo of the place matches the input
W_MAP = 0.5  # rare map features found together (map strength at or above STRONG)
W_MAP_STREET = 0.6  # three or more map features in a tight cluster
W_NAMED = 0.35  # a named map feature found near the point
W_CONFIRMED = 0.75  # a confirmed named place: the camera stands within sight of it
W_GPS = 0.45  # EXIF GPS: a claim, never enough alone
W_SKYLINE = 0.5  # the ridge line in the photo fits the terrain horizon at the place, at one heading only
W_BRAND = 0.5  # a brand read in the photo operates in this country and in few others (Name Suggestion Index)
W_SUN = W_WEATHER = 0.1
W_NATURE = 0.08  # per matching land cover, climate, terrain or water check, at most NATURE_MAX:
NATURE_MAX = 0.25  # these match in many places, so they support a place but cannot carry it
W_CONFLICT = 0.5  # each check that contradicts the place halves the city and street levels
DISAGREE = 0.5  # a rival area that fits as well halves the level
UNKNOWN_CONFIDENCE = 0.5  # a model that states no confidence


@dataclass
class Level:
    name: str  # country, city, street
    value: str = ""  # "<country> (<CC>)", the city, "within <r> m"
    pct: int = 0
    passed: bool = False
    signals: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)  # independent sources that agree on this level


def noisy_or(ws: list[float]) -> float:
    p = 1.0
    for w in ws:
        p *= 1.0 - max(0.0, min(0.99, w))
    return 1.0 - p


def _nature(c: Candidate) -> tuple[int, int]:
    v = c.checks.get("nature", "")
    if "/" not in v:
        return 0, 0
    a, b = v.split("/")
    return int(a), int(b)


def _source(c: Candidate) -> set[str]:
    out = set(c.providers)
    if c.from_gps:
        out.add("EXIF GPS")
    if c.checks.get("landmark") == MATCH:
        out.add("Wikidata")
    if c.checks.get("visual") == MATCH:
        out.add("Commons photo")
    if _map(c) > 0:
        out.add("OpenStreetMap")
    n_pass, n_all = _nature(c)
    if n_pass >= 2 and n_pass == n_all:
        out.add("land and climate data")
    return out


def same_city(a: Candidate, b: Candidate, near_m: float) -> bool:
    if a.city and b.city and a.country == b.country:
        return a.city == b.city
    return haversine(a.lat, a.lon, b.lat, b.lon) <= near_m


def conflicts(c: Candidate) -> list[str]:
    """Plain names of the checks that contradict a possible place."""
    out = [name for key, name in (("sun", "sun position"), ("sun_azimuth", "shadow direction"), ("weather", "recorded weather"),
                                  ("timezone", "file time zone"), ("landmark_conflict", "a confirmed named place is elsewhere"),
                                  ("brand", "a brand in the photo does not operate in this country"))
           if c.checks.get(key) == CONFLICT]
    n_pass, n_all = _nature(c)
    if n_all - n_pass:
        out.append(f"{n_all - n_pass} land, climate or terrain check{'s' if n_all - n_pass > 1 else ''}")
    return out


def _map(c: Candidate) -> float:
    """Strength of the map features found, without the bonus a named place adds to the ranking."""
    v = c.checks.get("map_strength")
    return float(v) if v else c.strength


def _landmark_weight(cands: list[Candidate]) -> float:
    seen = [c for c in cands if c.checks.get("landmark") == MATCH]
    return W_LANDMARK if any(c.checks.get("visual") != "NOT FOUND" for c in seen) else W_LANDMARK_UNSEEN


def _models(cands: list[Candidate]) -> dict[str, float]:
    """AI model -> the highest confidence it stated for one of these places.

    A place only one model backs counts at most LONE_MAX: a lone answer is never certain.
    """
    from geosint.clues import catalog, ensemble

    known = set(catalog.ids())
    out: dict[str, float] = {}
    for c in cands:
        alone = len(c.votes) == 1
        for p in c.providers:
            if p == "exif" or (known and c.votes and p in known and p not in c.votes):
                continue
            conf = c.votes[p][0] if p in c.votes else (c.model_confidence or UNKNOWN_CONFIDENCE)
            if alone and p in c.votes:
                conf = min(conf, ensemble.LONE_MAX)
            out[p] = max(out.get(p, 0.0), conf)
    return out


def assess(cands: list[Candidate], country_scores: dict[str, float], strong: float, fixed: dict, near_m: float,
           rival: int | None, country_name: str = "") -> dict[str, Level]:
    """Levels for the best candidate (cands[0]) and the candidates that agree with it.

    fixed: {"passed": int, "spread_m": float | None, "max_spread_m": float, "strength": float, "min_strength": float}
    """
    best = cands[0]
    cc = best.country
    lv = {k: Level(k) for k in ("country", "city", "street")}

    # country
    ws, sig, src = [], [], set()
    total = sum(country_scores.values())
    if cc and total and country_scores.get(cc):
        share = country_scores[cc] / total
        ws.append(W_KB * share)
        sig.append(f"clues fit {cc} ({share:.0%} of the clue score)")
        src.add("clues")
    in_cc = [c for c in cands if cc and c.country == cc]
    for prov, conf in sorted(_models(in_cc).items()):
        ws.append(W_MODEL_COUNTRY * conf)
        sig.append(f"{prov} suggests a place in {cc} ({conf:.0%})")
        src.add(prov)
    if any(c.from_gps for c in in_cc):
        ws.append(W_GPS)
        sig.append("EXIF GPS is in this country")
        src.add("EXIF GPS")
    if any(c.checks.get("landmark") == MATCH for c in in_cc):
        ws.append(_landmark_weight(in_cc))
        sig.append("a named place of the right type is in this country")
        src.add("Wikidata")
    if any(c.checks.get("brand") == MATCH for c in in_cc):
        ws.append(W_BRAND)
        sig.append("a brand in the photo operates in this country")
        src.add("Name Suggestion Index")
    lv["country"].value = f"{country_name} ({cc})" if country_name and cc else cc
    p_country, lv["country"].signals, lv["country"].sources = noisy_or(ws), sig, sorted(src)
    if best.checks.get("brand") == CONFLICT:
        p_country *= 1.0 - W_CONFLICT
        sig.append("against: a brand in the photo does not operate in this country")

    # city: the best candidate and those in the same city
    group = [c for c in cands if same_city(best, c, near_m)]
    ws, sig, src = [], [], set()
    for prov, conf in sorted(_models(group).items()):
        ws.append(W_MODEL_CITY * conf)
        sig.append(f"{prov} suggests a place here ({conf:.0%})")
    if best.from_gps:
        ws.append(W_GPS)
        sig.append("EXIF GPS is here")
    if any(c.checks.get("landmark") == MATCH for c in group):
        ws.append(_landmark_weight(group))
        sig.append("a named place of the right type is here")
    if any(c.checks.get("visual") == MATCH for c in group):
        ws.append(W_PHOTO)
        sig.append("a photo of a place here matches")
    if best.checks.get("skyline") == MATCH:
        ws.append(W_SKYLINE)
        sig.append("the ridge line fits the terrain here")
    if _map(best) >= strong:
        ws.append(W_MAP)
        sig.append("map features seen in the photo are here")
    if best.checks.get("sun") == MATCH:
        ws.append(W_SUN)
        sig.append("sun position agrees")
    if best.checks.get("weather") == MATCH:
        ws.append(W_WEATHER)
        sig.append("recorded weather agrees")
    n_pass, n_all = _nature(best)
    if n_pass:
        ws.append(min(NATURE_MAX, W_NATURE * n_pass))
        sig.append(f"{n_pass} of {n_all} land, climate and water checks agree")
    for c in group:
        src |= _source(c)
    p_city = 0.0 if best.checks.get("broad") else noisy_or(ws)  # a whole region names no city
    lv["city"].value = best.city
    lv["city"].sources = sorted(src)

    # street: data checks only
    ws, street_sig = [], []
    if best.checks.get("landmark_confirmed") == MATCH:
        ws.append(W_CONFIRMED)
        street_sig.append("a confirmed named place is here")
    if best.checks.get("visual") == MATCH:
        ws.append(W_PHOTO)
        street_sig.append("a photo taken here matches")
    sp = fixed.get("spread_m")
    if fixed.get("passed", 0) >= 3 and sp is not None and sp <= fixed["max_spread_m"] and best.strength >= fixed["min_strength"]:
        ws.append(W_MAP_STREET)
        street_sig.append(f"{fixed['passed']} map features found within {sp:.0f} m of each other")
    if best.checks.get("named_feature") == MATCH:
        ws.append(W_NAMED)
        street_sig.append("a name seen in the photo is mapped here")
    if best.from_gps and best.strength >= strong:
        ws.append(W_GPS + W_SUN)
        street_sig.append("EXIF GPS and the map checks agree")
    p_street = noisy_or(ws)

    # a check that contradicts the place lowers the city and street levels; a rival that fits as well halves them
    against = conflicts(best)
    for name in against:
        p_city *= 1.0 - W_CONFLICT
        p_street *= 1.0 - W_CONFLICT
        sig.append(f"against: {name}")
        street_sig.append(f"against: {name}")
    if rival:
        p_city *= DISAGREE
        p_street *= DISAGREE
        sig.append(f"location {rival} fits as well")
    lv["city"].signals, lv["street"].signals = sig, street_sig

    # a deeper level implies the ones above it
    p_city = max(p_city, p_street)
    p_country = max(p_country, p_city)
    for k, p in (("country", p_country), ("city", p_city), ("street", p_street)):
        lv[k].pct = round(100 * p)
        lv[k].passed = p >= THRESHOLD[k]
    if not lv["city"].passed:
        lv["street"].passed = False
    if not lv["country"].passed:
        lv["city"].passed = lv["street"].passed = False
    return lv


def as_dict(levels: dict[str, Level]) -> dict:
    return {k: asdict(v) for k, v in levels.items()}


def deepest(levels: dict[str, Level]) -> str:
    for k in ("street", "city", "country"):
        if levels.get(k) and levels[k].passed:
            return k
    return ""
