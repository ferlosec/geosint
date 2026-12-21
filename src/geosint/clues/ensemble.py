"""Several models, one answer: how many independent models back each possible place.

Every model's ranked places are geocoded first (engine._candidates). A model backs a place when it
named it, or when one of its own positions lies within its stated radius of it (at least NEAR_M, at
most REACH_MAX_M). Each model counts once per place, with its best confidence and rank there.

The model score of a place is the backing models' confidence, weighted by the rank each gave it,
summed over every model that answered and divided by their number. Agreement raises it; a place
only one model names is held at LONE_MAX, however sure that model says it is.
"""

from __future__ import annotations

from geosint.clues import catalog
from geosint.clues.fuse import Guess
from geosint.geo import haversine
from geosint.models import Candidate

NEAR_M = 2000.0  # the same spot, whatever radius the model gave
REACH_MAX_M = 25000.0  # a vague position backs places at most this far away
LONE_MAX = 0.5


def models(names: list[str]) -> list[str]:
    """The AI providers among a list of sources (no EXIF, GeoCLIP, text reader or analyst)."""
    known = set(catalog.ids())
    return [n for n in dict.fromkeys(names) if n in known]


def vote(c: Candidate, provider: str, confidence: float, rank: int) -> None:
    """Record one model's backing; a model keeps its strongest vote for a place."""
    cur = c.votes.get(provider)
    if cur is None or confidence / max(1, rank) > cur[0] / max(1, cur[1]):
        c.votes[provider] = [round(float(confidence), 3), int(rank)]


def merge(into: Candidate, other: Candidate) -> None:
    for p, (conf, rank) in other.votes.items():
        vote(into, p, conf, int(rank))


def apply(cands: list[Candidate], guesses: list[Guess], answered: list[str]) -> None:
    """Votes from positions near each place, then agreement and model score for every place a model backs."""
    answered = models(answered)
    m = len(answered)
    for c in cands:
        for p in models(c.providers):
            if p not in c.votes and p in answered:
                vote(c, p, c.model_confidence or 0.3, 1)
        for g in guesses:
            if g.lat is None or g.lon is None or g.provider not in answered:
                continue
            reach = max(NEAR_M, min((g.radius_km or 0) * 1000, REACH_MAX_M))
            if haversine(g.lat, g.lon, c.lat, c.lon) <= reach:
                vote(c, g.provider, g.confidence, g.rank)
        backers = [p for p in c.votes if p in answered]
        if not backers or not m:
            c.agree = []
            continue
        for p in backers:
            if p not in c.providers:
                c.providers.append(p)
        total = sum(c.votes[p][0] / max(1, c.votes[p][1]) for p in backers) / m
        c.model_confidence = round(min(total, LONE_MAX) if len(backers) == 1 else total, 3)
        c.agree = [len(backers), m]


def line(c: Candidate) -> str:
    """'<n> of <m> models agree', or '' when no model backs the place."""
    if not c.agree:
        return ""
    n, m = c.agree
    if m == 1:
        return "1 model answered"
    return f"{n} of {m} models agree"


def backed_by(c: Candidate) -> str:
    """'2 of 3 models agree (Gemini, Groq)': the agreement and the models behind it, strongest vote first."""
    who = sorted((p for p in c.votes if p in catalog.ids()), key=lambda p: -c.votes[p][0] / max(1, c.votes[p][1]))
    said = line(c)
    return f"{said} ({', '.join(catalog.label(p) for p in who)})" if said and who else said


def suggested(c: Candidate) -> str:
    """The sources that proposed a place, AI providers by name, then the agreement."""
    names = [catalog.label(p) if p in catalog.ids() else p for p in c.providers]
    out = ", ".join(dict.fromkeys(names)) or "-"
    return out + (f" · {line(c)}" if line(c) else "")
