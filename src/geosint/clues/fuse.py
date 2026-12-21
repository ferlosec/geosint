"""Validate provider output and fuse it across providers."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from geosint import refdata, text
from geosint.clues.prompt import CATEGORIES
from geosint.clues.prompt import KINDS as _KINDS
from geosint.clues.providers import ProviderOutput
from geosint.models import Clue

KINDS = set(_KINDS)
# kinds that count for a category when checking that the answer covered every category
COVERS = {"building": {"building", "infrastructure", "skyline"}, "sky": {"sky", "weather", "shadow"}}
SAME_BOX = 0.6  # two clues of one kind whose boxes overlap this much are one object (full image and a tile)
PEOPLE = re.compile(r"\b(person|people|man|woman|men|women|child|children|boy|girl|face|faces|tourist|pedestrian|crowd|portrait)\b", re.I)


@dataclass
class Guess:
    name: str
    country: str
    lat: float | None
    lon: float | None
    confidence: float
    reason: str
    provider: str
    radius_km: float | None = None  # how far off the model says it may be
    rank: int = 1  # its place in that model's own list, 1 = first


@dataclass
class Fused:
    clues: list[Clue] = field(default_factory=list)
    sun: dict[str, Any] = field(default_factory=dict)
    weather: dict[str, Any] = field(default_factory=dict)
    scene: str = ""
    interpretation: str = ""  # what the scene shows, from the first read; sentences about people are dropped
    guesses: list[Guess] = field(default_factory=list)
    providers: list[str] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)
    dropped_people: int = 0
    none_visible: set[str] = field(default_factory=set)
    landmarks: list[Guess] = field(default_factory=list)  # "resembles a known place" answers, hypotheses
    log: list[str] = field(default_factory=list)

    def missing(self) -> list[str]:
        """Categories with neither a clue nor a "none visible" answer."""
        kinds = {c.kind for c in self.clues}
        return [k for k in CATEGORIES if k not in self.none_visible and not (COVERS.get(k, {k}) & kinds)]


def iou(a: list[float] | None, b: list[float] | None) -> float:
    if not a or not b:
        return 0.0
    w = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    h = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = w * h
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def to_image(bbox: list[float] | None, tile: list[float] | None) -> list[float] | None:
    """A box given relative to a crop, as fractions of the whole image."""
    if not bbox or not tile:
        return bbox
    x0, y0, x1, y1 = tile
    return [round(x0 + bbox[0] * (x1 - x0), 4), round(y0 + bbox[1] * (y1 - y0), 4),
            round(x0 + bbox[2] * (x1 - x0), 4), round(y0 + bbox[3] * (y1 - y0), 4)]


def _f(v: Any, lo: float = 0.0, hi: float = 1.0, default: float = 0.0) -> float:
    try:
        return max(lo, min(hi, float(v)))
    except (TypeError, ValueError):
        return default


def _bbox(v: Any) -> list[float] | None:
    if not isinstance(v, (list, tuple)) or len(v) != 4:
        return None
    try:
        b = [max(0.0, min(1.0, float(x))) for x in v]
    except (TypeError, ValueError):
        return None
    if b[2] <= b[0] or b[3] <= b[1]:
        return None
    return b


def _key(label: str) -> str:
    return text.fold(label)


def language_code(value) -> str:
    """ISO 639-1 code from what a model wrote: 'cs', 'cs-CZ', 'Czech' or 'čeština' all give 'cs'."""
    v = text.clean(str(value or "")).lower()
    if not v:
        return ""
    names = refdata.load("language_names.json")["languages"]
    if v in names:
        return names[v]
    head = v.replace("_", "-").split("-")[0]
    return head if 2 <= len(head) <= 3 and head.isalpha() else ""


def script_code(value) -> str:
    """ISO 15924 code: 'Latn', 'latin' and 'Latin' all give 'Latn'."""
    v = text.clean(str(value or ""))
    if len(v) == 4 and v.isalpha():
        return v.title()
    return refdata.load("language_names.json")["scripts"].get(v.lower(), "")


SHADOW_DIRS = {"left", "right", "toward_camera", "away_from_camera"}


def clean_sun(raw) -> dict:
    """Model sun answer to plain types: booleans and numbers, or nothing. Template text is not an answer."""
    if not isinstance(raw, dict):
        return {}
    vis = raw.get("shadows_visible")
    vis = vis if isinstance(vis, bool) else str(vis).strip().lower() in ("true", "yes")
    try:
        el = float(raw.get("sun_elevation_deg"))
        el = el if 0 < el <= 90 else None
    except (TypeError, ValueError):
        el = None
    try:
        unc = min(45.0, max(5.0, float(raw.get("elevation_uncertainty_deg"))))
    except (TypeError, ValueError):
        unc = 15.0
    d = str(raw.get("shadow_direction_image") or "").strip().lower()
    return {"shadows_visible": vis, "sun_elevation_deg": el if vis else None, "elevation_uncertainty_deg": unc,
            "shadow_direction_image": d if d in SHADOW_DIRS else None, "evidence": str(raw.get("evidence") or "")[:300]}


def merge_sun(fused, raw) -> bool:
    """Take a sun answer from a second, shadow-only question when the first gave no elevation."""
    s = clean_sun(raw)
    if s.get("shadows_visible") and s.get("sun_elevation_deg") is not None:
        fused.sun = {**s, "votes": 1, "pass": "shadow question"}
        return True
    return False


def clean_clue(raw: dict, provider: str, feats: set[str]) -> Clue | None:
    kind = str(raw.get("kind", "")).lower().strip()
    if kind not in KINDS:
        kind = "infrastructure" if kind else "landmark"
    label = text.clean(raw.get("label", ""))[:160]
    if not label or PEOPLE.search(label):
        return None
    attrs = raw.get("attrs") if isinstance(raw.get("attrs"), dict) else {}
    attrs = {k: ((text.spaced if k in ("brand", "name") else text.clean)(v) if isinstance(v, str) else v)
             for k, v in attrs.items() if v not in (None, "", [], {})}
    if isinstance(attrs.get("cues"), str):
        attrs["cues"] = [attrs["cues"]]
    osm = [str(x) for x in (raw.get("osm") or []) if str(x) in feats]
    return Clue(
        kind=kind,
        label=label,
        value=text.spaced(raw.get("value") or "")[:200],
        confidence=_f(raw.get("confidence"), default=0.5),
        bbox=_bbox(raw.get("bbox")),
        language=language_code(raw.get("language")),
        script=script_code(raw.get("script")),
        osm=osm,
        attrs=attrs,
        providers=[provider],
    )


def fuse(outputs: list[ProviderOutput]) -> Fused:
    feats = set(refdata.load("osm_features.toml")["features"])
    fused = Fused()
    by_key: dict[tuple[str, str], Clue] = {}
    sun_votes: list[dict] = []
    for out in outputs:
        if out.error:
            if out.pass_name in ("full", "first") and out.provider not in fused.errors:
                fused.errors[out.provider] = out.error
            else:
                fused.log.append(f"{out.provider} {out.pass_name} pass failed: {out.error}")
            continue
        if out.provider not in fused.providers:
            fused.providers.append(out.provider)
        fused.errors.pop(out.provider, None)  # one pass answered: the provider works
        d = out.data or {}
        if d.get("interpretation") and not fused.interpretation:
            keep = [s for s in re.split(r"(?<=[.!?])\s+", text.clean(str(d["interpretation"]))) if s and not PEOPLE.search(s)]
            fused.interpretation = " ".join(keep)[:400]
        fused.none_visible |= {str(x).lower() for x in (d.get("none_visible") or []) if str(x).lower() in CATEGORIES}
        for raw in d.get("clues") or []:
            if not isinstance(raw, dict):
                continue
            c = clean_clue(raw, out.provider, feats)
            if c is None:
                fused.dropped_people += 1
                continue
            c.bbox = to_image(c.bbox, out.tile)
            k = (c.kind, _key(c.value or c.label))
            if k not in by_key and c.kind != "text":
                k = next((key for key, o in by_key.items() if o.kind == c.kind and iou(o.bbox, c.bbox) >= SAME_BOX), k)
            if k in by_key:
                cur = by_key[k]
                cur.providers = sorted(set(cur.providers) | {out.provider})
                cur.confidence = max(cur.confidence, c.confidence)
                cur.osm = sorted(set(cur.osm) | set(c.osm))
                for ak, av in c.attrs.items():
                    cur.attrs.setdefault(ak, av)
                cur.bbox = cur.bbox or c.bbox
            else:
                by_key[k] = c
        if isinstance(d.get("sun"), dict):
            sun_votes.append(clean_sun(d["sun"]))
        if isinstance(d.get("weather"), dict) and not fused.weather:
            fused.weather = {k: v for k, v in d["weather"].items() if v not in (None, "", "unknown")}
        if d.get("scene") and not fused.scene:
            fused.scene = str(d["scene"])
        for g in (d.get("landmarks") or [])[:3]:
            if isinstance(g, dict) and text.clean(str(g.get("name") or "")) and not PEOPLE.search(str(g.get("name"))):
                name = text.clean(str(g["name"]))[:160]
                if not any(x.name.lower() == name.lower() for x in fused.landmarks):
                    fused.landmarks.append(Guess(name, "", None, None, _f(g.get("confidence"), default=0.3),
                                                 text.clean(str(g.get("reason") or ""))[:300], out.provider))
        for rank, g in enumerate((d.get("candidates") or [])[:5], start=1):
            if not isinstance(g, dict) or not g.get("name"):
                continue
            lat, lon = g.get("lat"), g.get("lon")
            ok = isinstance(lat, (int, float)) and isinstance(lon, (int, float)) and -90 <= lat <= 90 and -180 <= lon <= 180
            fused.guesses.append(Guess(
                name=str(g["name"])[:160],
                country=str(g.get("country_code") or "").upper()[:2],
                lat=float(lat) if ok else None,
                lon=float(lon) if ok else None,
                confidence=_f(g.get("confidence"), default=0.3),
                reason=str(g.get("reason") or "")[:300],
                provider=out.provider,
                radius_km=float(g["radius_km"]) if isinstance(g.get("radius_km"), (int, float)) and g["radius_km"] > 0 else None,
                rank=rank,
            ))
    fused.clues = sorted(by_key.values(), key=lambda c: (-len(c.providers), -c.confidence))
    elevations = [s for s in sun_votes if s.get("shadows_visible") and isinstance(s.get("sun_elevation_deg"), (int, float))]
    if elevations:
        vals = sorted(float(s["sun_elevation_deg"]) for s in elevations)
        mid = vals[len(vals) // 2]
        unc = max(float(s.get("elevation_uncertainty_deg") or 15) for s in elevations)
        fused.sun = {
            "shadows_visible": True,
            "sun_elevation_deg": mid,
            "elevation_uncertainty_deg": max(unc, (vals[-1] - vals[0]) / 2),
            "shadow_direction_image": elevations[0].get("shadow_direction_image"),
            "evidence": elevations[0].get("evidence", ""),
            "votes": len(elevations),
        }
    elif sun_votes:
        fused.sun = {"shadows_visible": any(s.get("shadows_visible") for s in sun_votes)}
    return fused
