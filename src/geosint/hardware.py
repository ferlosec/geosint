"""What this machine can run, and which local vision model to suggest.

Reads the GPU memory (NVIDIA nvidia-smi, AMD rocm-smi, Apple unified memory) and the RAM. The models
to suggest come from the Ollama library's vision listing at run time: entries marked vision, not
embedding models, in the library's own order, each with its size tags. Download sizes come from the
Ollama registry. The largest model within half the GPU memory is suggested, so the GPU stays usable. Nothing is downloaded here: pull() runs
only when the analyst agrees. Once installed, the model is tested like every other (clues/catalog.py).
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field

LIBRARY = "https://ollama.com/search?c=vision"
TAGS = "https://ollama.com/library/{name}/tags"
FAMILIES_MAX = 8  # library entries looked at, in the library's order
SIZE_TAG = re.compile(r"^\d+(?:\.\d+)?[bm]$")
REGISTRY = "https://registry.ollama.ai/v2/library/{name}/manifests/{tag}"
MANIFEST = "application/vnd.docker.distribution.manifest.v2+json"
OVERHEAD = 1.2  # a model needs about this much more memory than its download: context and image encoder
SPARE_GB = 1.0  # memory left for the system and the rest of geosint
APPLE_SHARE = 0.7  # share of Apple unified memory a model may use
CPU_SHARE = 0.8  # share of RAM a model may use without a GPU
GPU_SHARE = 0.5  # the default local model uses at most this share of GPU memory, so the GPU stays usable for other work


@dataclass
class Hardware:
    gpu: str = ""
    vram_gb: float = 0.0
    ram_gb: float = 0.0
    unified: bool = False  # Apple silicon: GPU and CPU share the RAM

    def line(self) -> str:
        if self.unified:
            return f"{self.gpu}, {self.ram_gb:.0f} GB unified memory"
        gpu = f"{self.gpu}, {self.vram_gb:.0f} GB VRAM" if self.gpu else "no GPU found"
        return f"{gpu}; {self.ram_gb:.0f} GB RAM"


@dataclass
class Choice:
    model: str
    size_gb: float
    where: str  # gpu, split, cpu
    speed: str  # plain words for the analyst
    others: list[str] = field(default_factory=list)


def _run(cmd: list[str]) -> str:
    if not shutil.which(cmd[0]):
        return ""
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _ram_gb() -> float:
    try:
        if sys.platform == "win32":
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("len", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                            ("avail", ctypes.c_ulonglong), ("pt", ctypes.c_ulonglong), ("pa", ctypes.c_ulonglong),
                            ("vt", ctypes.c_ulonglong), ("va", ctypes.c_ulonglong), ("ve", ctypes.c_ulonglong)]

            m = MS()
            m.len = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return m.total / 1e9
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1e9
    except (OSError, ValueError, AttributeError):
        return 0.0


def detect() -> Hardware:
    hw = Hardware(ram_gb=_ram_gb())
    out = _run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"])
    rows = [r.split(",") for r in out.strip().splitlines() if "," in r]
    if rows:
        best = max(rows, key=lambda r: float(r[1]))
        hw.gpu, hw.vram_gb = best[0].strip(), float(best[1]) / 1024
        return hw
    out = _run(["rocm-smi", "--showmeminfo", "vram", "--json"])
    try:
        cards = json.loads(out) if out else {}
        sizes = [int(v.get("VRAM Total Memory (B)", 0)) for v in cards.values() if isinstance(v, dict)]
        if sizes and max(sizes):
            hw.gpu, hw.vram_gb = "AMD GPU", max(sizes) / 1e9
            return hw
    except (ValueError, AttributeError):
        pass
    if sys.platform == "darwin" and platform.machine() == "arm64":
        hw.gpu, hw.unified = "Apple silicon", True
        hw.vram_gb = hw.ram_gb * APPLE_SHARE
    return hw


def families(html: str) -> list[str]:
    """Library entries marked vision and not embedding, in page order, from the listing page."""
    out = []
    for block in re.split(r"<li\b", html)[1:]:
        m = re.search(r'href="/library/([A-Za-z0-9._-]+)"', block)
        if not m:
            continue
        badges = {b.strip().lower() for b in re.findall(r"<span[^>]*>\s*([a-z]+)\s*</span>", block)}
        if "vision" in badges and "embedding" not in badges and m.group(1) not in out:
            out.append(m.group(1))
    return out


def size_tags(name: str, html: str) -> list[str]:
    """Plain size tags of one library entry (like 12b), largest first."""
    tags = {t for t in re.findall(rf'href="/library/{re.escape(name)}:([A-Za-z0-9._-]+)"', html) if SIZE_TAG.match(t)}
    return sorted(tags, key=lambda t: -float(t[:-1]) / (1000 if t.endswith("m") else 1))


def candidates(net) -> list[str]:
    """name:tag of local vision models to consider, read from the Ollama library now."""
    try:
        page = net.request("GET", LIBRARY, engine="hardware")
    except Exception:  # noqa: BLE001 - no listing, no suggestion
        return []
    out = []
    for name in families(page.get("text") or "")[:FAMILIES_MAX]:
        try:
            tags = net.request("GET", TAGS.format(name=name), engine="hardware")
        except Exception:  # noqa: BLE001
            continue
        out += [f"{name}:{t}" for t in size_tags(name, tags.get("text") or "")]
    return out


def params(model: str) -> float:
    """Billions of parameters from a size tag; 0 when the tag does not say."""
    tag = model.rpartition(":")[2].lower()
    return float(tag[:-1]) / (1000 if tag.endswith("m") else 1) if SIZE_TAG.match(tag) else 0.0


def size_gb(net, model: str) -> float | None:
    """Download size from the Ollama registry, cached like every other response."""
    name, _, tag = model.partition(":")
    try:
        e = net.request("GET", REGISTRY.format(name=name, tag=tag or "latest"), headers={"Accept": MANIFEST}, engine="hardware")
    except Exception:  # noqa: BLE001 - no size, no recommendation of this model
        return None
    layers = (e.get("json") or {}).get("layers") if e.get("status") == 200 else None
    return sum(int(x.get("size", 0)) for x in layers) / 1e9 if layers else None


def place(hw: Hardware, size: float) -> str:
    """Where a model of this download size runs: gpu, split (GPU and CPU), cpu, or '' (does not fit)."""
    need = size * OVERHEAD
    if hw.vram_gb and need <= hw.vram_gb - (SPARE_GB if not hw.unified else 0):
        return "gpu"
    if hw.vram_gb and not hw.unified and need <= hw.vram_gb + hw.ram_gb * CPU_SHARE - SPARE_GB:
        return "split"
    if need <= hw.ram_gb * CPU_SHARE - SPARE_GB:
        return "cpu"
    return ""


SPEED = {
    "gpu": "runs on the GPU: seconds per call",
    "split": "runs partly on the CPU: slower, often a minute or more per call",
    "cpu": "runs on the CPU: slow, often minutes per photo",
}


def budget_gb(hw: Hardware) -> float:
    """GPU memory the default local model may use: its file, cache and runtime. 0 without a GPU."""
    return hw.vram_gb * (1.0 if hw.unified else GPU_SHARE)


def light(hw: Hardware, size_gb: float) -> bool:
    """A model of this download size stays within the GPU budget."""
    return bool(hw.vram_gb) and size_gb * OVERHEAD <= budget_gb(hw)


def recommend(net, hw: Hardware) -> Choice | None:
    """The largest model within the GPU budget; without one, the largest that runs on the GPU, then at all."""
    sized = [(m, s) for m in candidates(net) if (s := size_gb(net, m))]
    within = sorted(((m, s) for m, s in sized if light(hw, s)), key=lambda x: -x[1])
    if within:
        m, s = within[0]
        return Choice(m, round(s, 1), "gpu", SPEED["gpu"], [x for x, _ in within[1:4]])
    for want in ("gpu", "split", "cpu"):
        fits = sorted(((m, s) for m, s in sized if place(hw, s) == want), key=lambda x: -x[1])
        if fits:
            m, s = fits[0]
            return Choice(m, round(s, 1), want, SPEED[want], [x for x, _ in fits[1:4]])
    return None


def pull(cfg, model: str, on_progress=None) -> str:
    """Download a model into Ollama. Returns '' when done, else the reason it stopped.

    on_progress(done_bytes, total_bytes, status) is called as the download goes.
    """
    import httpx

    try:
        with httpx.stream("POST", f"{cfg.ollama_url}/api/pull", json={"model": model, "stream": True}, timeout=httpx.Timeout(60, read=600)) as r:
            for line in r.iter_lines():
                if not line:
                    continue
                d = json.loads(line)
                if d.get("error"):
                    return str(d["error"])
                if on_progress:
                    on_progress(int(d.get("completed") or 0), int(d.get("total") or 0), str(d.get("status") or ""))
                if d.get("status") == "success":
                    return ""
    except (httpx.HTTPError, ValueError) as exc:
        return f"{type(exc).__name__}: {str(exc)[:160]}"
    return "the download ended without success"
