"""AI summary: 3-5 plain sentences on top of the result, every location claim citing a signal ID [C3].

Two inputs: the image (for describing the scene only) and the structured result (possible places with their
percentages, signals with outcomes). Location claims may only come from the result. A validator checks every
sentence; a failed answer is retried once, then replaced by a template written from the same data in the same
plain style. With no AI model, or offline, the template is used.
"""

from __future__ import annotations

import json
import re

from geosint import signals as sig
from geosint.clues.fuse import PEOPLE
from geosint.models import CONFLICT, FIXED, MATCH, NARROWED, NOT_FOUND, PLACE_NOT_FOUND, Result

CITE = re.compile(r"\[(C\d+)\]")
NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
TAG = re.compile(r"\b([a-z][a-z_:]*)=([a-z0-9_*]+)\b")  # a raw map tag: key=value
QID = re.compile(r"\s*\bQ\d{2,}\b")  # a Wikidata ID
NO_CLUES = re.compile(r"\bno (visible )?clues\b", re.I)
MIN_SENTENCES, MAX_SENTENCES = 3, 5
MAX_WORDS = 25  # per sentence
SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-ZÀ-Ý\[\"])")

PROMPT = """Write a short summary of a geolocation result for an analyst whose first language may not be English.

Facts (the only source for anything about the location):
{facts}

Rules:
- 3 to 5 short, plain sentences, each at most {max_words} words, one per list item. Common words. No marketing words.
- Sentence 1 says what the scene shows: landscape, buildings, weather. Never describe people: no
  appearance, gender, age, clothing, gestures, ethnicity.
- Then state where it was taken, as a fact, at the decided level: "Taken in <country>.", "Taken in <city>, <country>."
  or "Taken at <place>, within <n> m." Then how that was found. The level percentages carry the uncertainty:
  never add doubt words (likely, probably, may, might, could, appears, seems, suggests, possibly, perhaps,
  uncertain, not decided, not confirmed) and never take back what you stated.
- Every sentence about the location, a check or a number must cite the signal IDs it uses, like [C3] or [C1][C4].
  Use only IDs from the facts. Use only place names and numbers from the facts.
- Name a feature by its plain name and type, with its distance from the pin. Say each name once.
  No map tags (key=value), no database IDs.
- "not found" means the source has no record. It is not evidence against the place. Mention it only when it matters.
- If no level passed, say "No place reached a level." and name the closest candidate with its percentages.

Return JSON only: {{"sentences": ["...", "..."]}}"""


def plain(s: str) -> str:
    """Text without raw map tags and database IDs: "amenity=place_of_worship" becomes "place of worship"."""
    s = TAG.sub(lambda m: m.group(2).replace("_", " ") if m.group(2) not in ("yes", "*") else m.group(1).replace("_", " "), s or "")
    return re.sub(r"\s{2,}", " ", QID.sub("", s)).strip()


def matched_text(x: dict, rank: int = 1) -> str:
    """What a signal matched at a place, in plain words: "<name>, <d> m from the pin"."""
    o = sig.at(x, rank) or {}
    d = ((o.get("check") or {}).get("detail")) or {}
    if d.get("name") and d.get("distance_m") is not None:
        where = "at the pin" if not d["distance_m"] else f"{d['distance_m']} m from the pin"
        return f"{d['name']}, {where}"
    return plain(o.get("text", ""))


def facts(r: Result, rows: list[dict] | None = None) -> dict:
    rows = rows if rows is not None else sig.rows(r)
    checked = sig.checked(rows)
    n_un, why, _ = sig.cant_check(rows)
    return {
        "scene": getattr(r, "interpretation", ""),
        "verdict": r.verdict,
        "decided_level": r.level or "none",
        "place": r.place if r.verdict in (FIXED, NARROWED) else "",
        "radius_m": round(r.radius_m) if r.radius_m and r.verdict in (FIXED, NARROWED) else None,
        "levels": {k: {"value": v.get("value", ""), "percent": v.get("pct", 0), "passes": v.get("passed", False)}
                   for k, v in r.levels.items()},
        "percent_calibrated": r.calibrated,
        "possible_places": [{"place": c.name, "fit_percent": round(c.score * 100), "suggested_by": c.providers}
                            for c in r.candidates[:5]],
        "signals": [{"id": x["id"], "seen": plain(x["what"]), "outcome": sig.outcome(x).lower(), "found": matched_text(x),
                     "source": x["source"]} for x in sorted(checked, key=sig.strength)[:12]],
        "clues_seen": len(r.clues),
        "cannot_check": {"count": n_un, "why": why},
        "no_checks_reason": r.no_checks,
    }


def _places(f: dict) -> set[str]:
    names = {f["place"]} | {p["place"] for p in f["possible_places"]}
    names |= {v["value"] for v in f["levels"].values() if v.get("value")}
    out = set()
    for n in names:
        for part in re.split(r"[,()]", n or ""):
            part = part.strip()
            if len(part) >= 3:
                out.add(part.lower())
    return out


HEDGE = re.compile(r"\b(likely|probably|perhaps|possibly|may|might|could|appears?|seems?|suggest(s|ing)?|uncertain|"
                   r"not (decided|confirmed|certain|sure))\b", re.I)


def split(items: list[str]) -> list[str]:
    """One entry per real sentence: a model may put several sentences in one item."""
    out = []
    for item in items:
        out += [p.strip() for p in SENTENCE_END.split(item.strip()) if p.strip()]
    return out


def validate(sentences, f: dict) -> str:
    """Empty when the summary is grounded, else the first problem found."""
    if not isinstance(sentences, list) or not all(isinstance(s, str) for s in sentences):
        return "the answer is not a list of sentences"
    sentences = split(sentences)
    if not MIN_SENTENCES <= len(sentences) <= MAX_SENTENCES:
        return f"needs {MIN_SENTENCES} to {MAX_SENTENCES} sentences, got {len(sentences)}"
    long = next((i for i, s in enumerate(sentences) if len(s.split()) > MAX_WORDS), None)
    if long is not None:
        return f"sentence {long + 1} is longer than {MAX_WORDS} words"
    known = {s["id"] for s in f["signals"]}
    blob = json.dumps(f, ensure_ascii=False).lower()
    numbers = set(NUMBER.findall(blob))
    places = _places(f)
    for i, s in enumerate(sentences):
        if not isinstance(s, str) or not s.strip():
            return f"sentence {i + 1} is empty"
        if PEOPLE.search(s):
            return f"sentence {i + 1} describes people"
        if HEDGE.search(CITE.sub("", s)):
            return f"sentence {i + 1} hedges ({HEDGE.search(s).group(0)}): state the location as a fact"
        if TAG.search(s) or QID.search(s):
            return f"sentence {i + 1} has a raw map tag or database ID"
        if f.get("clues_seen") and NO_CLUES.search(s):
            return f"sentence {i + 1} says there are no clues, but there are"
        cites = CITE.findall(s)
        if any(c not in known for c in cites):
            return f"sentence {i + 1} cites an ID that is not a signal"
        text = CITE.sub("", s)
        for num in NUMBER.findall(text):
            if num not in numbers:
                return f"sentence {i + 1} has a number not in the result: {num}"
        low = text.lower()
        names_here = [p for p in places if p in low]
        if i > 0 and (names_here or NUMBER.search(text)) and not cites and known:
            return f"sentence {i + 1} makes a location claim without a citation"
        # after the scene sentence: capitalised words not in the result may be invented places
        for w in (re.findall(r"(?<=\s)([A-ZÀ-Ý][\w'-]{2,})", text) if i > 0 else []):
            if w.lower() not in blob:
                return f"sentence {i + 1} names something not in the result: {w}"
    return ""


def template(r: Result, rows: list[dict] | None = None) -> list[str]:
    """Summary sentences from the same data, no model."""
    rows = rows if rows is not None else sig.rows(r)
    ranked = sorted(rows, key=sig.strength)
    matched = [x for x in ranked if sig.outcome(x) == MATCH]
    against = [x for x in ranked if sig.outcome(x) == CONFLICT]
    missing = [x for x in ranked if sig.outcome(x) == NOT_FOUND]
    scene = [x for x in rows if x["clue"] and x["kind"] != "text"][:3]
    out = []
    said = getattr(r, "interpretation", "")
    if said and not PEOPLE.search(said) and not HEDGE.search(said):
        out.append(said.rstrip(".") + ".")
    elif scene:
        out.append("The photo shows " + _join([plain(x["what"]) for x in scene]) + ".")
    elif r.clues:
        out.append("The photo shows " + _join([plain(sig.what(c)) for c in r.clues[:3]]) + ".")
    else:
        out.append("The AI model described nothing in the photo that points to a place.")
    lv = r.levels or {}
    cites = "".join(f"[{x['id']}]" for x in matched[:3])
    tail = (f" {cites}" if cites else "") + "."  # the level percentages are on the answer card, not repeated here
    if r.verdict in (FIXED, NARROWED) and r.place:
        city = lv.get("city", {}).get("value") or r.place
        country = lv.get("country", {}).get("value") or r.place
        where = {"street": f"Taken at {r.place}, within {round(r.radius_m or 0)} m",
                 "city": f"Taken in {city}", "country": f"Taken in {country}"}.get(r.level, f"Taken in {r.place}")
        out.append(where + tail)
    elif r.verdict == PLACE_NOT_FOUND:
        out.append("No real place matches the image.")
    elif r.no_checks:
        out.append(f"No checks ran: {r.no_checks}.")
    elif r.candidates:
        out.append(f"No place reached a level. The closest candidate is {r.candidates[0].name}" + tail)
    else:
        out.append("No place reached a level.")
    for x in matched[:2]:
        if x["kind"] in ("landmark", "visual"):  # the row is the named place itself
            d = ((sig.at(x, 1) or {}).get("check") or {}).get("detail") or {}
            out.append(f"Matched to {d.get('name') or plain(x['what'])} [{x['id']}].")
        else:
            out.append(f"{_cap(plain(x['what']).strip(chr(34)))}: {matched_text(x)} [{x['id']}].")
    if against:
        x = against[0]
        out.append(f"Conflict: {plain(x['what'])}, {plain((sig.at(x, 1) or {}).get('text', ''))} [{x['id']}].")
    if missing and not matched and len(out) < MAX_SENTENCES:
        n = len(missing)
        out.append(f"{n} clue{'s have' if n != 1 else ' has'} no record in the map data. A missing record is not evidence against the place.")
    while len(out) < MIN_SENTENCES:
        t = sig.tally(rows)
        out.append(f"{t['matched']} checks matched, {t['not_found']} found no record and {t['conflicts']} conflicted.")
    return out[:MAX_SENTENCES]


def _join(xs: list[str]) -> str:
    xs = [x.strip('"') if x.startswith('"') else x for x in xs]
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1]


def _cap(s: str) -> str:
    return s[:1].upper() + s[1:]


def write(r: Result, ask=None, progress=None) -> dict:
    """The summary for a result. ask(prompt) -> dict or None calls a model with the image; None: template only."""
    rows = sig.rows(r)
    f = facts(r, rows)
    n = len(sig.checked(rows))
    out = {"checks": n, "source": "template", "sentences": [], "rejected": []}
    if ask is not None:
        prompt = PROMPT.format(facts=json.dumps(f, ensure_ascii=False, indent=1), max_words=MAX_WORDS)
        for attempt in (1, 2):
            if progress:
                progress("summary", "run", f"AI summary, try {attempt}")
            try:
                ans = ask(prompt + ("" if attempt == 1 else f"\n\nYour last answer was rejected: {out['rejected'][-1]}. Follow the rules exactly."))
            except Exception as exc:  # noqa: BLE001 - the template stands in
                out["rejected"].append(f"model error: {type(exc).__name__}")
                break
            sentences = (ans or {}).get("sentences")
            problem = validate(sentences, f)
            if not problem:
                out["sentences"], out["source"] = split(sentences), "ai"
                break
            out["rejected"].append(problem)
    if not out["sentences"]:
        out["sentences"] = template(r, rows)
    if progress:
        progress("summary", "done", "AI summary" if out["source"] == "ai" else "written from the result")
    return out
