"""GeoCLIP location prior: an image-to-GPS model as one more, independent source of possible places.

Vivanco Cepeda, Nayak, Shah 2023, "GeoCLIP: Clip-Inspired Alignment between Locations and Images for
Effective Worldwide Geo-localization", NeurIPS. https://github.com/VicenteVivan/geo-clip (MIT).

Runs on the face-blurred image. The model scores a gallery of GPS points;
the top points are grouped within CLUSTER_KM and each group's probabilities are summed, so the result is a
few areas with a probability each. Predictions are cached by image hash like every other response.
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import tempfile
from dataclasses import dataclass
from pathlib import Path

from geosint import config
from geosint.geo import haversine

WEIGHTS = ("openai/clip-vit-large-patch14", "model.safetensors")  # the CLIP image encoder GeoCLIP loads from Hugging Face
TOP_K = 100
CLUSTER_KM = 25.0
AREAS = 3
MIN_PROB = 0.05  # areas below this are not possible places

_MODEL = None


@dataclass
class Area:
    lat: float
    lon: float
    prob: float
    spread_km: float
    points: int


def available() -> bool:
    return importlib.util.find_spec("geoclip") is not None and importlib.util.find_spec("torch") is not None


def _model():
    global _MODEL
    if _MODEL is None:
        import torch

        if not hasattr(torch.jit, "script"):  # removed in newer PyTorch; GeoCLIP only uses it as a decorator
            torch.jit.script = lambda fn: fn
        from geoclip import GeoCLIP

        _MODEL = GeoCLIP()
        _MODEL.eval()
    return _MODEL


def cluster(points: list[tuple[float, float, float]], km: float = CLUSTER_KM) -> list[Area]:
    """Group (lat, lon, prob) points, highest first, into areas within km of the area's first point."""
    groups: list[list[tuple[float, float, float]]] = []
    for p in sorted(points, key=lambda x: -x[2]):
        g = next((g for g in groups if haversine(g[0][0], g[0][1], p[0], p[1]) <= km * 1000), None)
        if g is None:
            groups.append([p])
        else:
            g.append(p)
    out = []
    for g in groups:
        w = sum(x[2] for x in g)
        lat = sum(x[0] * x[2] for x in g) / w
        lon = sum(x[1] * x[2] for x in g) / w
        spread = max(haversine(lat, lon, x[0], x[1]) for x in g) / 1000
        out.append(Area(round(lat, 5), round(lon, 5), w, round(spread, 1), len(g)))
    return sorted(out, key=lambda a: -a.prob)


def predict(img) -> tuple[list[Area], bool]:
    """Top areas for the image. Returns (areas, cached)."""
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=92)
    data = buf.getvalue()
    key = hashlib.sha256(data).hexdigest()
    path = config.cache_dir() / "geoclip" / f"{key}.json"
    if path.is_file():
        pts = json.loads(path.read_text("utf-8"))
        cached = True
    else:
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "image.jpg"
            f.write_bytes(data)
            gps, prob = _model().predict(str(f), top_k=TOP_K)
        pts = [(float(a), float(b), float(p)) for (a, b), p in zip(gps.tolist(), prob.tolist(), strict=True)]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(pts), "utf-8")
        cached = False
    areas = [a for a in cluster([tuple(p) for p in pts]) if a.prob >= MIN_PROB][:AREAS]
    return areas, cached
