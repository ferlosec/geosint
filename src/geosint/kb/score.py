"""Country scores from clues and the knowledge base, before any model guess.

Each clue that maps to the knowledge base gives a likelihood per country L(c). With strength
s = weight x clue confidence, the factor is a mixture: m(c) = s * L(c) / sum(L) + (1 - s) / N,
the clue being right with probability s and uninformative otherwise. Scores are the normalised
product over factors with a uniform prior over the N ISO 3166-1 countries.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from geosint import refdata
from geosint.models import Clue

W_LANGUAGE = 0.8
W_SCRIPT = 0.5
W_PHONE = 0.9
W_POSTCODE = 0.25
W_DRIVING = 0.7
W_BAND = 0.95

# classical and liturgical languages: inscriptions in them say nothing about the country
NON_LOCAL = {"la", "grc", "cu", "sa", "pi", "syc", "cop"}


@dataclass
class Factor:
    name: str  # e.g. "language sl"
    kind: str  # language, script, phone, postcode, driving, plates, road_lines, bollards, poles
    strength: float
    likelihood: dict[str, float] = field(default_factory=dict)
    clue: str = ""


def _norm(d: dict[str, float]) -> dict[str, float]:
    m = max(d.values(), default=0)
    return {k: v / m for k, v in d.items()} if m else {}


def countries() -> dict[str, dict]:
    return refdata.load("countries.json")["countries"]


def _curated(name: str) -> dict[str, dict]:
    return {c["id"]: c for c in refdata.load(name).get("cue", [])}


CURATED = {"plates": "plates.toml", "road_lines": "road_lines.toml", "bollards": "bollards.toml", "poles": "poles.toml"}


def phone_countries(text: str) -> list[str]:
    import phonenumbers

    digits = re.sub(r"[^\d+]", "", text)
    if len(digits.lstrip("+")) < 6:
        return []
    found: set[str] = set()
    if digits.startswith(("+", "00")):
        try:
            n = phonenumbers.parse(digits.replace("00", "+", 1) if digits.startswith("00") else digits, None)
            if phonenumbers.is_valid_number(n):
                found.add(phonenumbers.region_code_for_number(n))
        except phonenumbers.NumberParseException:
            pass
        return sorted(found)
    for region in phonenumbers.SUPPORTED_REGIONS:
        try:
            n = phonenumbers.parse(digits, region)
        except phonenumbers.NumberParseException:
            continue
        if phonenumbers.is_valid_number_for_region(n, region):
            found.add(region)
    return sorted(found)


def postcode_countries(text: str) -> list[str]:
    pcs = refdata.load("postcodes.json")["postcodes"]
    t = text.strip().upper()
    return sorted(cc for cc, d in pcs.items() if re.fullmatch(d["regex"], t, re.IGNORECASE))


def factors(clues: list[Clue]) -> list[Factor]:
    langs = refdata.load("languages.json")
    out: list[Factor] = []
    seen: set[tuple[str, str]] = set()

    def add(f: Factor) -> None:
        key = (f.kind, f.name)
        if key in seen or not f.likelihood:
            return
        seen.add(key)
        out.append(f)

    cc_all = countries()
    for c in clues:
        conf = max(0.0, min(1.0, c.confidence or 0.5))
        written = c.kind == "text"  # other kinds are descriptions, which models tag with their own language
        lang = (c.language or "").split("-")[0].lower() if written else ""
        if lang and lang in langs["languages"] and lang not in NON_LOCAL:
            add(Factor(f"language {lang}", "language", W_LANGUAGE * conf, _norm(langs["languages"][lang]), c.label))
        script = (c.script or "").title() if written else ""
        if script and script in langs["scripts"]:
            add(Factor(f"script {script}", "script", W_SCRIPT * conf, _norm(langs["scripts"][script]), c.label))
        a = c.attrs or {}
        if a.get("phone"):
            regions = phone_countries(str(a["phone"]))
            if regions and len(regions) < 40:
                add(Factor(f"phone {a['phone']}", "phone", W_PHONE * conf, dict.fromkeys(regions, 1.0), c.label))
        if a.get("postcode"):
            regions = postcode_countries(str(a["postcode"]))
            if regions:
                add(Factor(f"postcode {a['postcode']}", "postcode", W_POSTCODE * conf, dict.fromkeys(regions, 1.0), c.label))
        side = str(a.get("driving_side", "")).lower()
        if side in ("left", "right"):
            add(Factor(f"driving {side}", "driving", W_DRIVING * conf, {k: 1.0 for k, v in cc_all.items() if v.get("driving") == side}, c.label))
        band = str(a.get("plate_band_code", "")).upper().strip()
        codes = refdata.load("plates.toml")["band_codes"]["codes"]
        if band and band in codes:
            add(Factor(f"plate band {band}", "plates", W_BAND * conf, {codes[band]: 1.0}, c.label))
        for cue_id in a.get("cues", []) or []:
            for kind, fname in CURATED.items():
                cue = _curated(fname).get(cue_id)
                if cue:
                    add(Factor(cue["label"], kind, float(cue["weight"]) * conf, dict.fromkeys(cue["countries"], 1.0), c.label))
    return out


def score(clues: list[Clue]) -> tuple[dict[str, float], list[Factor]]:
    fs = factors(clues)
    if not fs:
        return {}, fs
    scores = dict.fromkeys(countries(), 1.0)
    for f in fs:
        n = len(scores)
        mass = sum(f.likelihood.values())
        for cc in scores:
            scores[cc] *= f.strength * f.likelihood.get(cc, 0.0) / mass + (1 - f.strength) / n
    total = sum(scores.values())
    ranked = sorted(((k, v / total) for k, v in scores.items() if total), key=lambda x: -x[1])
    return {k: round(v, 4) for k, v in ranked[:10] if v >= 0.005}, fs


def supporting(fs: list[Factor], cc: str) -> list[str]:
    return [f.kind for f in fs if f.likelihood.get(cc, 0) >= 0.5]
