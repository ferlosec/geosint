"""The answer, in one object: what every screen, report and export says first.

Everything here comes from the Result. The web console, the HTML report and the copied summary read
the same Answer, so a place, a radius and a number are written the same way everywhere.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from geosint import signals
from geosint.geo import fmt_radius
from geosint.models import CONFLICT, FIXED, MATCH, NARROWED, NOT_FOUND, PLACE_NOT_FOUND, Result

LEVEL_LABEL = {"street": "Street level", "city": "City level", "country": "Country level"}
LEVEL_TONE = {"street": "match", "city": "partial", "country": "partial"}  # colour meaning of the level chip

# what helps when nothing was located: (key of the action, button text)
HELP_KEYS = ("keys", "Set up a model")
HELP_NONE = ("", "")


@dataclass
class Answer:
    located: bool
    title: str  # "<place>, <city>, <country>", or "Not located"
    level: str = ""  # street, city, country
    level_label: str = ""
    radius_m: float | None = None
    confidence: int | None = None  # percent at the decided level
    how: str = ""  # one plain sentence: how it was found, or why not
    agree: tuple[int, int] | None = None  # models that back the place, models that answered
    matched: int = 0  # checks matched at the place
    sources: int = 0  # data sources behind those checks
    lat: float | None = None
    lon: float | None = None
    help: tuple[str, str] = HELP_NONE  # when not located: (action, button text)
    clues: list[str] = field(default_factory=list)  # IDs of the matched clues, strongest first
    facing: float | None = None  # camera heading in degrees, when sight lines fix the camera

    @property
    def radius(self) -> str:
        return fmt_radius(self.radius_m) if self.radius_m else ""

    @property
    def counts(self) -> str:
        """'2 of 3 models agree · 5 checks matched · 3 sources'; parts without data are left out."""
        parts = []
        if self.agree and self.agree[1]:
            n, m = self.agree
            parts.append(f"{n} of {m} models agree" if m > 1 else "1 model answered")
        if self.located or self.matched:
            parts.append(f"{self.matched} check{'s' if self.matched != 1 else ''} matched")
        if self.sources:
            parts.append(f"{self.sources} source{'s' if self.sources != 1 else ''}")
        return " · ".join(parts)

    @property
    def chips(self) -> list[str]:
        """Line 2 of the answer card: level, radius, confidence, camera heading."""
        return [x for x in (self.level_label, self.radius, f"{self.confidence}%" if self.confidence is not None else "",
                            f"facing {self.facing:.0f}° {compass(self.facing)}" if self.facing is not None else "") if x]


def title_of(r: Result) -> str:
    """'<place>, <city>, <country>' at the decided level, each part once."""
    if r.level == "country":
        return r.country_name or re.sub(r"\s*\([A-Z]{2}\)$", "", (r.levels.get("country") or {}).get("value") or "") or r.country
    head = r.place.split(",")[0].strip() if r.place else ""
    return ", ".join(dict.fromkeys(x for x in (head, r.city, r.country_name or r.country) if x))


def _and(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _how(rows: list[dict], matched: list[dict], r: Result) -> str:
    if not matched:
        return "The models placed the photo here. No map check matched it yet."
    lead = sorted(matched, key=lambda m: not m["points"])[:2]  # things found on the map first
    whats = [_short(m["what"]) for m in lead]
    srcs = list(dict.fromkeys((signals.at(m, 1) or {}).get("source") or "" for m in lead))
    srcs = [s for s in srcs if s][:2]
    seen = _and(whats)
    return f"{seen[0].upper() + seen[1:]} in the photo {'match' if len(whats) > 1 else 'matches'} " + (
        f"{_and(srcs)} at this place." if srcs else "this place.")


def _short(what: str) -> str:
    """A clue in a few words: the part before the first comma."""
    head = what.split(",")[0].strip()
    return head if head.startswith('"') or len(head) <= 48 else head[:47].rstrip() + "…"


def _why_not(r: Result) -> tuple[str, tuple[str, str]]:
    stop = next((n for n in r.notes if n.startswith("Can't locate")), "")
    if stop or not r.stack and not r.candidates and not r.clues:
        return "No AI model could read the photo, so there was nothing to check.", HELP_KEYS
    if r.verdict == PLACE_NOT_FOUND:
        return "The file says an AI tool made it, and nothing in it matches a real place.", HELP_NONE
    if not r.candidates:
        return "The models named no place that could be found on a map.", HELP_NONE
    if r.no_checks:
        return f"No check could run: {r.no_checks}.", HELP_NONE
    return "No possible place passed enough checks to name it.", HELP_NONE


def compass(deg: float) -> str:
    return ("N", "NE", "E", "SE", "S", "SW", "W", "NW")[round(deg % 360 / 45) % 8]


def _facing(r: Result, sel: int) -> float | None:
    from geosint import views

    cam = views.camera(r, sel)
    return cam.get("heading") if cam else None


def of(r: Result, sel: int = 1) -> Answer:
    """The answer for a result. sel: the possible place the counts are for (1 = the answer)."""
    rows = signals.rows(r)
    matched = sorted([x for x in signals.checked(rows, sel) if signals.outcome(x, sel) == MATCH],
                     key=lambda x: signals.strength(x, sel)) if r.candidates else []
    sources = {(signals.at(x, sel) or {}).get("source") for x in signals.checked(rows, sel)} if r.candidates else set()
    sources.discard("")
    sources.discard(None)
    c = r.candidates[sel - 1] if r.candidates and 1 <= sel <= len(r.candidates) else None
    agree = tuple(c.agree) if c is not None and c.agree else None
    if r.verdict in (FIXED, NARROWED) and (r.level or r.verdict == FIXED):
        level = r.level or "street"
        pct = (r.levels.get(level) or {}).get("pct")
        return Answer(
            located=True, title=title_of(r) or (c.name if c else ""), level=level, level_label=LEVEL_LABEL.get(level, ""),
            radius_m=r.radius_m if level != "country" else None, confidence=int(pct) if pct is not None else None,
            how=_how(rows, matched, r), agree=agree, matched=len(matched), sources=len(sources),
            lat=r.lat, lon=r.lon, clues=[m["id"] for m in matched], facing=_facing(r, sel))
    why, help_ = _why_not(r)
    return Answer(located=False, title="Not located", how=why, agree=agree, matched=len(matched), sources=len(sources),
                  help=help_, clues=[m["id"] for m in matched])


OUTCOME_WORD = {MATCH: "MATCH", NOT_FOUND: "NOT FOUND", CONFLICT: "CONFLICT"}
