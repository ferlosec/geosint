"""Typed results. Everything a verdict rests on is an Evidence row."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from typing import Any

# check outcomes at a place
MATCH = "MATCH"  # evidence supports this place
NOT_FOUND = "NOT FOUND"  # the source has no record; missing data is not evidence against a place
CONFLICT = "CONFLICT"  # evidence contradicts this place
CANT_CHECK = "CAN'T CHECK"  # no source covers this kind of clue, or the source could not be read
OUTCOMES = (MATCH, NOT_FOUND, CONFLICT, CANT_CHECK)
INFO = "INFO"
SKIP = "SKIP"
DETECTED = "DETECTED"  # a detector fired: a declaration, signature, watermark or edit trace
NONE = "NONE"  # a detector ran and found nothing

# location verdicts
FIXED = "FIXED"
NARROWED = "NARROWED"
UNRESOLVED = "UNRESOLVED"
PLACE_NOT_FOUND = "PLACE NOT FOUND"

# authenticity verdicts
SYNTHETIC_DECLARED = "SYNTHETIC (declared)"
LIKELY_SYNTHETIC = "LIKELY SYNTHETIC"
EDITED = "EDITED"
NO_SYNTHETIC_SIGNALS = "NO SYNTHETIC SIGNALS"
UNDETERMINED = "UNDETERMINED"

# claim verdicts
CONSISTENT = "CONSISTENT"
INCONSISTENT = "INCONSISTENT"
UNVERIFIABLE = "UNVERIFIABLE"

TIME_BOUND = "TIME-BOUND"
TIME_CONSISTENT = "TIME-CONSISTENT"
TIME_INCONSISTENT = "TIME-INCONSISTENT"



@dataclass
class Evidence:
    """One check. clue: what was seen. source: who said or measured it. check: what was tested."""

    clue: str
    source: str
    check: str
    result: str  # MATCH, CONFLICT, INFO, SKIP
    candidates: list[int] = field(default_factory=list)  # 1-based candidate ranks it applies to
    engine: str = ""
    detail: dict[str, Any] = field(default_factory=dict)
    cached: bool = False


@dataclass
class Clue:
    kind: str  # text, infrastructure, building, vegetation, terrain, landmark, skyline, shadow, weather
    label: str
    value: str = ""
    confidence: float = 0.0
    bbox: list[float] | None = None  # x0, y0, x1, y1, fractions of width and height
    language: str = ""
    script: str = ""
    osm: list[str] = field(default_factory=list)  # feature keys from data/osm_features.toml
    attrs: dict[str, Any] = field(default_factory=dict)
    providers: list[str] = field(default_factory=list)


@dataclass
class Candidate:
    name: str
    lat: float
    lon: float
    country: str = ""
    score: float = 0.0
    radius_m: float = 0.0
    providers: list[str] = field(default_factory=list)
    model_confidence: float = 0.0
    display_name: str = ""
    anchor: tuple[float, float] | None = None  # point that best fits the matched OSM features
    checks: dict[str, str] = field(default_factory=dict)  # engine -> MATCH/CONFLICT
    from_guess: bool = False
    from_gps: bool = False
    city: str = ""
    country_name: str = ""
    strength: float = 0.0  # sum of specificity of map features found
    query: str = ""  # the name the candidate was geocoded from
    landmark: dict[str, Any] = field(default_factory=dict)  # named place this resembles, resolved in Wikidata
    links: dict[str, str] = field(default_factory=dict)
    explanation: str = ""
    votes: dict[str, list[float]] = field(default_factory=dict)  # AI provider -> [stated confidence, rank it gave]
    agree: list[int] = field(default_factory=list)  # [models that back this place, models that answered]
    found_by: str = ""  # "region search" when the region search found it


@dataclass
class Authenticity:
    verdict: str = UNDETERMINED
    generator: str = ""
    vendor: str = ""
    method: str = ""  # e.g. "C2PA, signed", "PNG parameters chunk"
    camera: str = ""
    captured: str = ""  # DateTimeOriginal as written
    captured_source: str = ""
    also: list[str] = field(default_factory=list)
    signals: list[Evidence] = field(default_factory=list)
    checks: list[Evidence] = field(default_factory=list)  # every detector that ran: DETECTED, NONE or SKIP
    note: str = ""


@dataclass
class TimeResult:
    verdict: str = ""  # TIME-CONSISTENT, TIME-INCONSISTENT (capture time known), TIME-BOUND (date only) or ""
    window_local: str = ""  # times on the date when the sun fits the shadows
    capture_local: str = ""  # stated capture time, hh:mm, when known
    check: str = ""  # the sun at the capture time against the shadows, or the file dates that disagree
    taken: str = ""  # best capture time the file states, as written
    taken_source: str = ""  # where it was read, e.g. EXIF:DateTimeOriginal
    stamps: list[dict] = field(default_factory=list)  # every date in the file: kind, field, text
    file_check: str = ""  # whether the dates in the file agree with each other, one line
    date: str = ""
    method: str = ""
    utc_offset: str = ""
    windows: list[tuple[str, str]] = field(default_factory=list)
    date_source: str = ""
    estimate_deg: float | None = None
    tolerance_deg: float | None = None
    sun_azimuth: float | None = None
    sun_elevation: float | None = None

    @property
    def summary(self) -> str:
        """One line under the verdict: the stated time when there is one, else the window or the date."""
        if self.capture_local:
            return f"{self.capture_local} local · {self.date_source}"
        return self.window_local or self.date


@dataclass
class ClaimResult:
    verdict: str = UNVERIFIABLE
    place: str = ""
    date: str = ""
    lat: float | None = None
    lon: float | None = None
    reasons: list[str] = field(default_factory=list)


@dataclass
class InputInfo:
    path: str
    sha256: str
    size: int
    media_type: str
    source_url: str = ""
    fetched_at: str = ""
    width: int = 0
    height: int = 0
    phash: str = ""
    dhash: str = ""
    name: str = ""  # original file name (uploads and downloads are stored by hash)
    format: str = ""  # JPEG, PNG, WEBP ...
    source_page: str = ""  # web page the image was taken from, when the input was a page URL


@dataclass
class Result:
    input: InputInfo
    verdict: str = UNRESOLVED
    radius_m: float | None = None
    place: str = ""
    country: str = ""
    lat: float | None = None
    lon: float | None = None
    city: str = ""
    country_name: str = ""
    levels: dict[str, Any] = field(default_factory=dict)  # country, city, street: value, pct, passed, signals
    level: str = ""  # deepest level that passes: street, city, country, or empty
    calibrated: bool = False  # level percentages fitted on the benchmark
    no_checks: str = ""  # why no location check ran, when none did
    stack: str = ""  # the AI models that read the image, e.g. "Local: <model> + GeoCLIP"
    timings: list[Any] = field(default_factory=list)  # (step, seconds, how it ended), for --debug
    interpretation: str = ""  # what the scene shows, from the first read; places and scenery only
    summary: dict[str, Any] = field(default_factory=dict)  # sentences, source (ai or template), checks, rejected
    links: dict[str, str] = field(default_factory=dict)
    search: dict[str, Any] = field(default_factory=dict)  # region search: region, filters, stages with counts, points
    sun_band: dict[str, Any] = field(default_factory=dict)  # where the sun stood as the shadows show, at the capture time
    search_links: dict[str, str] = field(default_factory=dict)  # reverse image search
    references: list[dict[str, Any]] = field(default_factory=list)  # geotagged Commons photos near the result
    forensics: dict[str, Any] = field(default_factory=dict)  # JPEG encoder, platform traces
    candidates: list[Candidate] = field(default_factory=list)
    evidence: list[Evidence] = field(default_factory=list)
    clues: list[Clue] = field(default_factory=list)
    authenticity: Authenticity = field(default_factory=Authenticity)
    time: TimeResult = field(default_factory=TimeResult)
    claim: ClaimResult | None = None
    country_scores: dict[str, float] = field(default_factory=dict)
    faces: int = 0
    face_boxes: list[list[int]] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    context: str = ""
    guess: str = ""
    providers: list[str] = field(default_factory=list)
    requests: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)  # plain sentences for the reader
    log: list[str] = field(default_factory=list)  # technical detail: shown collapsed and with -v
    generated_at: str = ""
    version: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Result:
        """The Result that to_dict wrote. Unknown keys from other versions are ignored."""
        d = dict(d)

        def make(kind, v):
            if v is None:
                return None
            names = {f.name for f in fields(kind)}
            return kind(**{k: x for k, x in v.items() if k in names})

        def evid(v):
            return [make(Evidence, e) for e in v or []]

        a = dict(d.get("authenticity") or {})
        a["signals"], a["checks"] = evid(a.get("signals")), evid(a.get("checks"))
        out = make(cls, {**d, "input": make(InputInfo, d["input"]), "candidates": [make(Candidate, c) for c in d.get("candidates") or []],
                         "evidence": evid(d.get("evidence")), "clues": [make(Clue, c) for c in d.get("clues") or []],
                         "authenticity": make(Authenticity, a), "time": make(TimeResult, d.get("time") or {}),
                         "claim": make(ClaimResult, d.get("claim"))})
        for c in out.candidates:
            if isinstance(c.anchor, list):
                c.anchor = tuple(c.anchor)
        out.time.windows = [tuple(w) for w in out.time.windows]
        return out
