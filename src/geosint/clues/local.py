"""Run-time settings for a local Ollama model: image size, context, reply limit, and whether it fits the GPU.

Nothing here is fixed per model or per machine. Ollama reports the model's layers, attention heads, file size
and its image encoder's native size and patch size; nvidia-smi reports free GPU memory; the prompt's JSON schema
gives the reply length. The context is what the largest call needs, rounded up, the same for every call to
that model so Ollama never reloads it. What a run measures (memory overhead, characters per token) is kept per
model file in the cache folder and replaces the first estimates on the next run.
"""

from __future__ import annotations

import json
import math
import subprocess
import threading
from dataclasses import dataclass, field

from geosint import config

ROUND = 256  # contexts are rounded up to a multiple of this many tokens
MARGIN = 0.15  # added to every estimate before rounding
FIRST_CPT = 3.0  # characters per token until a call has measured it: low, so the first plan errs large
FIRST_OVERHEAD = 0.15  # runtime memory beyond weights and cache, as a share of the file, until measured
KV_BYTES = 2  # bytes per cached key or value element (f16)
SHRINK = 0.75  # image side factor per step when the model does not fit
LOCK = threading.Lock()


@dataclass
class Spec:
    """What Ollama reports about one installed model."""

    name: str
    digest: str = ""
    size: int = 0  # bytes on disk: weights and image encoder
    blocks: int = 0
    kv_heads: int = 0
    head_dim: int = 0
    native: int = 0  # image encoder input side in pixels; 0 when not reported
    patch: int = 0  # pixels per image token side (patch size times merge size); 0 when not reported

    def kv(self, ctx: int) -> int:
        """Bytes of key and value cache for ctx tokens."""
        return 2 * self.blocks * self.kv_heads * self.head_dim * KV_BYTES * ctx


@dataclass
class Plan:
    model: str
    num_ctx: int
    side: int  # longest image side sent, pixels
    image_tokens: int
    fits: bool | None = None  # None: GPU memory unknown
    need_mb: int = 0
    free_mb: int | None = None
    where: str = ""  # after loading: "on GPU" or "partly on CPU (<n> of <m> layers)"
    notes: list[str] = field(default_factory=list)

    def line(self) -> str:
        bits = [f"num_ctx {self.num_ctx}", f"image {self.side} px, {self.image_tokens} tokens"]
        if self.free_mb is not None:
            bits.append(f"needs {self.need_mb} MB of {self.free_mb} MB free")
        if self.where:
            bits.append(self.where)
        return ", ".join(bits)


_SPECS: dict[str, Spec] = {}
_PLANS: dict[str, Plan] = {}
CALLS: list[dict] = []  # one entry per local model call this session, for --debug


# ------------------------------------------------------------------ what Ollama and the GPU report
def _suffix(d: dict, end: str) -> int:
    for k, v in d.items():
        if k.endswith(end) and isinstance(v, (int, float)):
            return int(v)
    return 0


def spec(cfg: config.Config, model: str) -> Spec:
    import httpx

    if model in _SPECS:
        return _SPECS[model]
    sp = Spec(model)
    try:
        d = httpx.post(f"{cfg.ollama_url}/api/show", json={"model": model, "verbose": True}, timeout=30).json()
        mi, pi = d.get("model_info") or {}, d.get("projector_info") or {}
        sp.blocks = _suffix(mi, ".block_count")
        heads = _suffix(mi, ".attention.head_count")
        sp.kv_heads = _suffix(mi, ".attention.head_count_kv") or heads
        sp.head_dim = _suffix(mi, ".attention.key_length") or (_suffix(mi, ".embedding_length") // heads if heads else 0)
        sp.native = _suffix(pi, "vision.image_size") or _suffix(mi, "vision.image_size")
        patch = _suffix(pi, "vision.patch_size") or _suffix(mi, "vision.patch_size")
        merge = _suffix(pi, "vision.spatial_merge_size") or _suffix(mi, "vision.spatial_merge_size") or 1
        sp.patch = patch * merge
        for m in httpx.get(f"{cfg.ollama_url}/api/tags", timeout=10).json().get("models") or []:
            if m.get("name") == model or m.get("model") == model:
                sp.size, sp.digest = int(m.get("size") or 0), str(m.get("digest") or "")
    except Exception:  # noqa: BLE001 - an older server or an odd answer: the plan falls back to estimates
        pass
    _SPECS[model] = sp
    return sp


def gpu_free_mb(cfg: config.Config) -> int | None:
    """Free GPU memory in MB, counting memory Ollama holds for loaded models as free (it gives it back). None: unknown."""
    import httpx

    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10).stdout
        free = max(int(x) for x in out.split())
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    try:
        held = sum(int(m.get("size_vram") or 0) for m in httpx.get(f"{cfg.ollama_url}/api/ps", timeout=5).json().get("models") or [])
    except (httpx.HTTPError, ValueError):
        held = 0
    return free + held // 2**20


def running(cfg: config.Config, model: str) -> dict:
    """Ollama's running-model entry for this model: size, size_vram, context_length. {} when not loaded."""
    import httpx

    try:
        for m in httpx.get(f"{cfg.ollama_url}/api/ps", timeout=5).json().get("models") or []:
            if m.get("name") == model or m.get("model") == model:
                return m
    except (httpx.HTTPError, ValueError):
        pass
    return {}


# ------------------------------------------------------------------ measured values, kept per model file
def _store_path():
    return config.cache_dir() / "local_models.json"


def learned(sp: Spec) -> dict:
    try:
        return json.loads(_store_path().read_text("utf-8")).get(sp.digest or sp.name, {})
    except (OSError, ValueError):
        return {}


def learn(sp: Spec, **kw) -> None:
    with LOCK:
        path = _store_path()
        try:
            data = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError):
            data = {}
        data.setdefault(sp.digest or sp.name, {}).update(kw)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=1), "utf-8")


# ------------------------------------------------------------------ sizes
def image_size(sp: Spec, w: int, h: int, side: int) -> tuple[int, int]:
    """The image scaled so its longest side is `side` (never enlarged)."""
    k = min(1.0, side / max(w, h))
    return max(1, round(w * k)), max(1, round(h * k))


def image_tokens(sp: Spec, w: int, h: int, measured: dict) -> int:
    """Tokens the model's encoder makes of a w x h image: from its patch size, else from what a call measured."""
    if sp.patch:
        return math.ceil(w / sp.patch) * math.ceil(h / sp.patch)
    per_px = measured.get("image_tokens_per_px")
    if per_px:
        return math.ceil(w * h * per_px)
    return math.ceil(w * h / (14 * 14))  # unknown encoder: the densest common patch grid, so the context is not short


def tokens(chars: int, cpt: float) -> int:
    return math.ceil(chars / max(cpt, 0.5))


def round_up(n: float) -> int:
    return int(math.ceil(n * (1 + MARGIN) / ROUND) * ROUND)


def reply_limit(text: str, sp: Spec) -> int:
    """num_predict for a prompt: the size of its JSON schema with every list filled to its cap, in tokens."""
    from geosint.clues import prompt

    chars = prompt.reply_chars(text)
    return round_up(tokens(chars, learned(sp).get("cpt_out") or FIRST_CPT))


# ------------------------------------------------------------------ the plan
def plan(cfg: config.Config, model: str, prompts: list[str], log=None) -> Plan:
    """Image side and context for this model, sized to the largest of the prompts and fitted to the GPU.

    When model, cache and runtime would not fit in free GPU memory, the image is made smaller step by step;
    when even the smallest does not fit, a smaller installed vision model is taken instead. Every choice is logged.
    """
    if model in _PLANS:
        return _PLANS[model]
    sp = spec(cfg, model)
    got = learned(sp)
    cpt_in = got.get("cpt_in") or FIRST_CPT
    from geosint.clues import prompt as P

    sys_chars = len(P.SYSTEM)
    side = sp.native or got.get("side") or 0
    side = side or max(sp.patch * 32, 0) or 1024  # an encoder that reports no native size: 32 tokens a side
    free = gpu_free_mb(cfg)
    overhead = got.get("overhead") if got.get("overhead") is not None else int(sp.size * FIRST_OVERHEAD)
    notes: list[str] = []

    def size_for(s: int) -> tuple[int, int, int]:
        img_t = image_tokens(sp, s, s, got)  # square: the most tokens any photo of this side gives
        need = max(tokens(sys_chars + len(t), cpt_in) + img_t + reply_limit(t, sp) for t in prompts)
        ctx = round_up(need)
        mb = (sp.size + sp.kv(ctx) + overhead) // 2**20
        return ctx, img_t, mb

    ctx, img_t, mb = size_for(side)
    floor = (sp.patch or 14) * 8
    while free is not None and mb > free and side * SHRINK >= floor:
        side = int(side * SHRINK)
        ctx, img_t, mb = size_for(side)
        notes.append(f"image side lowered to {side} px so {model} fits the GPU ({mb} MB of {free} MB free)")
    p = Plan(model, ctx, side, img_t, fits=None if free is None else mb <= free, need_mb=mb, free_mb=free, notes=notes)
    if p.fits is False:
        smaller = _smaller(cfg, model, prompts, log)
        if smaller is not None:
            return smaller
        notes.append(f"{model} needs {mb} MB, {free} MB free: part of it runs on the CPU")
    if free is None:
        notes.append("GPU memory unknown (no nvidia-smi): the context is sized to the prompts only")
    for n in notes:
        if log:
            log(n)
    _PLANS[model] = p
    return p


def _smaller(cfg: config.Config, model: str, prompts: list[str], log) -> Plan | None:
    """The largest installed vision model smaller than `model` that fits the GPU, planned; None if there is none."""
    from geosint.clues import providers

    size = spec(cfg, model).size
    others = sorted((m for m in providers.ollama_vision(cfg) if m != model and 0 < spec(cfg, m).size < size),
                    key=lambda m: -spec(cfg, m).size)
    for m in others:
        p = plan(cfg, m, prompts, log)
        if p.fits:
            p.notes.insert(0, f"{model} does not fit the GPU; {m} runs instead")
            if log:
                log(p.notes[0])
            _PLANS[model] = p
            return p
    return None


def options(p: Plan) -> dict:
    """The option set every call to this model sends: the same each time, so Ollama keeps it loaded."""
    return {"temperature": 0, "num_ctx": p.num_ctx}


def check_loaded(cfg: config.Config, p: Plan, sp: Spec) -> str:
    """After loading: on GPU, or partly on CPU with the share of layers. Learns the runtime overhead."""
    m = running(cfg, p.model)
    size, vram = int(m.get("size") or 0), int(m.get("size_vram") or 0)
    if not size:
        return ""
    learn(sp, overhead=max(0, size - sp.size - sp.kv(p.num_ctx)), side=p.side)
    layers = sp.blocks + 1 if sp.blocks else 0
    if vram >= size:
        p.where = "on GPU"
    elif layers:
        p.where = f"partly on CPU ({min(layers - 1, layers * vram // size)} of {layers} layers on GPU)"
    else:
        p.where = f"partly on CPU ({vram * 100 // size}% on GPU)"
    return p.where


def record(sp: Spec, p: Plan, d: dict, text: str, reply: str, predict: int, wall: float) -> dict:
    """Keep one call's numbers for --debug and learn characters per token from it."""
    ev, pe = int(d.get("eval_count") or 0), int(d.get("prompt_eval_count") or 0)
    ev_s = (d.get("eval_duration") or 0) / 1e9
    from geosint.clues import prompt as P

    if ev and reply:
        learn(sp, cpt_out=round(len(reply) / ev, 3))
    if pe > p.image_tokens:
        learn(sp, cpt_in=round((len(P.SYSTEM) + len(text)) / (pe - p.image_tokens), 3))
    row = {"model": p.model, "num_ctx": p.num_ctx, "num_predict": predict, "image_tokens": p.image_tokens,
           "prompt_tokens": pe, "generated": ev, "tokens_per_s": round(ev / ev_s, 1) if ev_s else None,
           "seconds": round(wall, 1), "stop": d.get("done_reason") or "", "where": p.where}
    CALLS.append(row)
    return row


def debug_lines() -> list[str]:
    return [f"{c['model']}: num_ctx {c['num_ctx']}, num_predict {c['num_predict']}, image tokens {c['image_tokens']}, "
            f"prompt {c['prompt_tokens']}, generated {c['generated']}, {c['tokens_per_s']} tokens/s, "
            f"answer in {c['seconds']} s, stop {c['stop']}" + (f", {c['where']}" if c["where"] else "") for c in CALLS]


def planned(model: str) -> Plan | None:
    """The plan made for this model, or for the model that runs in its place."""
    return _PLANS.get(model)


def forget(model: str) -> None:
    _PLANS.pop(model, None)


def need(sp: Spec, p: Plan, text: str, predict: int) -> int:
    """Tokens one call needs: system prompt and text, the image, the reply."""
    from geosint.clues import prompt as P

    return tokens(len(P.SYSTEM) + len(text), learned(sp).get("cpt_in") or FIRST_CPT) + p.image_tokens + predict
