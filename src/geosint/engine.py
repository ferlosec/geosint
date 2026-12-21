"""The pipeline: provenance, clues, knowledge base, candidates, verification, verdicts."""

from __future__ import annotations

import contextlib
import math
import re
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from PIL import Image, ImageOps

from geosint import __version__, faces, inputs, levels, search, streetlevel, text
from geosint import strings as S
from geosint.clues import catalog, ensemble, fuse, local, ocr, prompt, providers
from geosint.config import Config
from geosint.geo import fmt_radius, haversine, links
from geosint.kb import score as kb
from geosint.models import (
    CANT_CHECK,
    CONFLICT,
    CONSISTENT,
    FIXED,
    INCONSISTENT,
    INFO,
    MATCH,
    NARROWED,
    NOT_FOUND,
    PLACE_NOT_FOUND,
    SKIP,
    SYNTHETIC_DECLARED,
    TIME_BOUND,
    TIME_CONSISTENT,
    TIME_INCONSISTENT,
    UNRESOLVED,
    UNVERIFIABLE,
    Candidate,
    ClaimResult,
    Clue,
    Evidence,
    Result,
    TimeResult,
)
from geosint.net import Net, OfflineMiss
from geosint.provenance import authenticity, metadata, timeline
from geosint.verify import (
    brands,
    camera,
    commons,
    geocode,
    geometry,
    landmark,
    nature,
    overpass,
    overture,
    satellite,
    skyline,
    sun,
    sunband,
    tineye,
    weather,
)

Progress = Callable[[str, str, str], None]

# candidate score weights (docs/method.md)
W_KB, W_MODEL, W_OSM, W_SUN, W_WEATHER, W_NATURE = 0.25, 0.20, 0.30, 0.10, 0.05, 0.10
GEOCODERS_AGREE_M = 2000.0  # Nominatim and Photon results this close name the same place
DEDUPE_M = 2000
MAX_CANDIDATES = 8
FIXED_SPREAD_M = 100
MIN_RADIUS_M = 75
GPS_RADIUS_M = 30
SUN_TOL_FLOOR = 8.0
NO_PROVIDER = "No AI model is set up, so the location was not analysed. Add a key or start Ollama."
STRONG = 0.7  # specificity sum needed before map features place a candidate (one rare feature, or several common ones)
TIE_RATIO = 0.8  # a rival candidate with this share of the best map strength blocks NARROWED and FIXED
# countries, continents and seas are not candidates; states stay (some cities are filed as provinces)
GEOCLIP_RADIUS_M = 2000  # map checks around a GeoCLIP area centre
LANDMARK_MAX = 5  # named-place hypotheses looked up per image
LANDMARK_RADIUS_M = 500
PLACES_AT_ONCE = 4  # possible places checked at the same time; each service has its own cap in net.py
SAME_TEXT = 0.8  # name similarity above which the reader and the model read the same text
MIN_PHOTOS = 5  # photos of a named place compared before "none matches" lowers that place
ENTITY_NEAR_M = 100  # a map feature this close to a named place's own position is that place
VIEW_M = 150  # how far from a confirmed named place the camera is taken to be; not calibrated
MIN_OUTDOOR_CLUES = 5  # fewer clues than this for an outdoor photo: ask once more with a stricter prompt
TILE_OVERLAP = 0.1  # quarters overlap by this fraction so an object on a seam is whole in one of them
TILES = [(x0, y0, x0 + 0.5 + TILE_OVERLAP, y0 + 0.5 + TILE_OVERLAP)
         for y0 in (0.0, 0.5 - TILE_OVERLAP) for x0 in (0.0, 0.5 - TILE_OVERLAP)]
BROAD_TYPES = {"continent", "country", "sea", "ocean"}
MAX_PLACE_EXTENT_M = 100_000  # a geocoded area wider than this is a region: its centre says nothing about the spot
FIXED_STRENGTH = 2.0
MAP_FULL = 2.0  # map strength that gives the full map share of the fit; not calibrated
# A model's sun elevation from shadow length is often 20-30° off (measured: small vision models read high
# sun as low). Until the benchmark calibrates it, the estimate can confirm a time or place, never contradict
# one. A shadow with the sun below the horizon, and shadow direction against a camera heading, still fail.
SUN_ESTIMATE_CAN_FAIL = False
NOT_DECISIVE = "model estimates of shadow length are often 20-30° off, so this does not count"
SHADOW_AZ_TOL = 60.0  # degrees; shadows are rarely exactly perpendicular to the image plane
# shadow direction in the image -> sun azimuth relative to camera heading
SHADOW_TO_SUN = {"left": 90.0, "right": -90.0, "toward_camera": 0.0, "away_from_camera": 180.0}


@dataclass
class Options:
    context: str = ""
    guess: str = ""
    claim_place: str = ""
    claim_date: str = ""
    mode: str = "locate"  # locate, real, time, claim
    fixtures: list[Path] = field(default_factory=list)  # recorded provider outputs (tests)
    timeout: float = 0.0  # seconds for the whole analysis, set by the analyst; 0: no limit, every check runs to the end
    search: dict | None = None  # region search filters set by the analyst (search.Filters fields); None: defaults
    when: str = ""  # when the photo was taken, from the analyst, used when the file gives no time: "YYYY-MM-DD HH:MM[+HH:MM]"


def _plain_outcome(result: str | None, what: str) -> str:
    """One check outcome as a short step detail."""
    return {MATCH: f"{what} fits", CONFLICT: f"{what} does not fit"}.get(result or "", f"{what}: nothing to compare")


def _noop(engine: str, status: str, detail: str) -> None:
    pass


def parse_exif_time(s: str) -> datetime | None:
    m = re.match(r"(\d{4})[:-](\d{2})[:-](\d{2})[ T](\d{2}):(\d{2})(?::(\d{2}))?", s or "")
    if not m:
        return None
    y, mo, d, h, mi, sec = (int(x) if x else 0 for x in m.groups())
    try:
        return datetime(y, mo, d, h, mi, sec)
    except ValueError:
        return None


def parse_offset(s: str) -> timedelta | None:
    m = re.match(r"^([+-])(\d{2}):?(\d{2})$", (s or "").strip())
    if not m:
        return None
    sign = -1 if m.group(1) == "-" else 1
    return sign * timedelta(hours=int(m.group(2)), minutes=int(m.group(3)))


def parse_claim_date(s: str) -> tuple[datetime | None, bool]:
    """Returns (naive local datetime, has_time)."""
    s = (s or "").strip()
    for fmt, has_time in (("%Y-%m-%dT%H:%M", True), ("%Y-%m-%d %H:%M", True), ("%Y-%m-%dT%H:%M:%S", True), ("%Y-%m-%d", False)):
        try:
            return datetime.strptime(s, fmt), has_time
        except ValueError:
            continue
    return None, False


STOPPED = "Stopped before the analysis finished. The result is partial."


class Stopped(Exception):
    """The analyst cancelled the run."""


class Engine:
    def __init__(self, cfg: Config, net: Net, progress: Progress | None = None, provider_names: list[str] | None = None):
        self.cfg = cfg
        self.net = net
        self.net.overpass = list(cfg.overpass)  # the map check reads its endpoints from here
        self._report = progress or _noop
        self.provider_names = provider_names
        self.timings: list[tuple[str, float, str]] = []  # (step, seconds, how it ended), in order
        self._started: dict[str, float] = {}
        self._cancelled = False
        self._count = threading.Lock()
        self._vision = threading.Lock()  # one photo comparison at a time: the image model is not shared between threads
        self._matched = self._land = 0
        self._deadline: float | None = None  # only a --timeout the analyst set ends steps early
        self._limited: list[str] = []
        self._heading: float | None = None
        self._models: dict[str, str] = {}  # provider -> the model it runs, chosen before the first read
        self._untested: dict[str, str] = {}  # provider -> why its model failed the test; kept only if it answers the first read
        self._guesses: list = []
        self._answered: list[str] = []
        self._fixtures = False
        self._brand_cache: dict | None = None
        self._skyline = None
        self._focal35: float | None = None
        self._geoclip_areas = None
        self._geoclip_error = ""
        self._brand_notes: list[str] = []
        self._resolved: list[dict] = []  # named places resolved for this image
        self._log: list[str] = []
        self._img = None
        self._found: dict[int, dict] = {}  # rank -> map feature key -> instances found there
        self._feats: list = []
        self._timeline = timeline.Timeline()
        self._has_time = True
        self.on_clues = None  # called with the partial result once clues are fused (web console draws boxes early)
        self.on_first = None  # called after the first read: top place, clue boxes, the scene
        self.on_faces = None  # called once faces are hidden: the image may be shown from here on
        self.on_place = None  # called per possible place when its checks are done: (place, its checks)

    # ------------------------------------------------------------------ never get stuck
    def progress(self, step: str, status: str, detail: str = "") -> None:
        """Report a step and time it: "run" starts the clock, any other state stops it."""
        now = time.monotonic()
        if status == "run":
            self._started.setdefault(step, now)
        elif step in self._started:
            self.timings.append((step, round(now - self._started.pop(step), 2), status))
        self._report(step, status, detail)

    def cancel(self) -> None:
        """Stop at the next step boundary; run() then returns what it has."""
        self._cancelled = True

    def _timed(self, step: str, key: str, fn, default=None, service: str = ""):
        """fn() to the end. A slow source is waited for, never dropped: after WAIT_NOTE_S the step says what it waits on.

        Only the analyst ends a step early: Cancel, or a --timeout they set. The call runs in a helper
        thread, so it must return its result and change nothing shared. Errors reach the caller.
        """
        if self._cancelled:
            raise Stopped
        if self._deadline is not None and time.monotonic() >= self._deadline:
            self.progress(step, "timeout", S.LIMIT_STEP.format(service=service or step))
            self._limited.append(service or step)
            return default
        box: dict = {}

        def work() -> None:
            try:
                box["v"] = fn()
            except Exception as exc:  # noqa: BLE001 - handed to the caller below
                box["e"] = exc

        th = threading.Thread(target=work, daemon=True)
        th.start()
        while th.is_alive():
            th.join(0.1)
            if self._cancelled:
                raise Stopped
            if self._deadline is not None and time.monotonic() >= self._deadline:
                self.progress(step, "timeout", S.LIMIT_STEP.format(service=service or step))
                self._limited.append(service or step)
                return default
        if "e" in box:
            raise box["e"]
        return box.get("v", default)

    # ------------------------------------------------------------------ run
    def run(self, path: Path, info, opts: Options) -> Result:
        """Analyse one image. Cancel (cancel(), or Ctrl-C in a terminal) returns the partial result."""
        self._cancelled, self._limited, self.timings, self._started = False, [], [], {}
        self._deadline = time.monotonic() + opts.timeout if opts.timeout and opts.timeout > 0 else None
        self._partial = r = Result(input=info, context=opts.context, guess=opts.guess, version=__version__)
        try:
            r = self._run(path, info, opts, r)
        except (Stopped, KeyboardInterrupt):
            r = self._partial
            r.verdict = r.verdict if r.candidates and r.levels else UNRESOLVED
            r.notes.append(STOPPED)
            r.requests = list(self.net.log)
        cut = list(dict.fromkeys(self._limited))
        if cut:
            r.notes.append(S.LIMIT_NOTE.format(seconds=round(opts.timeout), services=", ".join(cut)))
        r.timings = list(self.timings)
        return r

    def _run(self, path: Path, info, opts: Options, r: Result) -> Result:
        p = self.progress
        r.search_links = inputs.search_links(info.source_url)
        r.generated_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        if info.media_type != "image":
            r.notes.append(f"This file type cannot be analysed: {info.media_type}.")
            return r

        p("read", "done", f"{info.format or info.media_type} {info.width}x{info.height}")
        p("provenance", "run", "metadata, content credentials, AI marks")
        md = metadata.read(path)
        self._heading = md.gps_direction
        with Image.open(path) as im0:
            img = ImageOps.exif_transpose(im0).convert("RGB")
        r.metadata = md.summary()
        r.authenticity = authenticity.assess(path, md, img, info.name)
        self._timeline = timeline.collect(md, info.name or path.name)
        r.evidence += self._timeline.checks
        r.evidence += r.authenticity.signals
        p("provenance", "done", r.authenticity.verdict)

        p("faces", "run", "finding faces to blur")
        r.face_boxes = faces.detect(img)
        r.faces = len(r.face_boxes)
        safe = faces.blur(img, r.face_boxes)
        p("faces", "done", f"{r.faces} hidden")
        if self.on_faces:
            self.on_faces(r)

        if opts.mode == "real":
            r.verdict = ""
            r.requests = list(self.net.log)
            return r

        # clues
        stop = self._choose_models(r, opts)
        if stop:
            p("clues", "skip", stop)
            r.notes.append(stop)
            r.verdict = UNRESOLVED
            r.requests = list(self.net.log)
            return r
        self._log = []
        self._matched = self._land = 0  # map features and land checks matched so far, over all places
        self._broad: list[str] = []
        self._resolved = []
        self._img = safe
        self._found, self._feats = {}, []
        self._brand_cache, self._brand_notes = None, []
        self._geoclip_areas, self._geoclip_error = None, ""
        self._skyline = None if opts.fixtures else skyline.photo_skyline(safe)
        try:
            self._focal35 = float(md.exif.get("FocalLengthIn35mmFilm") or 0) or None
        except (TypeError, ValueError):
            self._focal35 = None
        self._fixtures = bool(opts.fixtures)  # a replay uses recorded answers only
        if self._skyline is not None:  # camera roll and pitch from the line of the skyline
            hz = geometry.horizon(self._skyline[0], self._skyline[1], camera.fov_of(self._focal35), skyline.WIDTH)
            r.evidence.append(Evidence(clue="horizon line", source="geometry", check=f"camera roll {hz['roll']:+.1f}°, pitch {hz['pitch']:+.1f}° (assumed: {hz['assumed']})",
                                       result=INFO, engine="geometry", detail=hz))
        if self.cfg.key("tineye") and not opts.fixtures:
            self._reverse(safe, info, r)
        first = self._first(safe, opts)
        stop = self._keep_untested(first, r)
        if stop:
            p("clues", "skip", stop)
            r.notes.append(stop)
            r.verdict = UNRESOLVED
            r.requests = list(self.net.log)
            return r
        if (first or self._geoclip_areas) and self.on_first:
            f1 = fuse.fuse(first)
            r.clues, r.providers, r.interpretation = f1.clues, f1.providers, f1.interpretation
            shown = [Candidate(name=g.name, lat=g.lat, lon=g.lon, country=g.country, providers=[g.provider],
                               model_confidence=g.confidence, radius_m=(g.radius_km or 0) * 1000)
                     for g in f1.guesses if g.lat is not None][:5]
            for a in (self._geoclip_areas or ([], False))[0][:3]:
                agree = any(haversine(a.lat, a.lon, c.lat, c.lon) <= max(a.spread_km * 1000, GEOCLIP_RADIUS_M) for c in shown)
                shown.append(Candidate(name=f"GeoCLIP {a.lat:.2f}, {a.lon:.2f}", lat=a.lat, lon=a.lon, providers=["GeoCLIP"],
                                       model_confidence=round(a.prob, 3), radius_m=max(a.spread_km * 1000, GEOCLIP_RADIUS_M)))
                if agree:
                    r.log.append(f"first read: GeoCLIP and the AI model agree on the area at {a.lat:.2f}, {a.lon:.2f}")
            r.candidates = shown
            self.on_first(r)
            r.candidates = []
        self._sources(first, r)
        outputs = first + self._clues(safe, opts)
        f = fuse.fuse(outputs)
        r.interpretation = f.interpretation
        self._text(safe, f, r, opts)
        r.log += self._log + f.log
        if f.missing() and outputs:
            r.log.append("the AI model said nothing about: " + ", ".join(f.missing()))
        self._sun_pass(safe, f, opts)
        r.clues = f.clues
        r.providers = f.providers
        if self.on_clues:
            self.on_clues(r)
        if not outputs:
            r.notes.append(NO_PROVIDER)
        for prov, err in f.errors.items():
            r.notes.append(f"The AI model ({prov}) could not read the image: {err}")
        for c in f.clues:
            r.evidence.append(Evidence(
                clue=_clue_text(c), source=" ".join(c.providers), check="model observation (hypothesis)",
                result=INFO, engine="clues", detail={"kind": c.kind, "confidence": c.confidence},
                cached=any(o.cached for o in outputs if o.provider in c.providers),
            ))

        # knowledge base
        p("knowledge base", "run", "country scores from clues")
        r.country_scores, factors = kb.score(f.clues)
        if r.country_scores:
            top = list(r.country_scores.items())[:2]
            kinds = sorted({k for cc, _ in top[:1] for k in kb.supporting(factors, cc)})
            r.evidence.append(Evidence(
                clue="  ".join(f"{cc} {v:.2f}" for cc, v in top), source="knowledge base",
                check=" ".join(kinds) or "clue factors", result=INFO, engine="kb",
                detail={"factors": [{"name": x.name, "kind": x.kind, "strength": round(x.strength, 2)} for x in factors]},
            ))
        p("knowledge base", "done", ", ".join(f"{k} {v:.2f}" for k, v in list(r.country_scores.items())[:3]) or "no country cues")

        # time anchor
        local_dt, offset, time_src = self._capture_time(md, opts)
        band = self._sun_band(r, f, local_dt, offset, time_src, opts)

        # candidates
        p("candidates", "run", "geocode model guesses")
        cands = self._candidates(md, f, r, opts)
        p("candidates", "done", f"{len(cands)} possible places")

        # verification
        feats = overpass.features_for(f.clues)
        self._feats = feats
        osm_attempted = bool(feats)
        if feats and (not opts.fixtures or opts.search is not None):
            cands += self._region_search(cands, feats, f, r, opts)
        if self._skyline is not None and any(k != "flat" for k in nature.attr_clues(f.clues, "relief")):
            cands += self._skyline_scan(cands, r, opts)
        self._verify_all(cands, feats, f, r, local_dt, offset)
        if band is not None and band.source == "analyst":
            self._band_checks(band, cands, r)
        gone = self._landmark_places(cands, r)
        ensemble.apply([c for c in cands if c not in gone], self._guesses, self._answered)
        self._agreement(cands, gone, r)
        self._score(cands, r)
        presort = list(cands)
        cands[:] = [c for c in cands if c not in gone]
        cands.sort(key=lambda c: -c.score)
        remap = {presort.index(c) + 1: i for i, c in enumerate(cands, start=1)}
        merged = {presort.index(c) + 1 for c in gone}
        r.evidence = [e for e in r.evidence if not (e.candidates and set(e.candidates) <= merged)]  # checks of a merged place
        for e in r.evidence:
            e.candidates = sorted(remap[x] for x in e.candidates if x in remap)
        r.candidates = cands

        self._verdict(r, cands, osm_attempted, feats)
        self._time(r, f, local_dt, offset, time_src)
        if opts.mode == "claim" or opts.claim_place:
            r.claim = self._claim(r, md, f, feats, opts)
        self._references(r)
        from geosint.report import explain

        for i, c in enumerate(r.candidates, start=1):
            c.explanation = explain.candidate(r, i)
        self._summary(r, opts)
        r.log = list(dict.fromkeys(r.log))
        r.requests = list(self.net.log)
        return r

    # ------------------------------------------------------------ helpers
    def _names(self) -> list[str]:
        """Providers asked to run: the analyst's list (only those that can run) or every configured one."""
        named = self.provider_names or self.cfg.providers
        return providers.selectable(self.cfg, list(named)) if named else providers.configured(self.cfg)

    def _ready(self) -> list[str]:
        """Providers with a model chosen: the ones that read the image."""
        return [n for n in self._names() if self._models.get(n)]

    def _choose_models(self, r: Result, opts: Options) -> str:
        """Pick each provider's model before the first read. Returns a reason to stop when no provider can read images."""
        self._models, self._untested = {}, {}
        if opts.fixtures:
            return ""
        names = self._names()
        if not names:
            return ""  # the run goes on without a model: map, file and land checks still answer

        def one(name: str) -> None:
            self.progress(f"models:{name}", "run", "choosing a model")
            c = catalog.pick(name, self.cfg, self.net, self.progress)
            model, note = c.model, c.note
            if model:
                pl = local.planned(model) if name == "ollama" else None
                if pl is not None:  # a smaller model may run in its place; the plan says why
                    model = pl.model
                    r.log.extend(f"local model: {n}" for n in pl.notes)
                    r.log.append(f"local model {pl.model}: {pl.line()}")
                self._models[name] = model
                if not c.tested:
                    self._untested[name] = note
                where = f", {pl.where}" if pl is not None and pl.where else ""
                self.progress(f"models:{name}", "done", f"{model} ({note}{where})")
            else:
                self.progress(f"models:{name}", "skip", note)
                r.notes.append(note[0].upper() + note[1:] + ".")

        self._each(names, one)
        ready = self._ready()
        r.stack = providers.stack(self.cfg, ready, self._models)
        if "ollama" in ready and providers.small_local(self.cfg, ready, self._models["ollama"]) and S.SMALL_MODEL not in r.notes:
            r.notes.append(S.SMALL_MODEL)  # once, in the notes; never in the summary
        if ready:
            return ""
        return "Can't locate: no model of " + ", ".join(catalog.label(n) for n in names) + " can read images. The reasons are above."

    def _keep_untested(self, first: list[providers.ProviderOutput], r: Result) -> str:
        """A model that failed the test is kept when it answered the first read, and dropped with both reasons when not.
        Returns a reason to stop when no model is left and nothing else read the image."""
        if not self._untested:
            return ""
        by = {o.provider: o for o in first}
        for name, why in self._untested.items():
            o = by.get(name)
            label, model = catalog.label(name), self._models.get(name, "")
            if o is not None and not o.error and o.data:
                r.log.append(f"{label}: {model} failed the test ({why}) but answered the first read; used")
                self.progress(f"models:{name}", "done", f"{model} answered the first read; used")
                continue
            self._models.pop(name, None)
            got = o.error if o is not None else "not asked"
            r.notes.append(f"{label}: {model} failed the test ({why}) and the first read ({got}).")
            self.progress(f"models:{name}", "skip", f"{model}: first read failed ({got[:120]})")
        self._untested = {}
        if self._ready() or self._geoclip_areas:
            return ""
        return "Can't locate: no model read the image. The reasons are above."

    def _clues(self, img: Image.Image, opts: Options) -> list[providers.ProviderOutput]:
        if opts.fixtures:
            outs = [providers.from_fixture(fx) for fx in opts.fixtures]
            for o in outs:
                self.progress(f"clues:{o.provider}", "done", "demo data")
            return outs
        names = self._ready()

        def one(name: str, outs: list) -> list[providers.ProviderOutput]:
            model = self._models[name]
            self.progress(f"clues:{name}", "run", model)
            o = providers.run(name, img, self.cfg, self.net, opts.context, model=model, grounded=False)
            outs.append(o)
            n = len((o.data or {}).get("clues") or [])
            self.progress(f"clues:{name}", "error" if o.error else "done", o.error or f"{n} clues" + (" (cached)" if o.cached else ""))
            if o.error:
                return outs
            if name != "ollama" and (o.data or {}).get("scene") != "indoor" and n < MIN_OUTDOOR_CLUES:  # local GPU time: no second pass
                self.progress(f"clues:{name}", "run", f"only {n} clues for an outdoor photo, asking again")
                again = providers.run(name, img, self.cfg, self.net, model=model, text=prompt.strict(opts.context), grounded=False)
                again.pass_name = "strict"
                outs.append(again)
                got = len((again.data or {}).get("clues") or [])
                self._log.append(f"{name} listed {n} clues for an outdoor photo; asked again with a stricter prompt and got {got}")
                self.progress(f"clues:{name}", "done", f"{got} clues on the second try")
            if self.cfg.tiles:
                for i, box in enumerate(TILES, start=1):
                    self.progress(f"clues:{name}", "run", f"detail pass, quarter {i} of 4")
                    w, h = img.size
                    crop = img.crop((round(box[0] * w), round(box[1] * h), round(box[2] * w), round(box[3] * h)))
                    t = providers.run(name, crop, self.cfg, self.net, model=model, text=prompt.tile(opts.context), grounded=False)
                    t.tile, t.pass_name = list(box), "tile"
                    outs.append(t)
                self.progress(f"clues:{name}", "done", "detail passes on 4 quarters")
            return outs

        acc: list[list] = []

        def one_kept(name: str) -> list:
            got: list = []
            acc.append(got)  # filled as passes finish, so a timeout keeps what is done
            one(name, got)
            return got

        self._timed("clues", "clues", lambda: self._each(names, one_kept), service="the AI model (clue passes)")
        outs = [o for group in acc for o in list(group)]
        if not names:
            self.progress("clues", "skip", "no provider configured")
        return outs

    def _text(self, img: Image.Image, f: fuse.Fused, r: Result, opts: Options) -> None:
        """Text read from the image by the local reader: exact boxes for text the model saw, and text it missed."""
        if not self.cfg.ocr or opts.fixtures:  # recorded answers stand for all reading: a replay must not depend on what is installed
            return
        if not ocr.available():
            self.progress("ocr", "skip", "text reader not installed (reinstall geosint)")
            return
        self.progress("ocr", "run", "whole image and 4 quarters")
        try:
            found = self._timed("ocr", "clues", lambda: ocr.read(img, TILES), service="the text reader")
        except Exception as exc:  # noqa: BLE001 - an optional reader failing must not stop the run
            self.progress("ocr", "error", f"{type(exc).__name__}: {str(exc)[:120]}")
            return
        if found is None:
            return
        new = 0
        texts = [c for c in f.clues if c.kind == "text" and c.value]
        for p in found:
            same = next((c for c in texts if text.similar(c.value, p.text) >= SAME_TEXT or text.fold(p.text) in text.fold(c.value)), None)
            if same is not None:
                same.bbox = same.bbox or p.box  # the reader's box is exact; the model's is kept when it gave one
                same.attrs["read_by"] = "text reader"
                if "ocr" not in same.providers:
                    same.providers.append("ocr")
                continue
            if fuse.PEOPLE.search(p.text):
                continue
            c = Clue(kind="text", label="text", value=text.spaced(p.text)[:200], confidence=round(p.score, 2), bbox=p.box,
                     attrs={"read_by": "text reader"}, providers=["ocr"])
            f.clues.append(c)
            texts.append(c)
            new += 1
        self.progress("ocr", "done", f"{len(found)} phrases, {new} new")

    def _each(self, names: list[str], fn) -> list:
        """fn(name) for every provider at the same time; results in the order of names."""
        if len(names) <= 1:
            return [fn(n) for n in names]
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=len(names)) as pool:
            return list(pool.map(fn, names))

    def _first(self, img: Image.Image, opts: Options) -> list[providers.ProviderOutput]:
        """Stage 1, the first read: every provider says where the photo is and which visible things say so."""
        if opts.fixtures:
            return []
        names = self._ready()

        def one(name: str) -> providers.ProviderOutput:
            model = self._models[name]
            size = providers.sent_size(img, name, model)
            self.progress(f"first:{name}", "run", model)
            search = bool(catalog.get(name).grounding)
            o = providers.run(name, img, self.cfg, self.net, model=model, text=prompt.first(opts.context, opts.guess, size, search=search))
            o.pass_name = "first"
            if not o.error:
                o.data = prompt.first_to_standard(o.data or {}, size)
            top = ((o.data or {}).get("candidates") or [{}])[0] if not o.error else {}
            said = f"{top['name']} {round(float(top.get('confidence') or 0) * 100)}%" if top.get("name") else "no place named"
            self.progress(f"first:{name}", "error" if o.error else "done", o.error or said + (" (cached)" if o.cached else ""))
            return o

        done: list = []

        def one_kept(name: str) -> None:
            if name == "GeoCLIP":
                self._geoclip_read()
            else:
                done.append(one(name))

        jobs = names + (["GeoCLIP"] if self.cfg.geoclip and self.cfg.vision else [])
        self._timed("first", "first", lambda: self._each(jobs, one_kept), service="the AI model (first read)")
        return list(done)

    def _reverse(self, safe, info, r: Result) -> None:
        """TinEye: copies of the photo online and when they were first seen. Sends the face-blurred copy."""
        self.progress("reverse", "run", "TinEye")
        try:
            matches = self._timed("reverse", "check", lambda: tineye.search(self.net, self.cfg, safe, info.sha256), default=None, service="TinEye")
        except OfflineMiss:
            matches = None
        except Exception as exc:  # noqa: BLE001 - named in the notes; the analysis goes on
            r.notes.append(S.SOURCE_FAILED.format(service="TinEye") + f" ({str(exc)[:120]})")
            self.progress("reverse", "error", type(exc).__name__)
            return
        if matches is None:
            return
        day, page = tineye.earliest(matches)
        check = (f"{len(matches)} copies online, first seen {day} on {page}" if day else f"{len(matches)} copies online") if matches else "no copies online"
        r.evidence.append(Evidence(clue="the photo itself", source="TinEye", check=check, result=INFO, engine="reverse",
                                   detail={"matches": len(matches), "first_seen": day, "url": page,
                                           "domains": sorted({m["domain"] for m in matches if m["domain"]})[:20]}))
        self.progress("reverse", "done", check)

    def _geoclip_read(self) -> None:
        """GeoCLIP's most likely areas, kept for the first read and the possible places."""
        from geosint.clues import geoclip

        if not geoclip.available() or self._img is None:
            return
        if self.cfg.offline:  # the weights come from the local cache only
            import os

            os.environ["HF_HUB_OFFLINE"] = "1"
        self.progress("first:GeoCLIP", "run", "image-to-location model on the CPU")
        try:
            self._geoclip_areas = geoclip.predict(self._img)
        except Exception as exc:  # noqa: BLE001 - named in the step and the log; the AI models still answer
            self._geoclip_error = f"{type(exc).__name__}: {str(exc)[:120]}"
            self.progress("first:GeoCLIP", "error", type(exc).__name__)
            return
        areas, _ = self._geoclip_areas
        self.progress("first:GeoCLIP", "done", ", ".join(f"{a.lat:.2f}, {a.lon:.2f} {a.prob:.0%}" for a in areas[:3]) or "no area above 5%")

    def _agreement(self, cands: list[Candidate], gone: list[Candidate], r: Result) -> None:
        """One evidence row per place a model backs: how many of the models that answered back it, and which."""
        for i, c in enumerate(cands, start=1):
            if c in gone or not c.agree:
                continue
            who = sorted(ensemble.models(list(c.votes)), key=lambda p: -c.votes[p][0])
            r.evidence.append(Evidence(
                clue=ensemble.line(c), source=", ".join(catalog.label(p) for p in who), check="independent models, first read and clue passes",
                result=INFO, candidates=[i], engine="ensemble",
                detail={"agree": c.agree, "votes": {catalog.label(p): {"confidence": v[0], "rank": int(v[1])} for p, v in c.votes.items()}}))

    def _sources(self, first: list[providers.ProviderOutput], r: Result) -> None:
        """Every web page a grounded first read cites, as evidence: what the model looked up, where."""
        for o in first:
            if o.error or not o.grounded:
                continue
            who = catalog.label(o.provider)
            if not o.sources:
                r.log.append(f"{who} searched the web for the first read; it cited no page")
            for src in o.sources:
                r.evidence.append(Evidence(
                    clue="first read", source=f"web search ({who})", check=src["title"] or src["url"], result=INFO,
                    engine="grounding", cached=o.cached, detail={"url": src["url"], "provider": o.provider, "model": o.model}))

    def _summary(self, r: Result, opts: Options) -> None:
        """AI summary from the result and the image, validated; the template when no model can write it."""
        from geosint import summary

        names = [] if opts.fixtures else [n for n in self._ready() if n != "ollama"]  # a local model's GPU time goes to the image
        ask = None
        if names and r.providers and self._img is not None:
            name = names[0]

            def ask(prompt: str) -> dict:
                o = providers.run(name, self._img, self.cfg, self.net, model=self._models[name], text=prompt, grounded=False)
                if o.error:
                    raise RuntimeError(o.error)
                return o.data

        out = self._timed("summary", "summary", lambda: summary.write(r, ask, self.progress), service="the AI model (summary)")
        r.summary = out or summary.write(r, None, None)
        for why in r.summary.get("rejected", []):
            r.log.append(f"AI summary rejected: {why}")

    def _sun_pass(self, img: Image.Image, f: fuse.Fused, opts: Options) -> None:
        """One shadow-only question when the clue answer gave no sun elevation for an outdoor daylight photo.

        Small models often skip the sun block of the long prompt; a short, single-task prompt gets an answer.
        """
        if opts.fixtures or f.sun.get("sun_elevation_deg") is not None:
            return
        if f.scene == "indoor" or (f.weather or {}).get("sky") == "overcast":
            return
        names = self._ready()
        if not names:
            return
        name = names[0]
        self.progress("sun", "run", f"shadow question to {name}")
        o = providers.run(name, img, self.cfg, self.net, model=self._models[name], text=prompt.SUN, grounded=False)
        got = not o.error and fuse.merge_sun(f, o.data)
        self.progress("sun", "done", f"sun {f.sun['sun_elevation_deg']:.0f}° from shadows" if got else "no measurable shadow")

    def _sun_band(self, r: Result, f: fuse.Fused, local_dt, offset, src: str, opts: Options) -> sunband.Band | None:
        """Every place where the sun stood as the shadows show, at the capture time (the file's, else the analyst's)."""
        if not f.sun.get("shadows_visible"):
            return None
        source = src
        est = f.sun.get("sun_elevation_deg")
        tol = max(SUN_TOL_FLOOR, float(f.sun.get("elevation_uncertainty_deg") or 15)) if est is not None else None
        if local_dt is None or not self._has_time:
            if not opts.when:
                r.sun_band = {"needs_time": True, "estimate": est, "tolerance": tol}  # the console asks for a time
                return None
            try:
                local_dt, offset = sunband.parse_when(opts.when)
            except ValueError:
                r.notes.append(f"time not read: {opts.when!r}; write YYYY-MM-DD HH:MM, with +HH:MM for the UTC offset")
                return None
            source = "analyst"
        exp = self._expected_sun_azimuth(f)
        band = sunband.compute(local_dt, offset, source, float(est) if est is not None else None, tol, exp, SHADOW_AZ_TOL)
        d = band.to_dict()
        r.sun_band = d
        parts = [f"sun up on {d['share_up'] * 100:.0f} % of the Earth"]
        if est is not None:
            parts.append(f"at {band.elev_lo:.0f}° to {band.elev_hi:.0f}° on {d['share_fit'] * 100:.0f} %")
        if exp is not None:
            parts.append(f"azimuth {exp:.0f}°±{SHADOW_AZ_TOL:.0f}° from the shadows and the camera heading")
        r.evidence.append(Evidence(
            clue="shadows" + (f", sun est. {est:.0f}°±{tol:.0f}°" if est is not None else ""), source="solar",
            check=f"sun band at {band.when} ({'time from the analyst' if source == 'analyst' else source}): " + ", ".join(parts)
            + ("" if est is None or SUN_ESTIMATE_CAN_FAIL else f"; the elevation range is shown, not counted: {NOT_DECISIVE}"),
            result=INFO, engine="sun band", detail={k: v for k, v in d.items() if not k.startswith("rects")}))
        return band

    def _band_checks(self, band: sunband.Band, cands: list[Candidate], r: Result) -> None:
        """With a time from the analyst: a place where the sun was down cannot show these shadows."""
        for rank, c in enumerate(cands, start=1):
            if c.lat is None or "sun" in c.checks:
                continue
            if not band.sun_up(c.lat, c.lon):
                c.checks["sun"] = CONFLICT
                r.evidence.append(Evidence("shadows", "solar", f"the sun was below the horizon here at {band.when} (time from the analyst)",
                                           CONFLICT, candidates=[rank], engine="sun band"))
            else:
                r.evidence.append(Evidence("shadows", "solar", f"inside the sun band at {band.when} (time from the analyst)"
                                           if band.inside(c.lat, c.lon) else f"sun up here at {band.when}, outside the elevation range; {NOT_DECISIVE}",
                                           INFO, candidates=[rank], engine="sun band"))

    def _capture_time(self, md, opts: Options) -> tuple[datetime | None, timedelta | None, str]:
        best = self._timeline.best
        if best is None:
            return None, None, ""
        self._has_time = best.has_time
        return best.local, (timedelta(0) if best.kind == timeline.GPS_UTC else self._timeline.offset), timeline.label(best.field)

    def _geocode(self, q: str, country: str = "", viewbox=None):
        try:
            return self._timed("candidates", "check", lambda: geocode.search(self.net, q, country, viewbox), service="the geocoder")
        except OfflineMiss:
            return None
        except Exception:  # noqa: BLE001
            return None

    def _photon(self, q: str, country: str = ""):
        try:
            return geocode.photon(self.net, q, country)
        except Exception:  # noqa: BLE001 - fallback source; a failure leaves the guess unplaced
            return None

    def _candidates(self, md, f: fuse.Fused, r: Result, opts: Options) -> list[Candidate]:
        cands: list[Candidate] = []
        viewbox = None
        if opts.guess:
            hp = self._geocode(opts.guess)
            if hp:
                viewbox = hp.bbox
                r.evidence.append(Evidence(f"analyst guess: {opts.guess}", "analyst", "biases candidate search, not scored", INFO, engine="candidates"))
        if md.lat is not None and md.lon is not None:
            name = f"EXIF GPS {md.lat:.5f}, {md.lon:.5f}"
            cc = ""
            rp = None
            try:
                rp = geocode.reverse(self.net, md.lat, md.lon)
                if rp:
                    name, cc = geocode.short_name(rp), rp.country
            except Exception:  # noqa: BLE001
                pass
            city = cname = ""
            if rp:
                city, cname = rp.city, rp.country_name
            cands.append(Candidate(name=name, lat=md.lat, lon=md.lon, country=cc, providers=["exif"], from_gps=True, display_name=name, city=city, country_name=cname))
            r.evidence.append(Evidence(f"EXIF GPS {md.lat:.5f}, {md.lon:.5f}", "exif", "a claim: file metadata can be edited; checked against map, sun, weather below", INFO, engine="candidates"))
        for g in f.guesses:
            place = self._geocode(g.name, "", viewbox)
            if place is None and g.country:
                place = self._geocode(g.name.split(",")[0], g.country, viewbox)
            second = None
            if place is None:
                place = self._photon(g.name, g.country)
                if place is not None:
                    r.log.append(f"{g.provider} suggested {g.name}: found by Photon, not Nominatim")
            elif not opts.fixtures:
                second = self._photon(g.name, g.country)  # the second geocoder: same place, or another place with that name
            if place is None and "," in g.name:
                rest = g.name.split(",", 1)[1].strip()
                place = self._geocode(rest, g.country, viewbox)
                if place is not None:
                    r.log.append(f"{g.provider} suggested {g.name}: not on the map, searched {rest} instead")
            if place is not None:
                broad = (place.rank <= 4 or bool({place.addresstype, place.kind.split("=")[-1]} & BROAD_TYPES)
                         or place.extent_m() > MAX_PLACE_EXTENT_M)
                if g.lat is not None and not broad and haversine(g.lat, g.lon, place.lat, place.lon) > 50000:
                    r.log.append(f"{g.provider} suggested {g.name} with coordinates more than 50 km from where the map puts it; the map position is used")
                if broad and g.lat is not None:
                    # a region by name, but with a position: the position is the possible place
                    c = Candidate(name=g.name, lat=g.lat, lon=g.lon, country=place.country or g.country, providers=[g.provider],
                                  model_confidence=g.confidence, country_name=place.country_name, query=g.name)
                    c.radius_m = 1500.0
                    cands.append(c)
                    continue
                if broad:
                    # a region with no position: it counts for the country level, nothing can be checked on a map
                    r.log.append(f"{g.provider} suggested {g.name}: a whole region, kept for the country level, too large for map checks")
                    self._broad.append(g.name)
                    c = Candidate(name=geocode.short_name(place), lat=place.lat, lon=place.lon, country=place.country or g.country,
                                  providers=[g.provider], model_confidence=g.confidence, display_name=place.display_name,
                                  country_name=place.country_name, query=g.name)
                    c.checks["broad"] = "1"
                    if c.country:
                        cands.append(c)
                    continue
                c = Candidate(name=geocode.short_name(place), lat=place.lat, lon=place.lon, country=place.country or g.country,
                              providers=[g.provider], model_confidence=g.confidence, display_name=place.display_name,
                              city=place.city, country_name=place.country_name, query=g.name)
                c.radius_m = min(2000.0, max(300.0, place.extent_m() / 2)) if place.bbox else 1500.0
                if second is not None:
                    gap = haversine(place.lat, place.lon, second.lat, second.lon)
                    if gap <= GEOCODERS_AGREE_M:
                        c.checks["geocoders"] = "agree"
                        r.log.append(f"{g.name}: Nominatim and Photon agree ({gap:.0f} m apart)")
                    else:
                        r.log.append(f"{g.name}: Photon gives another place with this name, {gap / 1000:,.0f} km away; both are checked")
                        if not ({second.kind.split("=")[-1]} & BROAD_TYPES or second.extent_m() > MAX_PLACE_EXTENT_M):
                            alt = Candidate(name=geocode.short_name(second), lat=second.lat, lon=second.lon,
                                            country=second.country or g.country, providers=[g.provider],
                                            model_confidence=g.confidence * 0.5, display_name=second.display_name,
                                            city=second.city, country_name=second.country_name, query=g.name)
                            alt.radius_m = min(2000.0, max(300.0, second.extent_m() / 2)) if second.bbox else 1500.0
                            cands.append(alt)
            elif g.lat is not None:
                c = Candidate(name=g.name, lat=g.lat, lon=g.lon, country=g.country, providers=[g.provider], model_confidence=g.confidence)
                c.radius_m = 1500.0
            else:
                r.log.append(f"{g.provider} suggested {g.name}: not found on the map, skipped")
                continue
            cands.append(c)
        for g in f.guesses:  # each model's own rank and confidence for the place it named
            for c in cands:
                if c.query == g.name and g.provider in c.providers:
                    ensemble.vote(c, g.provider, min(g.confidence, c.model_confidence or g.confidence), g.rank)  # a second-geocoder alternative keeps its lower share
        cands += self._landmarks(f, r)
        if self.cfg.geoclip and self.cfg.vision and (not opts.fixtures or self._geoclip_areas is not None):
            cands += self._geoclip(r)
        if opts.guess and not f.guesses and md.lat is None:
            hp = self._geocode(opts.guess)
            if hp:
                c = Candidate(name=geocode.short_name(hp), lat=hp.lat, lon=hp.lon, country=hp.country, providers=["guess"], from_guess=True,
                              display_name=hp.display_name, city=hp.city, country_name=hp.country_name)
                c.radius_m = min(2000.0, max(300.0, hp.extent_m() / 2))
                cands.append(c)
        # knowledge base filter
        if r.country_scores:
            top_cc, top_v = next(iter(r.country_scores.items()))
            kept = []
            for c in cands:
                if top_v >= 0.5 and c.country and c.country != top_cc and r.country_scores.get(c.country, 0) < 0.01 and not c.from_gps:
                    r.evidence.append(Evidence(f"{c.name}", "knowledge base", f"country {c.country} scores <0.01 vs {top_cc} {top_v:.2f}", CONFLICT, engine="candidates", detail={"filtered": True}))
                    continue
                kept.append(c)
            cands = kept
        # dedupe 2 km
        merged: list[Candidate] = []
        for c in cands:
            dup = next((m for m in merged if haversine(m.lat, m.lon, c.lat, c.lon) <= DEDUPE_M), None)
            if dup:
                if c.landmark and not dup.landmark:
                    dup.landmark, dup.query = c.landmark, dup.query or c.query
                    if not dup.from_gps:
                        dup.lat, dup.lon, dup.name = c.lat, c.lon, c.name
                dup.providers = sorted(set(dup.providers) | set(c.providers))
                dup.model_confidence = max(dup.model_confidence, c.model_confidence)
                ensemble.merge(dup, c)
                if c.from_gps:
                    dup.from_gps = True
                    dup.lat, dup.lon = c.lat, c.lon
                continue
            merged.append(c)
        self._guesses, self._answered = f.guesses, f.providers
        ensemble.apply(merged, f.guesses, f.providers)
        return merged[:MAX_CANDIDATES]

    def _geoclip(self, r: Result) -> list[Candidate]:
        """GeoCLIP areas as possible places."""
        from geosint.clues import geoclip

        if not geoclip.available() or self._img is None:
            return []
        if self._geoclip_error:
            r.log.append(f"GeoCLIP could not run: {self._geoclip_error}")
            return []
        if self._geoclip_areas is None:  # not run in the first read (recorded answers): run it now
            self._geoclip_read()
        if self._geoclip_areas is None:
            return []
        areas, cached = self._geoclip_areas
        self.progress("geoclip", "run", "places named for GeoCLIP's areas")
        out = []
        for a in areas:
            rp = None
            with contextlib.suppress(Exception):
                rp = geocode.reverse(self.net, a.lat, a.lon, zoom=10)
            name = ", ".join(x for x in ((rp.city if rp else ""), (rp.country if rp else "")) if x) or f"{a.lat:.3f}, {a.lon:.3f}"
            c = Candidate(name=name, lat=a.lat, lon=a.lon, country=rp.country if rp else "", providers=["GeoCLIP"],
                          model_confidence=round(a.prob, 3), display_name=rp.display_name if rp else name,
                          city=rp.city if rp else "", country_name=rp.country_name if rp else "")
            c.radius_m = GEOCLIP_RADIUS_M
            out.append(c)
            r.evidence.append(Evidence(
                clue=f"GeoCLIP: {name}", source="GeoCLIP", check=f"{a.prob:.0%} of the model's weight within {a.spread_km:.0f} km",
                result=INFO, engine="geoclip", cached=cached,
                detail={"lat": a.lat, "lon": a.lon, "prob": round(a.prob, 3), "spread_km": a.spread_km, "points": a.points}))
        self.progress("geoclip", "done", ", ".join(f"{c.name} {c.model_confidence:.0%}" for c in out) or "no area above 5%")
        return out

    def _landmarks(self, f: fuse.Fused, r: Result) -> list[Candidate]:
        """Named places the scene resembles: kept as possible places only when Wikidata has them with a type the photo shows."""
        hyps = list(f.landmarks)
        for c in f.clues:
            nm = c.attrs.get("name") if c.kind == "landmark" else ""
            if nm and not any(text.plain(h.name) == text.plain(nm) for h in hyps):
                hyps.append(fuse.Guess(nm, "", None, None, c.confidence, c.label, ",".join(c.providers)))
        if not hyps:
            return []
        kinds = {c.kind for c in f.clues} | {"landmark"}
        lang = next((c.language for c in f.clues if c.kind == "text" and c.language), "")
        out = []
        for g in hyps[:LANDMARK_MAX]:
            self.progress("landmark", "run", f"{g.name}: Wikidata, OpenStreetMap")
            def look(name=g.name):
                pl = landmark.resolve(self.net, name, kinds, lang)
                if not pl.reason:
                    landmark.osm_check(self.net, pl)
                return pl

            pl = self._timed("landmark", "check", look, service="Wikidata")
            if pl is None:
                r.evidence.append(Evidence(clue=f"resembles {g.name}", source="Wikidata", check="the lookup timed out",
                                           result=CANT_CHECK, engine="landmark"))
                continue
            if pl.reason:
                # no such place, or a place of another type: the name is not confirmed, which says nothing against a place
                res = NOT_FOUND if (pl.mismatch or pl.missing) else CANT_CHECK
                r.evidence.append(Evidence(
                    clue=f"resembles {g.name}", source=f"Wikidata {pl.qid}".strip(), check=pl.reason,
                    result=res, engine="landmark", cached=pl.cached,
                    detail={"suggested_by": g.provider, "reason": g.reason, "url": pl.url}))
                self.progress("landmark", "done", f"{g.name}: {pl.reason}")
                continue
            rp = None
            with contextlib.suppress(Exception):
                rp = geocode.reverse(self.net, pl.lat, pl.lon, zoom=10)
            c = Candidate(name=pl.label, lat=pl.lat, lon=pl.lon, country=rp.country if rp else "",
                          providers=[g.provider], model_confidence=g.confidence, query=pl.label,
                          display_name=pl.label, city=rp.city if rp else "", country_name=rp.country_name if rp else "")
            c.radius_m = LANDMARK_RADIUS_M
            c.landmark = {"qid": pl.qid, "label": pl.label, "url": pl.url, "family": pl.family_label, "extent_m": pl.extent_m,
                          "description": pl.description, "osm": pl.osm, "osm_m": pl.osm_m, "suggested": g.name,
                          "reason": g.reason, "provider": g.provider, "name_score": pl.name_score, "cached": pl.cached}
            out.append(c)
            self._resolved.append({"label": pl.label, "lat": pl.lat, "lon": pl.lon})
            self.progress("landmark", "done", f"{g.name}: {pl.label} ({pl.family_label})")
        return out

    def _not_the_place(self, feats, found: dict, f: fuse.Fused) -> dict[str, str]:
        """Map features found for a landmark clue that are not the named place it resolved to: key -> the place's name.

        A clue that shows a named place is matched only by that place. Another feature of the same type nearby
        is not a match.
        """
        places = [lm for lm in self._resolved if lm.get("lat") is not None]
        if not places:
            return {}
        out = {}
        for ft in feats:
            hits = found.get(ft.key) or []
            if not hits or ft.key.startswith("name:"):
                continue
            if not any(0 < n <= len(f.clues) and f.clues[n - 1].kind == "landmark" for n in ft.clues):
                continue
            is_it = any(text.similar(h[2], lm["label"]) >= landmark.NAME_MATCH or haversine(h[0], h[1], lm["lat"], lm["lon"]) <= ENTITY_NEAR_M
                        for h in hits for lm in places)
            if not is_it:
                out[ft.key] = places[0]["label"]
        return out

    def _landmark_places(self, cands: list[Candidate], r: Result) -> list[Candidate]:
        """After the checks: confirm named places, record them at the other possible places, merge what is the same place.

        Confirmed: the right type plus one more independent signal (a matching photo, a name seen in the photo
        mapped there, or map features). The pin of a confirmed place is the place itself, with a radius of its
        size plus a viewing distance. A possible place inside that radius is the same place and is merged.
        A confirmed place elsewhere contradicts a possible place; an unconfirmed one says nothing about it.
        """
        gone: list[Candidate] = []
        for c in cands:
            lm = c.landmark
            if not lm or c in gone:
                continue
            more = (c.checks.get("visual") == MATCH or c.checks.get("named_feature") == MATCH
                    or float(c.checks.get("map_strength") or 0) >= FIXED_STRENGTH)
            if more:
                c.checks["landmark_confirmed"] = MATCH
                c.radius_m = max(MIN_RADIUS_M, float(lm.get("extent_m") or 0) / 2 + VIEW_M)
            for j, o in enumerate(cands, start=1):
                if o is c or o in gone:
                    continue
                d = haversine(o.lat, o.lon, c.lat, c.lon)
                inside = d <= max(o.radius_m or 0, LANDMARK_RADIUS_M)
                if inside and more and not o.landmark:
                    for p in o.providers:
                        if p not in c.providers:
                            c.providers.append(p)
                    c.model_confidence = max(c.model_confidence, o.model_confidence)
                    ensemble.merge(c, o)
                    c.from_gps = c.from_gps or o.from_gps
                    c.city, c.country, c.country_name = c.city or o.city, c.country or o.country, c.country_name or o.country_name
                    gone.append(o)
                    continue
                if inside:
                    o.checks.setdefault("landmark", MATCH)
                    r.evidence.append(Evidence(
                        clue=f"resembles {lm['suggested']}", source=f"Wikidata {lm['qid']}", check=f"{lm['label']} is {d:.0f} m from this place",
                        result=MATCH, candidates=[j], engine="landmark",
                        detail={"lat": c.lat, "lon": c.lon, "name": lm["label"], "distance_m": round(d), "url": lm["url"]}))
                elif more:
                    o.checks["landmark_conflict"] = CONFLICT
                    r.evidence.append(Evidence(
                        clue=f"resembles {lm['suggested']}", source=f"Wikidata {lm['qid']}",
                        check=f"{lm['label']} is {d / 1000:,.0f} km from this place", result=CONFLICT, candidates=[j], engine="landmark",
                        detail={"lat": c.lat, "lon": c.lon, "name": lm["label"], "distance_m": round(d), "url": lm["url"]}))
        return gone

    def _landmark_checks(self, rank: int, c: Candidate, r: Result, img) -> None:
        lm = c.landmark
        mapped = f", mapped {lm['osm_m']} m from its recorded position" if lm.get("osm") else ", not on OpenStreetMap"
        r.evidence.append(Evidence(
            clue=f"resembles {lm['suggested']}", source=f"Wikidata {lm['qid']}",
            check=f"{lm['label']}, a {lm['family']}{mapped}",
            result=MATCH, candidates=[rank], engine="landmark", cached=lm.get("cached", False),
            detail={"lat": c.lat, "lon": c.lon, "name": lm["label"], "distance_m": 0, "url": lm["url"],
                    "suggested_by": lm["provider"], "reason": lm["reason"]}))
        c.checks["landmark"] = MATCH
        if img is None:
            return
        self.progress(f"visual:{rank}", "run", f"location {rank}: photos of {lm['label']} ({', '.join(streetlevel.sources(self.cfg))})")
        def compare():
            return landmark.visual(self.net, img, c.lat, c.lon, LANDMARK_RADIUS_M, qid=lm["qid"],
                                   exclude=self.cfg.exclude_files, clip=self.cfg.vision,
                                   cfg=None if self._fixtures else self.cfg)

        with self._vision:  # wait for the turn first: the time budget counts the comparison, not the queue
            m, n = self._timed(f"visual:{rank}", "photo", compare, default=(None, 0), service="photos of the place")
        if m is not None and m.strong:
            how = f"similarity {m.clip:.2f}" if m.clip is not None else ""
            how += (", " if how else "") + f"{m.inliers} matching points"
            r.evidence.append(Evidence(
                clue=f"looks like a photo of {lm['label']}", source=m.source, check=f"{m.title} ({how})",
                result=MATCH, candidates=[rank], engine="visual",
                detail={"url": m.page, "thumb": m.thumb, "lat": m.lat, "lon": m.lon, "name": m.title,
                        "distance_m": round(m.distance_m), "inliers": m.inliers, "clip": m.clip, "pairs": m.pairs}))
            c.checks["visual"] = MATCH
        else:
            why = "no photos of the place found" if not n else f"none of {n} photos of the place is a close match"
            r.evidence.append(Evidence(
                clue=f"looks like a photo of {lm['label']}", source=", ".join(streetlevel.sources(self.cfg)), check=why,
                result=NOT_FOUND if n else CANT_CHECK, candidates=[rank], engine="visual"))
            if n >= MIN_PHOTOS:
                c.checks["visual"] = NOT_FOUND  # enough photos of the place were compared and none looks like the input
        self.progress(f"visual:{rank}", "done", "a close match" if c.checks.get("visual") == MATCH else "no close match")

    def _brand_hits(self, f: fuse.Fused) -> dict[int, tuple[str, list[dict]]]:
        """Clue number -> (name, NSI entries), looked up once per analysis."""
        with self._count:
            if self._brand_cache is not None:
                return self._brand_cache
        hits: dict[int, tuple[str, list[dict]]] = {}
        try:
            for i, cl in enumerate(f.clues, start=1):
                if cl.kind != "text":  # only words written in the photo: a scene word is not a brand
                    continue
                for name in dict.fromkeys(x for x in (cl.value,) if x and len(x) <= 60):
                    e = brands.lookup(self.net, name)
                    if e:
                        hits[i] = (name, e)
                        break
        except Exception as exc:  # noqa: BLE001 - the source is named in the notes, the other checks stand
            note = S.SOURCE_FAILED.format(service="Name Suggestion Index") + f" ({type(exc).__name__})"
            with self._count:
                self._brand_notes.append(note)
        with self._count:
            self._brand_cache = hits
        return hits

    def _brands(self, rank: int, c: Candidate, f: fuse.Fused, r: Result) -> None:
        hits = self._brand_hits(f)
        for n in self._brand_notes:
            if n not in r.notes:
                r.notes.append(n)
        worst = ""
        for i, (name, entries) in hits.items():
            res = brands.check(entries, c.country)
            inc, _every, _exc = brands.where(entries)
            if res == MATCH:
                chk = f"{entries[0]['name']} operates in {c.country}" + (f" and {len(inc) - 1} other countries" if len(inc) > 1 else " only")
            elif res == CONFLICT:
                shown = ", ".join(sorted(inc)[:8]) + (" ..." if len(inc) > 8 else "")
                chk = f"{entries[0]['name']} is listed in {shown}, not {c.country}"
            else:
                chk = f"{entries[0]['name']} is listed without a country limit"
            r.evidence.append(Evidence(clue=name, source="Name Suggestion Index", check=chk, result=res, candidates=[rank], engine="brand",
                                       detail={"clues": [i], "countries": sorted(inc), "wikidata": entries[0].get("wikidata", "")}))
            if res == CONFLICT or (res == MATCH and worst != CONFLICT):
                worst = res
        if worst:
            c.checks["brand"] = worst

    def _skyline_check(self, rank: int, c: Candidate, r: Result) -> None:
        """The ridge line in the photo against the horizon at the place (AWS Terrain Tiles)."""
        sk = self._skyline
        p = self.progress
        p(f"skyline:{rank}", "run", f"location {rank}: ridge line against the terrain horizon")
        try:
            def fit():
                grid, m, px, py = skyline.heights(self.net, c.lat, c.lon)
                prof = skyline.horizon(grid, m, px, py)
                ft_ = skyline.match(sk[0], sk[1], prof, skyline.fovs_from(self._focal35))
                if ft_.strong:  # where around the place the ridge line fits best
                    at = skyline.locate(sk[0], sk[1], grid, m, px, py, ft_, c.radius_m or 1500.0)
                    if at is not None:
                        lat, lon = camera._back(c.lat, c.lon, at[0], at[1])
                        moved[:] = [{"lat": lat, "lon": lon, "radius_m": round(at[3]), "r_there": round(at[2], 3)}]
                        prof = skyline.horizon(grid, m, px + at[0] / m, py - at[1] / m)
                        ft_ = skyline.match(sk[0], sk[1], prof, (ft_.fov,), (ft_.roll,))
                curves[:] = [{**skyline.curves(sk[0], sk[1], prof, ft_.heading, ft_.fov),
                              "overlay": skyline.overlay(sk[0], sk[1], prof, ft_.heading, ft_.fov, ft_.roll)}] if ft_ is not None else []
                return ft_

            curves: list = []
            moved: list = []

            ft = self._timed(f"skyline:{rank}", "check", fit, default=None, service="AWS Terrain Tiles")
        except OfflineMiss:
            ft = None
        except Exception as exc:  # noqa: BLE001 - the source is named; the other checks stand
            ft = None
            note = S.SOURCE_FAILED.format(service="AWS Terrain Tiles") + f" ({type(exc).__name__})"
            if note not in r.notes:
                r.notes.append(note)
        if ft is None:
            p(f"skyline:{rank}", "error", "no terrain data")
            return
        clue = "ridge line on the horizon"
        if ft.strong:
            at = moved[0] if moved else {}
            where = f" from {at['lat']:.5f}, {at['lon']:.5f} ±{at['radius_m']} m" if at else ""
            roll = f", roll {ft.roll:+.0f}°" if ft.roll else ""
            r.evidence.append(Evidence(clue=clue, source="AWS Terrain Tiles",
                                       check=f"the horizon fits{where}, looking {ft.heading:.0f}° (correlation {ft.r:.2f}, field of view {ft.fov:.0f}°{roll})",
                                       result=MATCH, candidates=[rank], engine="skyline",
                                       detail={"heading": ft.heading, "r": round(ft.r, 3), "fov": round(ft.fov, 1), "roll": ft.roll,
                                               **({"camera": at} if at else {}), **(curves[0] if curves else {})}))
            c.checks["skyline"] = MATCH
        else:
            r.evidence.append(Evidence(clue=clue, source="AWS Terrain Tiles",
                                       check=f"no clear fit (best correlation {ft.r:.2f})", result=NOT_FOUND, candidates=[rank], engine="skyline",
                                       detail={"r": round(ft.r, 3), "heading": ft.heading, "fov": round(ft.fov, 1), **(curves[0] if curves else {})}))
        p(f"skyline:{rank}", "done", "the horizon fits" if ft.strong else "no clear fit")

    def _region_search(self, cands: list[Candidate], feats, f: fuse.Fused, r: Result, opts: Options) -> list[Candidate]:
        """Camera points across the region, scored by the clue features in view; the best become possible places."""
        p = self.progress
        flt = search.Filters.from_dict(opts.search)
        where = search.region(cands, flt)
        if where is None:
            return []
        lat, lon, radius, source = where
        p("search", "run", f"region {radius / 1000:.0f} km {source}")
        sky = self._skyline
        s = search.settings()
        ms = self._measures(f)
        fov = camera.fov_of(self._focal35)
        w_geo = float(camera.SETTINGS["search"]["w_geometry"])
        by_key = {ft.key: next((ms[i] for i in ft.clues if i in ms), None) for ft in feats}

        def detail(plat: float, plon: float, hits: dict) -> dict:
            out = {"bits": 0.0}
            sights = [self._sight(by_key[k], h[0], h[1], k, k) for k, h in hits.items() if by_key.get(k) is not None]
            fit = camera.fit_at(plat, plon, sights, fov) if len(sights) >= 2 else None
            if fit is not None:  # the objects sit at the bearings the photo shows them at
                rms, head = fit
                good = max(0.0, 1.0 - rms / camera.MAX_RMS_DEG)
                for sg in sights:  # a ruler distance that does not fit lowers it
                    if sg.dist_m:
                        d = haversine(plat, plon, sg.lat, sg.lon)
                        good *= math.exp(-0.5 * ((d - sg.dist_m) / (sg.dist_m * sg.dist_sigma)) ** 2)
                out["bits"] += w_geo * good
                out["bearings"] = {"rms_deg": round(rms, 2), "heading": round(head, 1), "lines": len(sights)}
            for o in nature.check_all(self.net, f.clues, plat, plon):
                if o.result in (MATCH, CONFLICT):
                    out["bits"] += float(s["score"]["w_nature"]) * (1 if o.result == MATCH else -1)
                    out.setdefault("nature", []).append([o.clue, o.result])
            if sky is not None:
                grid, m, px, py = skyline.heights(self.net, plat, plon)
                ft = skyline.match(sky[0], sky[1], skyline.horizon(grid, m, px, py), skyline.fovs_from(self._focal35))
                out["horizon_r"] = round(ft.r, 3)
                out["bits"] += float(s["score"]["w_skyline"]) * max(0.0, ft.r)
            return out

        res = search.run(self.net, feats, lat, lon, radius, source, flt, cancelled=lambda: self._cancelled, detail=detail)
        r.search = res.to_dict()
        for st in res.stages:
            r.log.append(f"region search, {st.name}: {st.n_in} in, {st.n_out} out, {st.seconds:.1f} s ({st.note})")
        if res.stopped:
            r.log.append(f"region search ended: {res.stopped}")
        new = []
        for i, pt in enumerate(res.points, start=1):
            if search.near_any(pt.lat, pt.lon, cands + new, float(s["sample"]["dedupe_m"])):
                continue
            pl = None
            try:
                pl = geocode.reverse(self.net, pt.lat, pt.lon)
            except Exception:  # noqa: BLE001 - the point keeps a plain name
                pl = None
            name = (geocode.short_name(pl) if pl else "") or f"region search point {i}"
            c = Candidate(name=name, lat=pt.lat, lon=pt.lon, country=pl.country if pl else "", radius_m=float(res.filters["view_m"]),
                          display_name=pl.display_name if pl else name, city=pl.city if pl else "", found_by="region search")
            new.append(c)
            r.evidence.append(Evidence(
                clue=f"{len(pt.hits)} clue features in view", source="region search",
                check=f"{pt.bits:.1f} bits: " + ", ".join(f"{res.rarity[k]['label']} {v[3]} m" for k, v in pt.hits.items()),
                result=INFO, engine="search", detail={"lat": pt.lat, "lon": pt.lon, "bits": pt.bits, "hits": pt.hits, **pt.detail}))
        p("search", "done" if not res.stopped or res.points else "error",
          f"{len(new)} new places from {sum(st.n_out for st in res.stages[:1])} map objects" if res.stages else res.stopped)
        return new

    def _skyline_scan(self, cands: list[Candidate], r: Result, opts: Options) -> list[Candidate]:
        """The ridge line fitted at camera points across the region; a clearly best fit becomes a possible place."""
        flt = search.Filters.from_dict(opts.search)
        where = search.region(cands, flt)
        if where is None:
            return []
        lat, lon, radius, source = where
        st = search.settings()["skyline"]
        self.progress("skyline scan", "run", f"ridge line at points within {min(radius, st['max_radius_km'] * 1000) / 1000:.0f} km {source}")
        try:
            fits, stats = skyline.scan(self.net, self._skyline[0], self._skyline[1], lat, lon, radius, skyline.fovs_from(self._focal35), st,
                                       cancelled=lambda: self._cancelled)
        except OfflineMiss:
            self.progress("skyline scan", "error", "terrain tiles not in the cache")
            return []
        except Exception as exc:  # noqa: BLE001 - the source is named, the other checks stand
            r.notes.append(S.SOURCE_FAILED.format(service="AWS Terrain Tiles") + f" ({type(exc).__name__})")
            self.progress("skyline scan", "error", "no terrain data")
            return []
        r.log.append(f"skyline scan: {stats['points']} points {stats['step_m']:.0f} m apart within {stats['radius_m'] / 1000:.0f} km, "
                     f"{stats['tiles']} terrain tiles, {stats['seconds']} s")
        r.search.setdefault("skyline", {}).update({**stats, "fits": [vars(x) for x in fits]})
        new: list[Candidate] = []
        unique = bool(fits) and fits[0].strong and (len(fits) < 2 or fits[0].r - fits[1].r >= float(st["unique_gap"]))
        for i, ft in enumerate(fits, start=1):
            r.evidence.append(Evidence(
                clue="ridge line on the horizon", source="AWS Terrain Tiles",
                check=f"scan fit {i}: {ft.lat:.5f}, {ft.lon:.5f}, looking {ft.heading:.0f}°, correlation {ft.r:.2f}"
                + (f", roll {ft.roll:+.0f}°" if ft.roll else ""),
                result=INFO, engine="skyline scan", detail={**vars(ft), "rank_in_scan": i}))
        if unique and not search.near_any(fits[0].lat, fits[0].lon, cands, float(st["dedupe_m"])):
            ft = fits[0]
            pl = None
            with contextlib.suppress(Exception):
                pl = geocode.reverse(self.net, ft.lat, ft.lon)
            name = (geocode.short_name(pl) if pl else "") or "skyline scan point"
            new.append(Candidate(name=name, lat=ft.lat, lon=ft.lon, country=pl.country if pl else "", radius_m=float(st["step_m"]),
                                 display_name=pl.display_name if pl else name, city=pl.city if pl else "", found_by="skyline scan"))
        self.progress("skyline scan", "done", f"{len(fits)} fits, best {fits[0].r:.2f}" + ("" if unique else ", none stands out") if fits else "no fit")
        return new

    def _measures(self, f: fuse.Fused) -> dict[int, geometry.Measure]:
        """Bearing and ruler distance per boxed clue, by clue index."""
        if self._img is None:
            return {}
        w, h = self._img.size
        return {m.clue: m for m in geometry.measures(f.clues, w, h, camera.fov_of(self._focal35))}

    def _sight(self, m: geometry.Measure, lat: float, lon: float, name: str, clue: str, alts=None) -> camera.Sight:
        return camera.Sight(lat, lon, m.x, m.half_w, name, clue, alts=list(alts or []), dist_m=m.dist_m, dist_sigma=m.dist_sigma or 0.3)

    def _camera(self, rank: int, c: Candidate, f: fuse.Fused, r: Result, radius: float) -> None:
        """Where the camera stood and which way it faced, from sight lines to features found on the map.

        Named features have one position. Generic ones (lamps, poles) have many: the solver takes the
        instance that fits each line best, and needs more lines when none is named. Rulers add distances.
        A fix moves the pin to the camera and shrinks the radius when it is tighter than the place's own.
        """
        ms = self._measures(f)
        sights: list[camera.Sight] = []
        used_clues: set[int] = set()
        for e in r.evidence:
            d = e.detail or {}
            if rank not in e.candidates or e.result != MATCH or d.get("lat") is None:
                continue
            unique = (e.engine == "overpass" and str(d.get("feature", "")).startswith("name:")) or e.engine == "overture"
            if not unique:
                continue
            m = next((ms[i] for i in d.get("clues") or [] if i in ms), None)
            if m is not None:
                sights.append(self._sight(m, d["lat"], d["lon"], d.get("name") or e.clue, e.clue))
                used_clues.add(m.clue)
        found = self._found.get(rank) or {}
        for key, hits in found.items():  # generic features: every mapped instance is a possible match
            if key.startswith("name:") or len(hits) < 2:
                continue
            ft = next((x for x in self._feats if x.key == key), None)
            m = next((ms[i] for i in (ft.clues if ft else []) if i in ms and i not in used_clues), None)
            if m is None:
                continue
            sights.append(self._sight(m, hits[0][0], hits[0][1], ft.label, ft.label, alts=[(h[0], h[1]) for h in hits]))
            used_clues.add(m.clue)
        sky = next(((e.detail or {}).get("heading") for e in r.evidence
                    if e.engine == "skyline" and e.result == MATCH and rank in e.candidates), None)
        if not camera.enough(sights, sky):
            return
        fov = camera.fov_of(self._focal35)
        fix = camera.solve(sights, c.lat, c.lon, max(radius, 300.0), fov, sky)
        if fix is None:
            return
        assumed = sorted({ms[m.clue].assumed for m in ms.values() if m.clue in used_clues and ms[m.clue].dist_m and ms[m.clue].assumed})
        if not fov:
            assumed.insert(0, f"field of view fitted at {fix.fov:.0f}°: the file gives no focal length")
        n_generic = sum(1 for s in fix.used if s.generic)
        what = f"sight lines to {fix.lines} map features" + (f", {n_generic} of them generic" if n_generic else "") + (" and the skyline" if fix.with_heading else "")
        r.evidence.append(Evidence(
            clue=what, source="geometry",
            check=f"camera at {fix.lat:.5f}, {fix.lon:.5f} ±{fix.radius_m:.0f} m, facing {fix.heading:.0f}° (angle error {fix.rms_deg:.1f}°)"
            + (f"; assumed: {'; '.join(assumed)}" if assumed else ""),
            result=MATCH, candidates=[rank], engine="camera",
            detail={"lat": fix.lat, "lon": fix.lon, "radius_m": round(fix.radius_m), "heading": round(fix.heading, 1), "fov": round(fix.fov, 1),
                    "rms_deg": round(fix.rms_deg, 2), "lines": fix.lines, "generic": n_generic, "assumed": assumed,
                    "points": [s.name for s in fix.used], "chosen": [list(x) for x in fix.chosen]}))
        c.checks["camera"] = MATCH
        if fix.radius_m < (c.radius_m or float("inf")):
            c.lat, c.lon, c.radius_m = fix.lat, fix.lon, fix.radius_m
        self.progress(f"overpass:{rank}", "done", f"camera fixed ±{fix.radius_m:.0f} m, facing {fix.heading:.0f}°")

    def _overture(self, rank: int, c: Candidate, names, r: Result, radius: float) -> None:
        """Names read in the photo, looked up among Overture Maps places around the location.
        A name OpenStreetMap lacks but Overture has counts like a map name."""
        p = self.progress
        p(f"overture:{rank}", "run", f"location {rank}: {len(names)} names in Overture Maps places")
        try:
            rows = self._timed(f"overture:{rank}", "check", lambda: overture.places(self.net, c.lat, c.lon, radius),
                               default=None, service="Overture Maps")
        except OfflineMiss:
            rows = None
        except Exception as exc:  # noqa: BLE001 - a failed source is reported, the other checks stand
            rows = None
            r.notes.append(S.SOURCE_FAILED.format(service="Overture Maps") + f" ({type(exc).__name__})")
        if rows is None:
            p(f"overture:{rank}", "error", "Overture Maps did not answer")
            return
        hits = overture.find_names(rows, [ft.text or ft.label for ft in names], c.lat, c.lon)
        osm_found = {e.clue for e in r.evidence if e.engine == "overpass" and e.result == MATCH and rank in e.candidates}
        new = 0
        for ft in names:
            h = hits.get(ft.text or ft.label)
            if h:
                r.evidence.append(Evidence(
                    clue=ft.label, source="Overture Maps", check=f"{h['name']}" + (f" ({h['category'].replace('_', ' ')})" if h["category"] else "")
                    + f" at {h['distance_m']} m", result=MATCH, candidates=[rank], engine="overture",
                    detail={"feature": ft.key, "clues": ft.clues, "lat": h["lat"], "lon": h["lon"], "name": h["name"],
                            "distance_m": h["distance_m"], "licence": h["licence"]}))
                if ft.label not in osm_found:
                    new += 1
                    c.strength = round(c.strength + ft.specificity, 2)
                    c.checks["named_feature"] = MATCH
            else:
                r.evidence.append(Evidence(clue=ft.label, source="Overture Maps", check=f"no place with this name within {fmt_radius(radius)}",
                                           result=NOT_FOUND, candidates=[rank], engine="overture", detail={"feature": ft.key, "clues": ft.clues}))
        if new:
            c.checks["osm_score"] = f"{min(1.0, c.strength / MAP_FULL):.3f}"
        p(f"overture:{rank}", "done", f"{len(hits)} of {len(names)} names found")

    def _street_match(self, rank: int, c: Candidate, r: Result, img, radius: float) -> None:
        """Street-level photos around the place (Commons, Panoramax, KartaView, Mapillary with a token),
        ranked by image similarity, the best confirmed by matching keypoints."""
        names = ", ".join(streetlevel.sources(self.cfg))
        self.progress(f"visual:{rank}", "run", f"location {rank}: street-level photos within {fmt_radius(radius)} ({names})")

        def compare():
            return streetlevel.area(self.net, self.cfg, img, c.lat, c.lon, radius, exclude=self.cfg.exclude_files, clip=self.cfg.vision)

        with self._vision:
            best, n, failed = self._timed(f"visual:{rank}", "photo", compare, default=(None, 0, []), service="street-level photos")
        for name in failed:
            note = S.SOURCE_FAILED.format(service=name)
            if note not in r.notes:
                r.notes.append(note)
        clue = "street-level photos of the place"
        if best is not None and best.strong:
            ph = best.photo
            how = (f"similarity {best.clip:.2f}, " if best.clip is not None else "") + f"{best.inliers} matching points"
            r.evidence.append(Evidence(
                clue=clue, source=ph.source, check=f"{ph.title}, {round(ph.distance_m)} m from the pin ({how})",
                result=MATCH, candidates=[rank], engine="visual",
                detail={"url": ph.page, "thumb": ph.thumb, "lat": ph.lat, "lon": ph.lon, "name": ph.title,
                        "distance_m": round(ph.distance_m), "inliers": best.inliers, "clip": best.clip, "licence": ph.licence,
                        "pairs": best.pairs}))
            c.checks["visual"] = MATCH
            self.progress(f"visual:{rank}", "done", f"a close match on {ph.source}")
            return
        if n:
            r.evidence.append(Evidence(clue=clue, source=names, check=f"none of {n} photos is a close match",
                                       result=NOT_FOUND, candidates=[rank], engine="visual"))
        else:
            r.evidence.append(Evidence(clue=clue, source=names, check="no street-level photos within " + fmt_radius(radius),
                                       result=CANT_CHECK, candidates=[rank], engine="visual"))
        self.progress(f"visual:{rank}", "done", f"no close match in {n} photos" if n else "no photos here")

    def _verify_all(self, cands: list[Candidate], feats, f: fuse.Fused, r: Result, local_dt, offset) -> None:
        """Check every possible place, several at a time. Each place writes to its own sheet;
        the sheets are joined in rank order, so the result does not depend on which finished first."""
        import copy
        from concurrent.futures import ThreadPoolExecutor

        sheets = []
        for _ in cands:
            sheet = copy.copy(r)
            sheet.evidence, sheet.notes, sheet.log = [], [], []
            sheets.append(sheet)

        def one(i: int) -> None:
            self._verify(i + 1, cands[i], feats, f, sheets[i], local_dt, offset)
            if self.on_place:
                self.on_place(cands[i], list(sheets[i].evidence))

        if len(cands) <= 1:
            for i in range(len(cands)):
                one(i)
        else:
            with ThreadPoolExecutor(max_workers=min(PLACES_AT_ONCE, len(cands))) as pool:
                list(pool.map(one, range(len(cands))))
        for sheet in sheets:
            r.evidence += sheet.evidence
            r.notes += [n for n in sheet.notes if n not in r.notes]
            r.log += sheet.log

    def _verify(self, rank: int, c: Candidate, feats, f: fuse.Fused, r: Result, local_dt, offset) -> None:
        p = self.progress
        if c.checks.get("broad"):  # a whole region: no point to check
            return
        if c.landmark:
            self._landmark_checks(rank, c, r, self._img)
        radius = GPS_RADIUS_M * 10 if c.from_gps else (c.radius_m or 1500.0)
        if c.checks.get("visual") != MATCH and self._img is not None and not self._fixtures:
            self._street_match(rank, c, r, self._img, radius)
        if feats:
            p(f"overpass:{rank}", "run", f"{len(feats)} features within {radius:.0f} m")
            chk = self._timed(f"overpass:{rank}", "check", lambda: overpass.check(self.net, feats, c.lat, c.lon, radius), service="OpenStreetMap (Overpass)")
            if chk is None:
                chk = overpass.CandidateCheck(radius_m=radius, error="timed out")
            c.radius_m = radius
            if chk.error:
                r.notes.append(f"The map check for location {rank} could not run ({chk.error}). Try again later.")
                c.checks["overpass"] = SKIP
            else:
                # a name the candidate was geocoded from is found there by construction: shown, not counted
                own = {ft.key for ft in feats if _same_name(ft, c.query)}
                if c.landmark:  # a feature whose only hits are the named place itself adds nothing to it
                    lab = c.landmark["label"]
                    own |= {ft.key for ft in feats if chk.found.get(ft.key) and all(
                        haversine(h[0], h[1], c.lat, c.lon) <= ENTITY_NEAR_M or text.similar(h[2], lab) >= landmark.NAME_MATCH
                        for h in chk.found[ft.key])}
                other = self._not_the_place(feats, chk.found, f)
                passed = [ft for ft in feats if chk.found.get(ft.key) and ft.key not in own and ft.key not in other]
                c.checks["overpass"] = f"{len(passed)}/{len(feats)}"
                if any(ft.key.startswith("name:") for ft in passed):
                    c.checks["named_feature"] = MATCH
                c.strength = overpass.strength(passed)  # generic features capped, never enough alone
                # matches only: a feature missing from the map does not lower the score
                c.checks["osm_score"] = f"{min(1.0, c.strength / MAP_FULL):.3f}"
                c.anchor = chk.anchor
                self._found[rank] = chk.found
                c.checks["spread_m"] = "" if chk.spread_m is None else f"{chk.spread_m:.0f}"
                for ft in feats:
                    hits = chk.found.get(ft.key, [])
                    near, where = "", {}
                    if hits:
                        named = next((h for h in hits if h[2]), hits[0])
                        dist = haversine(c.lat, c.lon, named[0], named[1])
                        near = f"{named[2] or ft.label} at {dist:.0f} m"
                        where = {"lat": named[0], "lon": named[1], "name": named[2] or ft.label, "distance_m": round(dist)}
                    if ft.key in other:  # the same type of feature, but not the named place the clue shows
                        r.evidence.append(Evidence(
                            clue=ft.label, source="overpass", check=f"nearby {ft.label} ({near}), not {other[ft.key]}" if near else f"not {other[ft.key]}",
                            result=NOT_FOUND, candidates=[rank], engine="overpass", cached=chk.cached,
                            detail={"feature": ft.key, "near": near, "clues": ft.clues}))
                        continue
                    if ft.key in own:
                        r.evidence.append(Evidence(
                            clue=ft.label, source="overpass", check="this is the place itself, so it adds nothing",
                            result=INFO, candidates=[rank], engine="overpass", cached=chk.cached,
                            detail={"feature": ft.key, "near": near, "clues": ft.clues, **where}))
                        continue
                    r.evidence.append(Evidence(
                        clue=ft.label, source="overpass", check=near if hits else f"not on the map within {radius:.0f} m",
                        result=MATCH if hits else NOT_FOUND, candidates=[rank], engine="overpass", cached=chk.cached,
                        detail={"feature": ft.key, "count": len(hits), "specificity": ft.specificity, "near": near, "clues": ft.clues, **where},
                    ))
                missing = [ev for ev in r.evidence if ev.engine == "overpass" and ev.result == NOT_FOUND and rank in ev.candidates
                           and not (ev.detail or {}).get("near")]
                if missing and not self._fixtures:  # a thinly mapped area cannot show that a feature is absent
                    cov = overpass.coverage(self.net, c.lat, c.lon, radius)
                    if cov is not None and overpass.sparse(*cov):
                        for ev in missing:
                            ev.result = CANT_CHECK
                            ev.check = f"OpenStreetMap maps little here ({cov[0]} objects within {cov[1]:.0f} m)"
            with self._count:
                self._matched += sum(1 for ft in feats if chk.found.get(ft.key))
            p(f"overpass:{rank}", "done", f"{self._matched} matched")
        if c.country and not self._fixtures:
            self._brands(rank, c, f, r)
        if self._skyline is not None and any(k != "flat" for k in nature.attr_clues(f.clues, "relief")):
            self._skyline_check(rank, c, r)  # only when a clue reports hills or mountains: rooflines are not ridges
        names = [ft for ft in feats if ft.key.startswith("name:")] if feats else []
        if names and not self._fixtures and overture.available():
            self._overture(rank, c, names, r, radius)
        self._camera(rank, c, f, r, radius)

        # land cover, climate, terrain, water: checks that need no text
        p(f"nature:{rank}", "run", "land cover, climate, terrain, water")
        outs = self._timed(f"nature:{rank}", "check",
                           lambda: nature.check_all(self.net, f.clues, c.lat, c.lon)
                           + ([] if self._fixtures else satellite.check(self.net, f.clues, c.lat, c.lon, local_dt)),
                           default=[], service="land cover, climate, terrain and satellite data")
        decided = [o for o in outs if o.result in (MATCH, CONFLICT)]  # not found and can't check are neutral
        with self._count:
            self._land += sum(o.result == MATCH for o in decided)
        if decided:
            c.checks["nature"] = f"{sum(o.result == MATCH for o in decided)}/{len(decided)}"
        for o in outs:
            r.evidence.append(Evidence(clue=o.clue, source=o.source, check=o.check, result=o.result, candidates=[rank],
                                       engine=o.engine, cached=o.cached, detail={**o.detail, "clues": o.clue_ids}))
        p(f"nature:{rank}", "done", f"{self._land} matched")

        c.checks["map_strength"] = f"{c.strength:.3f}"
        # a named place of the right type is as strong as a rare map feature; a matching photo of it as well
        c.strength += STRONG * ((c.checks.get("landmark") == MATCH and c.checks.get("visual") != NOT_FOUND) + (c.checks.get("visual") == MATCH))

        # weather + timezone at candidate
        wday = None
        if local_dt is not None:
            p(f"weather:{rank}", "run", f"weather record for {local_dt.date()}")
            if local_dt.date() < date.today() - timedelta(days=5):
                wday = self._timed(f"weather:{rank}", "check", lambda: weather.fetch(self.net, c.lat, c.lon, local_dt.date()), service="Open-Meteo")
                if wday is None:
                    pass
                elif wday.error:
                    r.log.append(f"weather record for location {rank} unavailable: {wday.error}")
                    wday = None
            off = offset if offset is not None else (wday.offset_at(local_dt) if wday else None)
            if off is None:
                off = timedelta(hours=round(c.lon / 15))
                r.log.append(f"location {rank}: time zone estimated from longitude")
            if wday and f.weather:
                res, why = weather.compare(f.weather, wday.around(local_dt), wday.precipitation_before(local_dt))
                if res != SKIP:
                    c.checks["weather"] = res
                    r.evidence.append(Evidence(_weather_obs(f.weather), "open-meteo", why, res, candidates=[rank], engine="weather", cached=wday.cached))
            p(f"weather:{rank}", "done", _plain_outcome(c.checks.get("weather"), "weather"))
            # sun
            if f.sun.get("shadows_visible") and f.sun.get("sun_elevation_deg") is not None:
                p(f"sun:{rank}", "run", "sun position")
                aware = local_dt.replace(tzinfo=timezone(off))
                sp = sun.position(aware, c.lat, c.lon)
                est = float(f.sun["sun_elevation_deg"])
                tol = max(SUN_TOL_FLOOR, float(f.sun.get("elevation_uncertainty_deg") or 15))
                ok = sp.elevation > 0 and abs(sp.elevation - est) <= tol
                res = MATCH if ok else CONFLICT if (sp.elevation <= 0 or SUN_ESTIMATE_CAN_FAIL) else INFO
                if res != INFO:
                    c.checks["sun"] = res
                r.evidence.append(Evidence(
                    clue=f"shadows, sun est. {est:.0f}°±{tol:.0f}°", source="solar",
                    check=f"sun {sp.azimuth:.0f}° {sp.elevation:.0f}° at {aware.strftime('%Y-%m-%d %H:%M %z')}"
                          + (" (below the horizon)" if sp.elevation <= 0 else f"; {NOT_DECISIVE}" if res == INFO else ""),
                    result=res, candidates=[rank], engine="sun",
                    detail={"azimuth": round(sp.azimuth, 1), "elevation": round(sp.elevation, 1), "estimate": est, "tolerance": tol},
                ))
                exp = self._expected_sun_azimuth(f)
                if exp is not None:
                    diff = _angle_diff(sp.azimuth, exp)
                    ok_az = diff <= SHADOW_AZ_TOL
                    c.checks["sun_azimuth"] = MATCH if ok_az else CONFLICT
                    if not ok_az:
                        c.checks["sun"] = CONFLICT
                    r.evidence.append(Evidence(
                        clue=f"shadows fall {f.sun['shadow_direction_image'].replace('_', ' ')}, camera heading {self._heading:.0f}°",
                        source="solar", check=f"sun azimuth {sp.azimuth:.0f}°, expected {exp:.0f}°±{SHADOW_AZ_TOL:.0f}°",
                        result=MATCH if ok_az else CONFLICT, candidates=[rank], engine="sun",
                        detail={"azimuth": round(sp.azimuth, 1), "expected_azimuth": round(exp, 1), "tolerance_az": SHADOW_AZ_TOL,
                                "heading": round(self._heading, 1)},
                    ))
                p(f"sun:{rank}", "done", _plain_outcome(c.checks.get("sun"), "sun"))
            elif f.sun.get("shadows_visible") is False:
                aware = local_dt.replace(tzinfo=timezone(off))
                sp = sun.position(aware, c.lat, c.lon)
                if sp.elevation < -6 and (f.weather.get("sky") in ("clear", "partly_cloudy")):
                    c.checks["sun"] = CONFLICT
                    r.evidence.append(Evidence("daylight scene", "solar", f"sun {sp.elevation:.0f}° (night) at {aware.strftime('%H:%M %z')}", CONFLICT, candidates=[rank], engine="sun"))
            c.checks["utc_offset"] = _fmt_offset(off)
            stated = self._timeline.offset if self._timeline.best is not None and self._timeline.best.kind != timeline.GPS_UTC else None
            if stated is not None and wday is not None and wday.offset_at(local_dt) is not None:
                zone = wday.offset_at(local_dt)
                ok = abs((zone - stated).total_seconds()) <= 900
                r.evidence.append(Evidence(
                    f"file time zone {_fmt_offset(stated)}", "open-meteo",
                    f"local time zone here {_fmt_offset(zone)}" + ("" if ok else ": the file was not set to this place's time"),
                    MATCH if ok else CONFLICT, candidates=[rank], engine="timezone", cached=wday.cached))

    def _score(self, cands: list[Candidate], r: Result) -> None:
        top = max(r.country_scores.values(), default=0)
        for c in cands:
            kb_term = (r.country_scores.get(c.country, 0) / top) if top and c.country else 0.5
            model = c.model_confidence if not c.from_gps else 0.5
            osm = float(c.checks.get("osm_score") or 0.0)
            s = {MATCH: 1.0, CONFLICT: 0.0}.get(c.checks.get("sun", ""), 0.5)
            w = {MATCH: 1.0, CONFLICT: 0.0}.get(c.checks.get("weather", ""), 0.5)
            nat = c.checks.get("nature", "")
            n_pass, n_all = (int(x) for x in nat.split("/")) if "/" in nat else (0, 0)
            nt = n_pass / n_all if n_all else 0.5
            c.score = round(W_KB * kb_term + W_MODEL * model + W_OSM * osm + W_SUN * s + W_WEATHER * w + W_NATURE * nt, 3)

    def _verdict(self, r: Result, cands: list[Candidate], osm_attempted: bool, feats) -> None:
        declared = r.authenticity.verdict == SYNTHETIC_DECLARED and "composite" not in r.authenticity.method.lower()
        any_pass = any(v == MATCH or (isinstance(v, str) and "/" in v and not v.startswith("0/"))
                       for c in cands for v in c.checks.values())
        if declared and not any_pass:
            # a generated image with nothing real confirmed depicts no place
            r.verdict = PLACE_NOT_FOUND
            r.notes.append("The file says it was made by AI and no check confirms a real place. The places the AI model suggested are listed for reference only.")
            for c in cands:
                c.links = links(c.lat, c.lon, self._heading)
            return
        if declared:
            r.notes.append("The file says it was made by AI, but some checks match a real place. It may be an edited photo.")
        r.verdict = UNRESOLVED
        if not cands:
            r.no_checks = (f"the AI model only suggested areas too large to check ({', '.join(dict.fromkeys(self._broad))})"
                           if self._broad else "no possible place: the AI model suggested none and the file has no GPS"
                           if r.providers else "no AI model read the image")
            r.notes.append(f"No checks ran: {r.no_checks}.")
        if cands and all(c.checks.get("broad") for c in cands):
            r.no_checks = f"the AI model only suggested areas too large to check ({', '.join(dict.fromkeys(self._broad))})"
        if cands:
            best = cands[0]
            o = best.checks.get("overpass", "")
            passed = int(o.split("/")[0]) if "/" in o else 0
            spread = float(best.checks["spread_m"]) if best.checks.get("spread_m") else None
            # a check that passes equally at a candidate elsewhere does not tell them apart
            rival = next((i for i, c in enumerate(cands[1:], start=2) if best.strength > 0
                          and c.strength >= TIE_RATIO * best.strength
                          and haversine(best.lat, best.lon, c.lat, c.lon) > DEDUPE_M
                          and not levels.same_city(best, c, DEDUPE_M)), None)
            if rival:
                r.notes.append(f"Locations 1 and {rival} fit the checks equally well, so the location is not narrowed.")
            fixed = {"passed": passed, "spread_m": spread, "max_spread_m": FIXED_SPREAD_M,
                     "strength": best.strength, "min_strength": FIXED_STRENGTH}
            lv = levels.assess(cands, r.country_scores, STRONG, fixed, DEDUPE_M, rival, best.country_name)
            r.levels, r.level, r.calibrated = levels.as_dict(lv), levels.deepest(lv), levels.CALIBRATED
            r.country, r.country_name = best.country, best.country_name
            if r.level == "street":
                r.verdict, r.place, r.city = FIXED, best.name, best.city
                if best.checks.get("landmark_confirmed") == MATCH:  # the pin is the named place, the radius its size plus a viewing distance
                    r.radius_m, r.lat, r.lon = best.radius_m, best.lat, best.lon
                elif spread is not None and passed >= 3:
                    r.radius_m = max(25.0, spread)
                    r.lat, r.lon = best.anchor or (best.lat, best.lon)
                else:
                    r.radius_m = float(GPS_RADIUS_M) if best.from_gps else max(MIN_RADIUS_M, min(best.radius_m or 150.0, 150.0))
                    r.lat, r.lon = best.lat, best.lon
            elif r.level == "city":
                r.verdict, r.place, r.city = NARROWED, best.name, best.city
                if passed >= 2 and spread is not None:
                    r.radius_m = max(MIN_RADIUS_M, spread)
                    r.lat, r.lon = best.anchor or (best.lat, best.lon)
                else:
                    r.radius_m = best.radius_m
                    r.lat, r.lon = best.lat, best.lon
            elif r.level == "country":
                r.verdict, r.place, r.city = NARROWED, best.country_name or best.country, ""
            if r.verdict in (FIXED, NARROWED) and r.radius_m:
                best.radius_m = r.radius_m
            if best.from_gps:
                best.checks["gps"] = MATCH if r.level in ("street", "city") else "claim"
                if best.checks["gps"] != MATCH:
                    r.notes.append("The file has a GPS position, but the photo does not confirm it.")
        if r.verdict == UNRESOLVED:
            r.place = r.country = r.city = r.country_name = ""
        heading = self._heading
        for c in cands:
            c.links = links(c.lat, c.lon, heading)
        if r.lat is not None:
            r.links = links(r.lat, r.lon, heading)
        elif r.verdict == UNRESOLVED and cands:
            r.links = links(cands[0].lat, cands[0].lon, heading)

    def _references(self, r: Result) -> None:
        if r.verdict not in (FIXED, NARROWED) or r.lat is None:
            return
        radius = max(150.0, min(1000.0, r.radius_m or 300.0))
        try:
            near = self._timed("references", "check", lambda: commons.nearby(self.net, r.lat, r.lon, radius), default=[],
                               service="Wikimedia Commons")
            photos = [p for p in near if p.title not in self.cfg.exclude_files]
        except Exception as exc:  # noqa: BLE001 - reference only
            r.log.append(f"Wikimedia Commons reference photos unavailable: {str(exc)[:120]}")
            return
        r.references = [asdict(ph) for ph in photos]
        if photos:
            r.evidence.append(Evidence(
                f"{len(photos)} geotagged photos within {radius:.0f} m", "wikimedia commons",
                "reference views for visual comparison; not scored", INFO, candidates=[1], engine="references",
                cached=photos[0].cached,
            ))

    def _expected_sun_azimuth(self, f: fuse.Fused) -> float | None:
        d = (f.sun or {}).get("shadow_direction_image")
        if self._heading is None or d not in SHADOW_TO_SUN:
            return None
        return (self._heading + SHADOW_TO_SUN[d]) % 360

    def _time(self, r: Result, f: fuse.Fused, local_dt, offset, src: str) -> None:
        t = TimeResult()
        lat, lon = r.lat, r.lon
        if lat is None and r.candidates:
            lat, lon = r.candidates[0].lat, r.candidates[0].lon
        est = f.sun.get("sun_elevation_deg") if f.sun.get("shadows_visible") else None
        if local_dt is not None:
            t.date = local_dt.date().isoformat()
        if est is not None and local_dt is not None and lat is not None:
            off = offset
            if off is None and r.candidates:
                o = r.candidates[0].checks.get("utc_offset")
                off = parse_offset(o) if o else None
            off = off if off is not None else timedelta(hours=round(lon / 15))
            tol = max(SUN_TOL_FLOOR, float(f.sun.get("elevation_uncertainty_deg") or 15))
            wins = sun.windows(local_dt.date(), off, lat, lon, float(est), tol)
            exp = self._expected_sun_azimuth(f)
            az_note = ""
            if exp is not None and wins:
                tz = timezone(off)
                keep = [w for w in wins if _angle_diff(sun.position((w[0] + (w[1] - w[0]) / 2).replace(tzinfo=tz), lat, lon).azimuth, exp) <= SHADOW_AZ_TOL]
                if keep and len(keep) < len(wins):
                    az_note = f", shadow direction with camera heading {self._heading:.0f}° keeps {len(keep)} of {len(wins)} windows"
                    wins = keep
            elif f.sun.get("shadow_direction_image") and self._heading is None:
                az_note = ", shadow direction unused: no camera heading in EXIF"
            t.estimate_deg, t.tolerance_deg, t.date_source = float(est), tol, src
            t.utc_offset = _fmt_offset(off)
            aware = local_dt.replace(tzinfo=timezone(off))
            sp = sun.position(aware, lat, lon)
            t.sun_azimuth, t.sun_elevation = round(sp.azimuth, 1), round(sp.elevation, 1)
            if wins:
                t.windows = [(a.strftime("%H:%M"), b.strftime("%H:%M")) for a, b in wins]
                t.window_local = ", ".join(f"{a}–{b}" for a, b in t.windows) + " local"
            if self._has_time:
                # the capture time is stated: test it, elevation and (with a heading) azimuth
                ok_el = sp.elevation > 0 and abs(sp.elevation - float(est)) <= tol
                ok_az = exp is None or _angle_diff(sp.azimuth, exp) <= SHADOW_AZ_TOL
                ok = ok_el and ok_az
                hard_fail = sp.elevation <= 0 or not ok_az or (not ok_el and SUN_ESTIMATE_CAN_FAIL)
                res = MATCH if ok else CONFLICT if hard_fail else INFO
                t.verdict = {MATCH: TIME_CONSISTENT, CONFLICT: TIME_INCONSISTENT}.get(res, "")
                t.capture_local = local_dt.strftime("%H:%M")
                az = f", azimuth {sp.azimuth:.0f}° vs {exp:.0f}°±{SHADOW_AZ_TOL:.0f}°" if exp is not None else ""
                t.check = f"{src} {t.capture_local}: sun elevation {sp.elevation:.0f}° vs shadows {est:.0f}°±{tol:.0f}°{az}"
                if sp.elevation <= 0:
                    t.check += ": the sun was below the horizon"
                elif res == INFO:
                    t.check += f"; {NOT_DECISIVE}"
                t.method = f"sun at the {src} time against the shadows, NOAA solar position{az_note}"
                r.evidence.append(Evidence(
                    f"shadows, sun est. {est:.0f}°", "solar", t.check, res, engine="time",
                    detail={"elevation": round(sp.elevation, 1), "azimuth": round(sp.azimuth, 1), "estimate": est,
                            "tolerance": tol, "expected_azimuth": exp, "fits": t.window_local}))
            elif wins:
                t.verdict = TIME_BOUND
                t.method = f"sun elevation {est:.0f}°±{tol:.0f}° from shadows, date from {src}, NOAA solar position{az_note}"
                r.evidence.append(Evidence(f"shadows, sun est. {est:.0f}°", "solar", f"elevation matches {t.window_local} on {t.date}", INFO, engine="time"))
        elif local_dt is not None:
            t.date_source = src
            t.method = f"{src} timestamp only; no measurable shadow"
        tl = self._timeline
        if tl.best is not None:
            t.taken, t.taken_source = tl.best.text(), tl.best.field
            t.date = t.date or tl.best.local.date().isoformat()
        t.stamps = [{"kind": s.kind, "field": s.field, "text": s.text()} for s in tl.stamps]
        bad = [e for e in tl.checks if e.result == CONFLICT]
        good = [e for e in tl.checks if e.result == MATCH]
        if bad:
            t.file_check = f"{len(bad)} of {len(bad) + len(good)} date checks in the file do not agree"
        elif good:
            t.file_check = f"{len(tl.stamps)} dates in the file agree"
        elif tl.stamps:
            t.file_check = f"{len(tl.stamps)} date{'s' if len(tl.stamps) != 1 else ''} in the file, nothing to compare"
        if bad:
            t.verdict = TIME_INCONSISTENT
            t.check = "; ".join(f"{e.clue}: {e.check}" for e in bad) + (f"; {t.check}" if t.check else "")
        r.time = t

    def _claim(self, r: Result, md, f: fuse.Fused, feats, opts: Options) -> ClaimResult:
        cr = ClaimResult(place=opts.claim_place, date=opts.claim_date)
        place = self._geocode(opts.claim_place) if opts.claim_place else None
        if place is None:
            cr.reasons.append("claimed place not found by geocoder")
            return cr
        cr.lat, cr.lon = place.lat, place.lon
        passes, fails = 0, 0
        ev: list[Evidence] = []
        # knowledge base
        if r.country_scores:
            top_cc, top_v = next(iter(r.country_scores.items()))
            claim_v = r.country_scores.get(place.country, 0.0)
            if top_v >= 0.5 and claim_v < 0.05 and place.country != top_cc:
                fails += 1
                ev.append(Evidence(f"claim country {place.country}", "knowledge base", f"{place.country} {claim_v:.2f} vs {top_cc} {top_v:.2f}", CONFLICT, engine="claim"))
            elif claim_v >= 0.3:
                passes += 1
                ev.append(Evidence(f"claim country {place.country}", "knowledge base", f"{place.country} {claim_v:.2f}", MATCH, engine="claim"))
        # EXIF GPS and date
        if md.lat is not None:
            d = haversine(md.lat, md.lon, place.lat, place.lon)
            ok = d <= max(5000, place.extent_m() / 2)
            passes, fails = passes + ok, fails + (not ok)
            ev.append(Evidence("EXIF GPS", "exif", f"{d / 1000:.1f} km from claimed place", MATCH if ok else CONFLICT, engine="claim"))
        cdt, has_time = parse_claim_date(opts.claim_date)
        exif_dt = parse_exif_time(md.captured)
        if cdt and exif_dt:
            days = abs((exif_dt.date() - cdt.date()).days)
            ok = days <= 1
            passes, fails = passes + ok, fails + (not ok)
            ev.append(Evidence(f"EXIF date {exif_dt.date()}", "exif", f"claimed {cdt.date()}, {days} days apart", MATCH if ok else CONFLICT, engine="claim"))
        # overpass at claimed place
        if feats:
            radius = min(2000.0, max(500.0, place.extent_m() / 2))
            chk = overpass.check(self.net, feats, place.lat, place.lon, radius)
            if chk.error:
                r.notes.append(f"The map check at the claimed place could not run ({chk.error}). Try again later.")
            else:
                got = [ft for ft in feats if chk.found.get(ft.key)]
                for ft in feats:
                    hit = bool(chk.found.get(ft.key))
                    ev.append(Evidence(ft.label, "overpass", ("mapped" if hit else "not on the map") + f" within {radius:.0f} m of the claimed place",
                                       MATCH if hit else NOT_FOUND, engine="claim", cached=chk.cached))
                if len(got) >= max(1, math.ceil(len(feats) / 2)):
                    passes += 1
        # sun and weather at claimed place and time
        if cdt and has_time:
            wday = weather.fetch(self.net, place.lat, place.lon, cdt.date()) if cdt.date() < date.today() - timedelta(days=5) else None
            off = (wday.offset_at(cdt) if wday and not wday.error else None) or timedelta(hours=round(place.lon / 15))
            aware = cdt.replace(tzinfo=timezone(off))
            sp = sun.position(aware, place.lat, place.lon)
            if f.sun.get("shadows_visible") and f.sun.get("sun_elevation_deg") is not None:
                est = float(f.sun["sun_elevation_deg"])
                tol = max(SUN_TOL_FLOOR, float(f.sun.get("elevation_uncertainty_deg") or 15))
                ok = sp.elevation > 0 and abs(sp.elevation - est) <= tol
                res = MATCH if ok else CONFLICT if (sp.elevation <= 0 or SUN_ESTIMATE_CAN_FAIL) else INFO
                passes, fails = passes + (res == MATCH), fails + (res == CONFLICT)
                ev.append(Evidence(f"shadows, sun est. {est:.0f}°±{tol:.0f}°", "solar", f"claimed time: sun {sp.azimuth:.0f}° {sp.elevation:.0f}°"
                                   + (f"; {NOT_DECISIVE}" if res == INFO else ""), res, engine="claim"))
            if wday and not wday.error and f.weather:
                res, why = weather.compare(f.weather, wday.around(cdt), wday.precipitation_before(cdt))
                if res != SKIP:
                    passes, fails = passes + (res == MATCH), fails + (res == CONFLICT)
                    ev.append(Evidence(_weather_obs(f.weather), "open-meteo", f"claimed time: {why}", res, engine="claim", cached=wday.cached))
        r.evidence += ev
        cr.reasons = [f"{e.clue}: {e.check}" for e in ev if e.result == CONFLICT]
        if fails:
            cr.verdict = INCONSISTENT
        elif passes >= 2:
            cr.verdict = CONSISTENT
        else:
            cr.verdict = UNVERIFIABLE
        return cr


def _clue_text(c) -> str:
    if c.kind == "text" and c.value:
        lang = f" {c.language}" if c.language else ""
        return f'"{c.value}"{lang}: {c.label}' if c.label.lower() not in c.value.lower() else f'"{c.value}"{lang}'
    return c.label


def _weather_obs(w: dict) -> str:
    """What the image shows, as the model reported it. The recorded side comes from the data."""
    parts = [str(w[k]).replace("_", " ") for k in ("sky", "ground") if w.get(k) and w.get(k) != "unknown"]
    if w.get("precipitation") is True:
        parts.append("falling precipitation")
    return "image: " + (", ".join(parts) or "weather")


def _same_name(ft, query: str) -> bool:
    """Whether a name feature repeats the name the candidate was geocoded from."""
    if not ft.key.startswith("name:") or not query:
        return False
    head = query.split(",")[0]
    if text.fold(ft.text) and (text.fold(ft.text) in text.fold(head) or text.fold(head) in text.fold(ft.text)):
        return True
    return bool(ft.tokens) and all(t in head.casefold() for t in ft.tokens)


def _angle_diff(a: float, b: float) -> float:
    return abs((a - b + 180) % 360 - 180)


def _fmt_offset(off: timedelta) -> str:
    total = int(off.total_seconds() // 60)
    sign = "+" if total >= 0 else "-"
    total = abs(total)
    return f"{sign}{total // 60:02d}:{total % 60:02d}"


def run_path(arg: str, cfg: Config, net: Net, opts: Options, progress: Progress | None = None, provider_names=None) -> Result:
    res = inputs.resolve(arg, net)
    eng = Engine(cfg, net, progress, provider_names)
    return eng.run(res.path, res.info, opts)
