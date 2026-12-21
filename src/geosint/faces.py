"""Face detection for blurring only. No recognition, no embeddings, no identity.

Detected regions are blurred before an image is sent to a model, written to a report
or shown in the web console. Only the count and boxes are kept.
"""

from __future__ import annotations

import contextlib
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageFilter

MODEL = Path(__file__).parent / "data" / "models" / "face_detection_yunet_2023mar.onnx"
MAX_SIDE = 1600
TILE = 960
NMS = 0.3  # overlap above which two detections are one face
SCORE = 0.6  # detector confidence a face needs
MIN_SIDE = 0.006  # smallest face, as a share of the longer image side
# a count this high is more likely texture (leaves, windows, gravel) than a crowd: detect again, stricter
MAX_FACES = 50
MAX_PER_PERCENT = 1.0  # faces per 1% of the image area
STRICT_SCORE = 0.85
STRICT_MIN_SIDE = 0.015
_detectors: dict[float, object] = {}


def _load(score: float):
    if score not in _detectors:
        with contextlib.suppress(AttributeError):
            cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_ERROR)
        _detectors[score] = cv2.FaceDetectorYN.create(str(MODEL), "", (320, 320), score, NMS, 5000)
    return _detectors[score]


def _run(bgr: np.ndarray, score: float) -> list[list[float]]:
    h, w = bgr.shape[:2]
    det = _load(score)
    det.setInputSize((w, h))
    _, found = det.detect(bgr)
    return [[float(v) for v in row[:4]] for row in (found if found is not None else [])]


def detect(img: Image.Image) -> list[list[int]]:
    """Face boxes [x0, y0, x1, y1] in pixels. YuNet (OpenCV Zoo, MIT). Detection only; nothing is identified.

    A count too high to be people is taken as a sign of false hits: the image is then read again with
    a higher confidence threshold and a larger minimum size, and that second answer is kept.
    """
    boxes = _detect(img, SCORE, MIN_SIDE, tiles=True)
    if too_many(len(boxes)):
        boxes = _detect(img, STRICT_SCORE, STRICT_MIN_SIDE, tiles=False)
    return boxes


def too_many(n: int) -> bool:
    return n > MAX_FACES or n / 100.0 > MAX_PER_PERCENT


def _detect(img: Image.Image, score: float, min_side: float, tiles: bool) -> list[list[int]]:
    """Full view, plus 2x and 3x tiles so that small faces in crowds are found too."""
    bgr = cv2.cvtColor(np.asarray(img.convert("RGB")), cv2.COLOR_RGB2BGR)
    H, W = bgr.shape[:2]
    boxes: list[list[int]] = []
    passes = [(min(1.0, MAX_SIDE / max(H, W)), None)]
    for k in (2.0, 3.0) if tiles else ():
        passes.append((k * passes[0][0], TILE))
    for scale, tile in passes:
        view = cv2.resize(bgr, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC) if scale != 1 else bgr
        vh, vw = view.shape[:2]
        tiles = [(0, 0, vw, vh)] if tile is None else [
            (x, y, min(vw, x + tile), min(vh, y + tile))
            for y in range(0, max(1, vh - tile // 4), tile - tile // 4)
            for x in range(0, max(1, vw - tile // 4), tile - tile // 4)
        ]
        for x0, y0, x1, y1 in tiles:
            for x, y, bw, bh in _run(view[y0:y1, x0:x1], score):
                boxes.append([max(0, int((x + x0) / scale)), max(0, int((y + y0) / scale)), int((x + x0 + bw) / scale), int((y + y0 + bh) / scale)])
    small = min_side * max(H, W)
    return _merge([b for b in boxes if max(b[2] - b[0], b[3] - b[1]) >= small])


def _merge(boxes: list[list[int]]) -> list[list[int]]:
    out: list[list[int]] = []
    for b in sorted(boxes, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]), reverse=True):
        if not any(_iou(b, o) > 0.3 or _inside(b, o) for o in out):
            out.append(b)
    return out


def _inside(a: list[int], b: list[int]) -> bool:
    return a[0] >= b[0] and a[1] >= b[1] and a[2] <= b[2] and a[3] <= b[3]


def _iou(a: list[int], b: list[int]) -> float:
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union else 0.0


def blur(img: Image.Image, boxes: list[list[int]]) -> Image.Image:
    out = img.convert("RGB").copy()
    for x0, y0, x1, y1 in boxes:
        pad = int(0.25 * max(x1 - x0, y1 - y0))
        box = (max(0, x0 - pad), max(0, y0 - pad), min(out.width, x1 + pad), min(out.height, y1 + pad))
        region = out.crop(box)
        radius = max(8, (box[2] - box[0]) // 4)
        out.paste(region.filter(ImageFilter.GaussianBlur(radius)), box)
    return out
