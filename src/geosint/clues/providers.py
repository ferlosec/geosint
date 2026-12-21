"""Vision model providers. Plain HTTPS, no SDKs. Which providers exist and how to reach them is in
data/providers.toml; which model each one runs is decided at run time by clues/catalog.py.

Model output is a hypothesis. It feeds candidates and checks; it never sets a verdict alone.
"""

from __future__ import annotations

import base64
import io
import json
import os
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from PIL import Image

from geosint import config
from geosint.clues import catalog, local, prompt
from geosint.net import Net

MAX_SIDE = 1600
LOCAL_MAX_SIDE = 1024  # a local model with no plan yet (its encoder size is read when it is planned)
OLLAMA_TIMEOUT = 900.0  # seconds without an answer: a local model on a CPU can take minutes, and is waited for
WARM_TIMEOUT = 1800.0  # seconds to load a local model into memory: large files on a slow disk take long
KEEP_ALIVE = "5m"  # how long Ollama keeps the model in GPU memory after the last call
REPLY_FIELDS = ("content", "thinking", "reasoning", "reasoning_content")  # where a model's answer may be, in order
PROVIDER_TIMEOUT = 180.0
PROVIDER_RETRIES = 5  # after 429 or 5xx, with the server's Retry-After or doubling backoff: a limited provider is waited for
SMALL_PARAMS_B = 12.0  # a local model at or below this many billion parameters is called small
OLLAMA_PORT = 11434


@dataclass
class ProviderOutput:
    provider: str
    model: str
    data: dict[str, Any] = field(default_factory=dict)
    error: str = ""
    cached: bool = False
    usage: dict[str, Any] = field(default_factory=dict)
    tile: list[float] | None = None  # x0, y0, x1, y1 of the crop this answer is about, fractions of the image
    pass_name: str = "full"  # first (the first read), full, strict (asked again for more clues), tile
    sources: list[dict] = field(default_factory=list)  # web pages a grounded answer cites: {"url", "title"}
    grounded: bool = False


def sent_size(img: Image.Image, provider: str = "", model: str = "") -> tuple[int, int]:
    """Width and height of the image as a provider receives it. A local model gets its encoder's native size."""
    plan = local.planned(model) if provider == "ollama" else None
    side = plan.side if plan else (LOCAL_MAX_SIDE if provider == "ollama" else MAX_SIDE)
    w, h = img.size
    k = min(1.0, side / max(w, h))
    return max(1, round(w * k)), max(1, round(h * k))


def encode(img: Image.Image, max_side: int = MAX_SIDE) -> tuple[str, str]:
    im = img.convert("RGB")
    if max(im.size) > max_side:
        im.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=90)
    return base64.b64encode(buf.getvalue()).decode(), "image/jpeg"


def parse_json(text: str) -> dict[str, Any]:
    """The JSON object in a reply, also when wrapped in a code fence, prose or a model's reasoning.

    The whole span from the first { to the last } is tried first; else the last object that parses on its own.
    """
    text = (text or "").strip()
    if not text:
        raise ValueError("empty reply")
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.DOTALL)
    if fence:
        text = fence.group(1)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError(f"invalid JSON: no object in the reply ({_snip(text)})")
    try:
        out = json.loads(text[start : end + 1])
        if isinstance(out, dict):
            return out
    except ValueError:
        pass
    dec, found, i = json.JSONDecoder(), [], start
    while 0 <= i < len(text):
        try:
            obj, j = dec.raw_decode(text, i)
        except ValueError:
            i = text.find("{", i + 1)
            continue
        if isinstance(obj, dict):
            found.append(obj)
        i = text.find("{", j)
    if not found:
        raise ValueError(f"invalid JSON: no object parses ({_snip(text)})")
    return found[-1]


def _snip(text: str, n: int = 80) -> str:
    t = " ".join(text.split())
    return t if len(t) <= n else t[: n // 2] + " ... " + t[-n // 2 :]


def reply_text(message: dict) -> str:
    """The answer from a chat message: the content, else whichever reasoning field the provider filled."""
    for k in REPLY_FIELDS:
        v = message.get(k) if isinstance(message, dict) else None
        if isinstance(v, str) and v.strip():
            return v
    return ""


# ------------------------------------------------------------------ which providers run
def hosted(cfg: config.Config) -> list[str]:
    """Hosted providers with a key, in the default order; sensitive mode keeps only those that do not train on inputs."""
    return [p.id for p in catalog.all_providers()
            if p.api != "ollama" and cfg.key(p.id) and (p.private or not cfg.sensitive)]


def configured(cfg: config.Config) -> list[str]:
    """Providers that run by default: a local Ollama whenever it answers (no key needed), then every hosted one with a key."""
    out = ["ollama"] if not cfg.offline and find_ollama(cfg) else []
    return out + hosted(cfg)


def selectable(cfg: config.Config, names: list[str]) -> list[str]:
    """Named providers that can run: a key for hosted ones, a server for Ollama, the sensitive rule for both."""
    out = []
    for n in names:
        p = catalog.get(n)
        if p is None or (cfg.sensitive and not p.private):
            continue
        if p.api == "ollama" and (cfg.offline or not find_ollama(cfg)):
            continue
        if p.api != "ollama" and not cfg.key(n):
            continue
        out.append(n)
    return out


def why_none(cfg: config.Config) -> str:
    """The reason no provider runs, in a few words."""
    if cfg.sensitive and any(cfg.key(p.id) for p in catalog.all_providers()):
        return "sensitive mode: no key for a provider that does not train on inputs, no local Ollama"
    return "no API key set, no local Ollama found"


def stack(cfg: config.Config, names: list[str] | None = None, models: dict[str, str] | None = None) -> str:
    """The active stack in one line: "Gemini + Groq + GeoCLIP", "Local: <model> + GeoCLIP", or the reason none run."""
    from geosint.clues import geoclip

    names = configured(cfg) if names is None else names
    models = models or {}
    parts = [catalog.label(n) for n in names if n != "ollama"]
    if "ollama" in names:
        local = _base(models.get("ollama") or cfg.models.get("ollama", "")) or "Ollama"
        parts.append(f"local {local}" if parts else f"Local: {local}")
    if cfg.geoclip and geoclip.available():
        parts.append("GeoCLIP")
    if not names:
        return why_none(cfg) + (" · GeoCLIP" if cfg.geoclip and geoclip.available() else "")
    return " + ".join(parts)


# ------------------------------------------------------------------ requests
def auth(p: catalog.Provider, cfg: config.Config) -> dict[str, str]:
    key = cfg.key(p.id) or ""
    if p.api == "gemini":
        return {"x-goog-api-key": key}
    if p.api == "anthropic":
        return {"x-api-key": key, "anthropic-version": "2023-06-01"}
    if p.api == "openai":
        return {"Authorization": f"Bearer {key}"}
    return {}


def run(provider: str, img: Image.Image, cfg: config.Config, net: Net, context: str = "", model: str = "",
        text: str = "", grounded: bool | None = None) -> ProviderOutput:
    """One request to one provider: the clue prompt unless text is given. model: the catalog's choice."""
    return call(provider, img, cfg, net, model=model, text=text or prompt.build(context), grounded=grounded)


def call(provider: str, img: Image.Image, cfg: config.Config, net: Net, model: str, text: str,
         cacheable: bool = True, grounded: bool | None = None) -> ProviderOutput:
    """grounded: use the provider's web search (None: when it has one and it worked with this model before or was not tried)."""
    out = ProviderOutput(provider, model)
    p = catalog.get(provider)
    if p is None:
        out.error = f"unknown provider {provider}"
        return out
    if p.api == "ollama":
        model = local_plan(cfg, model).model  # a smaller model when this one does not fit the GPU
        out.model = model
    b64, mime = encode(img, max(sent_size(img, p.id, model)))
    try:
        if p.api == "gemini":
            raw, out.cached, out.usage, out.sources, out.grounded = _gemini(p, model, b64, mime, text, cfg, net, cacheable, grounded)
        else:
            fn = {"openai": _openai, "anthropic": _anthropic, "ollama": _ollama}[p.api]
            raw, out.cached, out.usage = fn(p, model, b64, mime, text, cfg, net, cacheable)
        if not out.cached:
            t = net.tokens.setdefault(provider, [0, 0])
            i, o = tokens(out.usage)
            t[0], t[1] = t[0] + i, t[1] + o
        out.data = parse_json(raw)
    except Exception as exc:  # noqa: BLE001 - one provider failing must not stop the run
        out.error = _clean_error(_why(exc, p), cfg)
    return out


def _why(exc: Exception, p: catalog.Provider) -> str:
    """The exact reason a call failed, in words: timeout, empty reply, invalid JSON, HTTP status with body, network."""
    import httpx

    if isinstance(exc, httpx.TimeoutException):
        limit = OLLAMA_TIMEOUT if p.api == "ollama" else PROVIDER_TIMEOUT
        return f"timeout: no answer within {limit:.0f} s ({type(exc).__name__})"
    if isinstance(exc, httpx.HTTPError):
        return f"network error: {type(exc).__name__} {exc}".strip()
    return str(exc) or type(exc).__name__


IN_KEYS = ("promptTokenCount", "prompt_tokens", "input_tokens", "prompt_eval_count")
OUT_KEYS = ("candidatesTokenCount", "completion_tokens", "output_tokens", "eval_count")


def tokens(usage: dict) -> tuple[int, int]:
    """(input, output) tokens from any provider's usage block."""
    def first(keys):
        return next((int(usage[k]) for k in keys if isinstance(usage.get(k), (int, float))), 0)
    return first(IN_KEYS), first(OUT_KEYS)


def from_fixture(path: Path, provider: str = "demo data") -> ProviderOutput:
    data = json.loads(path.read_text("utf-8"))
    return ProviderOutput(provider=data.get("provider", provider), model=data.get("model", "demo data"), data=data["output"], cached=True)


def _clean_error(msg: str, cfg: config.Config) -> str:
    for k in cfg.keys.values():
        if k:
            msg = msg.replace(k, "***")
    return msg[:300]


def _check(entry: dict, provider: str) -> dict:
    if entry.get("status") != 200:
        body = entry.get("json") or entry.get("text") or ""
        raise RuntimeError(f"{provider} HTTP {entry.get('status')}: {str(body)[:200]}")
    return entry.get("json") or json.loads(entry.get("text") or "{}")


def _post(net: Net, p: catalog.Provider, url: str, body: dict, cfg: config.Config, cacheable: bool, timeout: float = PROVIDER_TIMEOUT,
          retries: int = PROVIDER_RETRIES) -> dict:
    return net.request("POST", url, json_body=body, headers=auth(p, cfg), engine=f"clues:{p.id}", timeout=timeout,
                       cacheable=cacheable, retries=retries)


def _gemini(p, model, b64, mime, text, cfg, net, cacheable, grounded):
    url = p.chat.format(model=model)
    want = bool(p.grounding) and grounded is not False and catalog.grounding(p.id, cfg, model) is not False
    base = {
        "system_instruction": {"parts": [{"text": prompt.SYSTEM}]},
        "contents": [{"role": "user", "parts": [{"text": text}, {"inline_data": {"mime_type": mime, "data": b64}}]}],
    }
    tries = []
    if want:
        tools = [{p.grounding: {}}]
        tries += [{**base, "tools": tools, "generationConfig": {"responseMimeType": "application/json", "temperature": 0}},
                  {**base, "tools": tools, "generationConfig": {"temperature": 0}}]  # some models refuse JSON mode with a tool
    tries.append({**base, "generationConfig": {"responseMimeType": "application/json", "temperature": 0}})
    e = None
    for i, body in enumerate(tries):
        e = _post(net, p, url, body, cfg, cacheable)
        if e.get("status") != 400 or i == len(tries) - 1:
            break
    used = "tools" in (body or {}) and e.get("status") == 200
    if want and e.get("status") in (200, 400):
        catalog.set_grounding(p.id, cfg, model, used)
    d = _check(e, p.id)
    cand = (d.get("candidates") or [{}])[0]
    parts = (cand.get("content") or {}).get("parts") or []
    sources = []
    for ch in (cand.get("groundingMetadata") or {}).get("groundingChunks") or []:
        web = ch.get("web") or {}
        if web.get("uri") and not any(s["url"] == web["uri"] for s in sources):
            sources.append({"url": web["uri"], "title": str(web.get("title") or "")[:160]})
    said = "".join(x.get("text", "") for x in parts if not x.get("thought"))
    return said or "".join(x.get("text", "") for x in parts), e["cached"], d.get("usageMetadata", {}), sources, used


def _openai(p, model, b64, mime, text, cfg, net, cacheable):
    data_url = f"data:{mime};base64,{b64}"
    image = {"type": "image_url", "image_url": data_url if p.image_url_string else {"url": data_url}}
    body = {
        "model": model,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": prompt.SYSTEM},
            {"role": "user", "content": [{"type": "text", "text": text}, image]},
        ],
    }
    e = _post(net, p, p.chat, body, cfg, cacheable)
    if e.get("status") == 400:  # a model without JSON mode: the prompt asks for JSON anyway
        body.pop("response_format")
        e = _post(net, p, p.chat, body, cfg, cacheable)
    d = _check(e, p.id)
    return reply_text((d.get("choices") or [{}])[0].get("message") or {}), e["cached"], d.get("usage", {})


def _anthropic(p, model, b64, mime, text, cfg, net, cacheable):
    body = {
        "model": model,
        "max_tokens": 4096,
        "system": prompt.SYSTEM,
        "messages": [{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": mime, "data": b64}},
            {"type": "text", "text": text},
        ]}],
    }
    e = _post(net, p, p.chat, body, cfg, cacheable)
    d = _check(e, p.id)
    return "".join(b.get("text", "") for b in d.get("content", []) if b.get("type") == "text"), e["cached"], d.get("usage", {})


def local_prompts() -> list[str]:
    """The prompts a local model is planned for: the context must hold the largest of them."""
    return [prompt.first(size=(9999, 9999)), prompt.strict(), prompt.SUN, catalog.PROBE_PROMPT]


def local_plan(cfg: config.Config, model: str, log=None, extra: str = "") -> local.Plan:
    if extra:
        local.forget(model)
    return local.plan(cfg, model, local_prompts() + ([extra] if extra else []), log)


def _ollama(p, model, b64, mime, text, cfg, net, cacheable):
    """One structured call: thinking off, the planned context, a reply limit from the schema, one firmer retry."""
    import time

    pl = local_plan(cfg, model)
    sp = local.spec(cfg, pl.model)
    predict = local.reply_limit(text, sp)
    if local.need(sp, pl, text, predict) > pl.num_ctx:  # a prompt larger than planned (a long summary): plan again
        pl = local_plan(cfg, model, extra=text)
    body = {
        "model": pl.model,
        "stream": False,
        "format": "json",
        "think": False,
        "keep_alive": KEEP_ALIVE,
        "options": {**local.options(pl), "num_predict": predict},
        "messages": [
            {"role": "system", "content": prompt.SYSTEM},
            {"role": "user", "content": text, "images": [b64]},
        ],
    }
    url = f"{cfg.ollama_url}/api/chat"

    def send() -> dict:
        return net.request("POST", url, json_body=body, engine="clues:ollama", timeout=OLLAMA_TIMEOUT, retries=0, cacheable=cacheable)

    t0 = time.monotonic()
    e = send()
    if e.get("status") == 400 and "think" in str(e.get("json") or e.get("text") or "").lower():
        body.pop("think")  # a server or model that refuses the thinking switch
        e = send()
    if e.get("status") == 500:
        # constrained JSON decoding fails on some model and server versions; the prompt asks for JSON anyway
        body.pop("format")
        e = send()
    d = _check(e, "ollama")
    raw = reply_text(d.get("message") or {})
    if d.get("done_reason") == "length":  # cut off: once more with a firmer instruction, never a larger limit
        local.record(sp, pl, d, text, raw, predict, time.monotonic() - t0)
        body["messages"][1]["content"] = text + "\n\n" + prompt.FIRMER
        t0 = time.monotonic()
        d = _check(send(), "ollama")
        raw = reply_text(d.get("message") or {})
    local.record(sp, pl, d, text, raw, predict, time.monotonic() - t0)
    if not raw.strip():
        cut = " (stopped at the token limit)" if d.get("done_reason") == "length" else ""
        raise ValueError("empty reply" + cut)
    return raw, e["cached"], {"prompt_eval_count": d.get("prompt_eval_count"), "eval_count": d.get("eval_count")}


def _loaded_ctx(cfg: config.Config) -> list[tuple[str, int]]:
    """(name, context length) of each Ollama model in memory now."""
    import httpx

    try:
        ms = httpx.get(f"{cfg.ollama_url}/api/ps", timeout=5).json().get("models") or []
        return [(m.get("name") or m.get("model", ""), int(m.get("context_length") or 0)) for m in ms]
    except (httpx.HTTPError, ValueError, AttributeError, TypeError):
        return []


def loaded(cfg: config.Config) -> list[str]:
    """Ollama models in memory now."""
    import httpx

    try:
        return [m.get("name") or m.get("model", "") for m in httpx.get(f"{cfg.ollama_url}/api/ps", timeout=5).json().get("models") or []]
    except (httpx.HTTPError, ValueError, AttributeError):
        return []


def warm(cfg: config.Config, model: str, progress=None, step: str = "models:ollama") -> str:
    """Load a local model with its planned options before it is asked anything. '' when ready, else why not.

    The plan (image side, context) is made first and fitted to the GPU; after loading, Ollama's running-model
    entry says whether every layer is on the GPU, and the step line shows it.
    """
    import time

    import httpx

    def log(msg: str) -> None:
        if progress:
            progress(step, "run", msg)

    pl = local_plan(cfg, model, log)
    sp = local.spec(cfg, pl.model)
    if any(_base(name) == _base(pl.model) and n == pl.num_ctx for name, n in _loaded_ctx(cfg)):
        local.check_loaded(cfg, pl, sp)
        return ""
    done = threading.Event()
    err: list[str] = []

    def load() -> None:
        try:
            r = httpx.post(f"{cfg.ollama_url}/api/generate", json={"model": pl.model, "keep_alive": KEEP_ALIVE, "options": local.options(pl)},
                           timeout=httpx.Timeout(WARM_TIMEOUT, connect=5))
            if r.status_code != 200:
                err.append(f"HTTP {r.status_code}: {r.text[:200]}")
        except httpx.TimeoutException:
            err.append(f"timeout: not loaded within {WARM_TIMEOUT:.0f} s")
        except httpx.HTTPError as exc:
            err.append(f"network error: {type(exc).__name__} {exc}".strip())
        finally:
            done.set()

    t0 = time.monotonic()
    threading.Thread(target=load, daemon=True).start()
    while not done.wait(1.0):
        log(f"Loading {pl.model} into memory… {time.monotonic() - t0:.0f} s")
    if err:
        return f"loading {pl.model}: {err[0]}"
    where = local.check_loaded(cfg, pl, sp)
    log(f"Loaded {pl.model} in {time.monotonic() - t0:.0f} s" + (f", {where}" if where else ""))
    return ""


# ------------------------------------------------------------------ rate limits
def limits(pid: str, net: Net) -> str:
    """The provider's own rate-limit headers from its last response, in one line; '' when it sends none."""
    import httpx

    p = catalog.get(pid)
    if p is None or not p.chat:
        return ""
    h = {k.replace("ratelimit", "rl"): v for k, v in (net.limits.get(httpx.URL(p.chat.format(model="x")).host) or {}).items()}
    parts = []
    for what in ("requests", "tokens"):
        left = next((v for k, v in h.items() if "remaining" in k and k.endswith(what)), None)
        cap = next((v for k, v in h.items() if "limit" in k and k.endswith(what)), None)
        if left is not None:
            parts.append(f"{left}{'/' + cap if cap else ''} {what} left")
    reset = next((v for k, v in h.items() if "reset" in k and "requests" in k), None)
    if reset:
        parts.append(f"resets {reset}")
    return ", ".join(parts)


# ------------------------------------------------------------------ Ollama
_found: dict[str, str] = {}
_found_lock = threading.Lock()


def _wsl() -> bool:
    try:
        return "microsoft" in Path("/proc/version").read_text().lower()
    except OSError:
        return False


def windows_host() -> str:
    """Under WSL: the Windows host address (the default gateway). '' elsewhere."""
    if not _wsl():
        return ""
    try:
        for line in Path("/proc/net/route").read_text().splitlines()[1:]:
            f = line.split()
            if len(f) > 2 and f[1] == "00000000":
                g = int(f[2], 16)
                return ".".join(str((g >> s) & 255) for s in (0, 8, 16, 24))
    except (OSError, ValueError):
        pass
    return ""


def _up(url: str) -> bool:
    import httpx

    try:
        return httpx.get(f"{url}/api/tags", timeout=1.5).status_code == 200
    except httpx.HTTPError:
        return False


def find_ollama(cfg: config.Config) -> str:
    """Where Ollama answers: 'this machine', 'the Windows host <addr>' or ''. Sets cfg.ollama_url to the address found.

    OLLAMA_HOST or ollama_url in the config is the only place tried when set. Under WSL the Windows host
    is tried after localhost. The answer is kept for the process.
    """
    with _found_lock:
        if cfg.ollama_url in _found:
            return _found[cfg.ollama_url]
        tries = [(cfg.ollama_url, "this machine" if "localhost" in cfg.ollama_url or "127.0.0.1" in cfg.ollama_url else cfg.ollama_url)]
        host = windows_host()
        if host and not cfg.ollama_pinned:
            tries.append((f"http://{host}:{OLLAMA_PORT}", f"the Windows host {host}"))
        start = cfg.ollama_url
        where = ""
        for url, said in tries:
            if _up(url):
                cfg.ollama_url, where = url, said
                break
        _found[start] = _found[cfg.ollama_url] = where
        return where


def forget_ollama() -> None:
    with _found_lock:
        _found.clear()


def _show(cfg: config.Config, name: str) -> dict:
    import httpx

    try:
        return httpx.post(f"{cfg.ollama_url}/api/show", json={"model": name}, timeout=5).json()
    except (httpx.HTTPError, ValueError):
        return {}


def params_b(cfg: config.Config, model: str) -> float | None:
    """Billions of parameters of an installed Ollama model, from the server's own model details."""
    raw = str((_show(cfg, model).get("details") or {}).get("parameter_size") or "").strip().upper()
    try:
        return float(raw[:-1]) / (1000 if raw.endswith("M") else 1) if raw[-1:] in ("B", "M") else None
    except ValueError:
        return None


def _base(name: str) -> str:
    return name[:-7] if name.endswith(":latest") else name


def installed(cfg: config.Config) -> list[str]:
    import httpx

    try:
        tags = httpx.get(f"{cfg.ollama_url}/api/tags", timeout=5).json().get("models") or []
    except (httpx.HTTPError, ValueError):
        return []
    return [m.get("name") or m.get("model", "") for m in tags if m.get("name") or m.get("model")]


def ollama_vision(cfg: config.Config) -> list[str]:
    """Installed models the server says can read images, in the order they are tried: the largest within the
    GPU budget first (hardware.GPU_SHARE), then the heavier ones, lightest first. A server that reports no
    capabilities lists every installed model: the test decides."""
    from geosint import hardware

    names = installed(cfg)
    shown = {n: _show(cfg, n) for n in names}
    caps = {n: s.get("capabilities") for n, s in shown.items()}
    if any(isinstance(c, list) for c in caps.values()):
        names = [n for n in names if isinstance(caps[n], list) and "vision" in caps[n]]
    hw = hardware.detect()
    gb = {n: local.spec(cfg, n).size / 1e9 for n in names}
    within = sorted((n for n in names if hardware.light(hw, gb[n])), key=lambda n: -gb[n])
    heavy = sorted((n for n in names if n not in within), key=lambda n: gb[n])
    return within + heavy


def small_local(cfg: config.Config, names: list[str], ollama: str) -> bool:
    """Only a local model runs, and it is small."""
    if [n for n in names if n != "ollama"] or "ollama" not in names or not ollama:
        return False
    p = params_b(cfg, ollama)
    return p is not None and p <= SMALL_PARAMS_B


def env_ollama() -> bool:
    return bool(os.environ.get("OLLAMA_HOST"))
