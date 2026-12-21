"""Which models each provider offers, which of them read images, and which reads best.

Nothing is fixed in code. A provider's models come from its model-list API, filtered by the fields
data/providers.toml names. Every model left is sent one test image drawn here at random and asked for a
one-line description in a trivial JSON schema. It passes when it returns valid JSON with a non-empty
description; what it says is not judged. Passing models are ranked by speed and cached for a week.
A failure is never cached: it is tried again on the next run, and its exact reason is reported.
A model the analyst sets in the config or with --model is used as it is, untested.
"""

from __future__ import annotations

import hashlib
import json
import random
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from geosint import config, refdata

PROBE_MAX = 12  # models tested per provider, at most
PROBE_ENOUGH = 3  # stop testing once this many models pass
PROBE_AT_ONCE = 2  # tests in flight per provider
PASS_SCORE = 1.0  # a pass scores 1, a failure 0
KEEP_DAYS = 7
COLOURS = {"red": (220, 30, 30), "green": (20, 160, 60), "blue": (30, 70, 220), "yellow": (240, 200, 0), "black": (0, 0, 0)}
CORNERS = ("top-left", "top-right", "bottom-left", "bottom-right")
VOWELS, CONSONANTS = "AEIOU", "BDFGKLMNPRSTVZ"

PROBE_PROMPT = 'Return one JSON object and nothing else: {"description": "what the image shows, in one sentence"}'


@dataclass
class Provider:
    id: str
    label: str
    api: str
    env: list[str]
    cost: str
    signup: str
    adds: str
    terms: str
    trains: bool | None = None
    grounding: str = ""
    chat: str = ""
    models: str = ""
    list_key: str = "data"
    id_field: str = "id"
    strip: str = ""
    require: dict[str, Any] = field(default_factory=dict)
    sort: list[str] = field(default_factory=list)
    image_url_string: bool = False

    @property
    def private(self) -> bool:
        """Kept in sensitive mode: the terms say inputs are not used for training, or the model is local."""
        return self.trains is False


def all_providers() -> list[Provider]:
    return [Provider(**p) for p in refdata.load("providers.toml")["provider"]]


def get(pid: str) -> Provider | None:
    return next((p for p in all_providers() if p.id == pid), None)


def ids() -> list[str]:
    return [p.id for p in all_providers()]


def label(pid: str) -> str:
    p = get(pid)
    return p.label if p else pid


# ------------------------------------------------------------------ model list
def _field(d: Any, path: str) -> Any:
    for part in path.split("."):
        if not isinstance(d, dict):
            return None
        d = d.get(part)
    return d


def _meets(m: dict, require: dict[str, Any]) -> bool:
    for path, want in require.items():
        got = _field(m, path)
        if isinstance(want, str) and want.startswith("[") and want.endswith("]"):
            if not isinstance(got, list) or want[1:-1] not in got:
                return False
        elif isinstance(want, str) and want.replace(".", "", 1).isdigit():
            try:
                if float(got) != float(want):
                    return False
            except (TypeError, ValueError):
                return False
        elif got != want:
            return False
    return True


def _num(v: Any) -> float:
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        try:
            from datetime import datetime

            return datetime.fromisoformat(v.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return 0.0
    return 0.0


def listed(p: Provider, raw: dict) -> list[str]:
    """Model ids from a model-list response that meet the provider's requirements, in test order."""
    items = raw.get(p.list_key) if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        return []
    keep = [m for m in items if isinstance(m, dict) and m.get(p.id_field) and m.get("active", True) is not False and _meets(m, p.require)]
    keep.sort(key=lambda m: tuple(-_num(m.get(k)) for k in p.sort))
    out = []
    for m in keep:
        mid = str(m[p.id_field])
        mid = mid[len(p.strip):] if p.strip and mid.startswith(p.strip) else mid
        if mid not in out:
            out.append(mid)
    return out


def discover(p: Provider, cfg: config.Config, net) -> list[str]:
    """Models the provider lists for this key that may read images, before the test."""
    from geosint.clues import providers

    if p.api == "ollama":
        return providers.ollama_vision(cfg)
    e = net.request("GET", p.models, headers=providers.auth(p, cfg), engine=f"models:{p.id}", cacheable=False)
    if e.get("status") != 200:
        raise RuntimeError(f"{p.label} model list: HTTP {e.get('status')}")
    return listed(p, e.get("json") or {})


# ------------------------------------------------------------------ the test
def probe_image(rng: random.Random) -> Image.Image:
    """A test image drawn at random: a random word and a disc of one colour in one corner."""
    word = "".join(rng.choice(CONSONANTS if i % 2 == 0 else VOWELS) for i in range(6))
    colour = rng.choice(sorted(COLOURS))
    corner = rng.choice(CORNERS)
    img = Image.new("RGB", (640, 480), (235, 235, 228))
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.load_default(size=96)
    except TypeError:  # pragma: no cover - Pillow without FreeType
        font = ImageFont.load_default()
    box = d.textbbox((0, 0), word, font=font)
    d.text(((640 - (box[2] - box[0])) / 2, (480 - (box[3] - box[1])) / 2 - box[1]), word, fill=(10, 10, 10), font=font)
    x = 20 if corner.endswith("left") else 640 - 120
    y = 20 if corner.startswith("top") else 480 - 120
    d.ellipse((x, y, x + 100, y + 100), fill=COLOURS[colour])
    return img


def judge(answer: Any) -> str:
    """'' when the answer is valid JSON with a non-empty description, else why not. The content is not judged."""
    if not isinstance(answer, dict):
        return "invalid JSON: not an object"
    desc = answer.get("description")
    if not isinstance(desc, str) or not desc.strip():
        return "invalid JSON: no description (keys: " + (", ".join(list(answer)[:6]) or "none") + ")"
    return ""


@dataclass
class Ranked:
    model: str
    score: float
    ms: int
    error: str = ""


def test(p: Provider, model: str, cfg: config.Config, net, rng: random.Random) -> Ranked:
    from geosint.clues import providers

    img = probe_image(rng)
    t0 = time.monotonic()
    o = providers.call(p.id, img, cfg, net, model=model, text=PROBE_PROMPT, cacheable=False, grounded=False)
    ms = round((time.monotonic() - t0) * 1000)
    why = o.error or judge(o.data)
    return Ranked(model, 0.0 if why else 1.0, ms, why)


def rank(p: Provider, models: list[str], cfg: config.Config, net, progress=None, seed: int | None = None) -> list[Ranked]:
    """Test models in list order, a few at a time, until PROBE_ENOUGH pass or PROBE_MAX are tried. Best first.

    A local model is tested one at a time, in the order ollama_vision gives (the largest within the GPU budget first),
    and the first that passes is enough.
    """
    rng = random.Random(seed)
    local = p.api == "ollama"
    enough, at_once = (1, 1) if local else (PROBE_ENOUGH, PROBE_AT_ONCE)
    done: list[Ranked] = []
    todo = list(models[:PROBE_MAX])
    while todo and sum(r.score >= PASS_SCORE for r in done) < enough:
        batch, todo = todo[:at_once], todo[at_once:]
        if local:
            why = providers_warm(cfg, batch[0], progress)
            if why:
                done.append(Ranked(batch[0], 0.0, 0, why))
                continue
        seeds = [rng.random() for _ in batch]
        with ThreadPoolExecutor(max_workers=len(batch)) as pool:
            got = list(pool.map(lambda a: test(p, a[0], cfg, net, random.Random(a[1])), zip(batch, seeds, strict=True)))
        done += got
        if progress:
            ok = sum(r.score >= PASS_SCORE for r in done)
            progress(f"models:{p.id}", "run", f"tested {len(done)} of {min(len(models), PROBE_MAX)}, {ok} read the test image")
    return sorted(done, key=lambda r: (-r.score, r.ms))


def providers_warm(cfg: config.Config, model: str, progress=None) -> str:
    from geosint.clues import providers

    return providers.warm(cfg, model, progress)


# ------------------------------------------------------------------ cache
def _store() -> dict:
    path = config.cache_dir() / "models.json"
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def _save(data: dict) -> None:
    path = config.cache_dir() / "models.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1), "utf-8")
    tmp.replace(path)


def _who(p: Provider, cfg: config.Config) -> str:
    """Which account the ranking is for: a hash of the key (never the key), or the Ollama address."""
    if p.api == "ollama":  # a model installed or removed means a new choice
        from geosint.clues import providers

        raw = cfg.ollama_url + "|" + ",".join(sorted(providers.installed(cfg)))
    else:
        raw = cfg.key(p.id) or ""
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def remember(pid: str, cfg: config.Config, **values) -> None:
    p = get(pid)
    if p is None:
        return
    data = _store()
    entry = data.setdefault(pid, {})
    if entry.get("who") != _who(p, cfg):
        entry.clear()
        entry["who"] = _who(p, cfg)
    entry.update(values)
    _save(data)


def recall(pid: str, cfg: config.Config, offline: bool = False) -> dict:
    p = get(pid)
    entry = _store().get(pid) or {}
    if p is None or entry.get("who") != _who(p, cfg):
        return {}
    if not offline and time.time() - float(entry.get("at") or 0) > KEEP_DAYS * 86400:
        return {k: v for k, v in entry.items() if k != "ranked"}
    return entry


@dataclass
class Choice:
    model: str  # '' when the provider has no model to try
    note: str  # how it was chosen, or the exact reason none was
    tested: bool = True  # False: the test failed, and the model is tried on the first read anyway


def pick(pid: str, cfg: config.Config, net, progress=None) -> Choice:
    """The model a provider runs. The analyst's model when set; else the best one that passed the test.

    Only passes are cached. When every model fails the test, the first one listed is still returned,
    untested, with the exact reason: if it answers the real first read it is used.
    """
    p = get(pid)
    if p is None:
        return Choice("", f"unknown provider {pid}")
    if cfg.models.get(pid):
        model = cfg.models[pid]
        if p.api == "ollama" and not cfg.offline:
            providers_warm(cfg, model, progress)
        return Choice(model, "set in the config")
    entry = recall(pid, cfg, offline=cfg.offline)
    best = next((r for r in entry.get("ranked") or [] if r.get("score", 0) >= PASS_SCORE and not r.get("error")), None)
    if best:
        if p.api == "ollama" and not cfg.offline:
            why = providers_warm(cfg, best["model"], progress)
            if why:
                return Choice(best["model"], f"passed the test before; {why}; tried on the first read", tested=False)
        return Choice(best["model"], "passed the test")
    if progress:
        progress(f"models:{p.id}", "run", "listing models")
    try:
        models = discover(p, cfg, net)
    except Exception as exc:  # noqa: BLE001 - this provider is left out; the others run
        return Choice("", f"{p.label}: {str(exc)[:160]}")
    if not models:
        return Choice("", "no installed Ollama model reads images" if p.api == "ollama" else f"{p.label} lists no model that accepts images for this key")
    got = rank(p, models, cfg, net, progress)
    passed = [r for r in got if r.score >= PASS_SCORE]
    if passed:
        remember(pid, cfg, at=time.time(), ranked=[r.__dict__ for r in passed])
        return Choice(passed[0].model, f"passed the test in {passed[0].ms / 1000:.1f} s")
    fails = "; ".join(f"{r.model}: {r.error or 'no answer'}" for r in got[:3]) or "no model answered"
    if progress:
        progress(f"models:{p.id}", "run", f"test failed ({fails[:160]}); trying {models[0]} on the first read")
    return Choice(models[0], f"{p.label} test failed ({fails[:240]}); {models[0]} tried on the first read", tested=False)


def choose(pid: str, cfg: config.Config, net, progress=None) -> tuple[str, str]:
    """(model, note): pick() without the tested flag."""
    c = pick(pid, cfg, net, progress)
    return c.model, c.note


def grounding(pid: str, cfg: config.Config, model: str) -> bool | None:
    """Whether search grounding worked with this model last time: True, False, or None (not tried)."""
    return (recall(pid, cfg, offline=True).get("grounding") or {}).get(model)


def set_grounding(pid: str, cfg: config.Config, model: str, ok: bool) -> None:
    g = dict(recall(pid, cfg, offline=True).get("grounding") or {})
    g[model] = ok
    remember(pid, cfg, grounding=g)
