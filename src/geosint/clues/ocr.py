"""Text read from the image itself, with a box around every phrase.

Needs RapidOCR, installed with geosint. Without it the step is skipped and the text
the AI model read is used alone. The reader runs on this machine; no image leaves it.

The image is read whole and again as four overlapping quarters, so that small signs are found too.
Words on one line that sit next to each other are joined into one phrase.
"""

from __future__ import annotations

import importlib.util
import unicodedata
from dataclasses import dataclass

import numpy as np
from PIL import Image

from geosint import text

MAX_SIDE = 1600  # the longer side of what the reader gets
MIN_SCORE = 0.6  # reader confidence a phrase needs
MIN_CHARS = 2  # letters or digits a phrase needs
SAME = 0.5  # box overlap above which two reads are the same text (whole image and a quarter)
INSIDE = 0.7  # share of a box inside another above which it is the same text
EDGE = 0.01  # a read this close to the inner edge of a quarter may be cut off there
GAP = 1.0  # two boxes on one line join when the gap is at most this many text heights
LINE = 0.5  # and their centres differ in height by at most this share of the text height
MAX_PHRASES = 40
_engine = None


@dataclass
class Found:
    text: str
    box: list[float]  # x0, y0, x1, y1, fractions of width and height
    score: float


def available() -> bool:
    return importlib.util.find_spec("rapidocr") is not None


def _reader():
    global _engine
    if _engine is None:
        from rapidocr import RapidOCR

        _engine = RapidOCR(params={"Global.log_level": "critical"})
    return _engine


def _read(img: Image.Image) -> list[Found]:
    """One pass of the reader over one image. Boxes are fractions of that image."""
    view = img.convert("RGB")
    view.thumbnail((MAX_SIDE, MAX_SIDE))
    result = _reader()(np.asarray(view)[:, :, ::-1])
    if result.boxes is None:
        return []
    out = []
    for quad, raw, score in zip(result.boxes.tolist(), result.txts, result.scores, strict=True):
        xs, ys = [p[0] for p in quad], [p[1] for p in quad]
        out.append(Found(str(raw), [min(xs) / view.width, min(ys) / view.height, max(xs) / view.width, max(ys) / view.height], float(score)))
    return out


def normalise(s: str) -> str:
    """One form for the same text: Unicode NFKC, single spaces, no stray marks at the ends."""
    s = " ".join(unicodedata.normalize("NFKC", s).split())
    return s.strip(" .,;:|_-~'\"`")


def _iou(a: list[float], b: list[float]) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - ix * iy
    return ix * iy / union if union > 0 else 0.0


def _inside(a: list[float], b: list[float]) -> float:
    """Share of box a that lies in box b."""
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    area = (a[2] - a[0]) * (a[3] - a[1])
    return ix * iy / area if area > 0 else 0.0


def dedupe(found: list[Found]) -> list[Found]:
    """The whole image and a quarter read the same sign twice: keep one read, the most trusted.

    A read that lies inside a kept one is the same text. A longer read that holds a kept one,
    words included, replaces it: one pass may see a phrase where the other saw its words.
    """
    out: list[Found] = []
    for f in sorted(found, key=lambda f: -f.score):
        held = [o for o in out if _inside(o.box, f.box) >= INSIDE]
        whole = text.fold(f.text)
        if held and all(text.fold(o.text) in whole and len(text.fold(o.text)) < len(whole) for o in held):
            out = [o for o in out if o not in held] + [f]  # the phrase its kept words belong to
        elif not held and not any(_iou(f.box, o.box) >= SAME or _inside(f.box, o.box) >= INSIDE for o in out):
            out.append(f)
    return out


def join(found: list[Found]) -> list[Found]:
    """Boxes on one line, next to each other, become one phrase in reading order (left to right)."""
    rows = sorted(found, key=lambda f: (f.box[1] + f.box[3], f.box[0]))
    out: list[Found] = []
    used: set[int] = set()
    for i, a in enumerate(rows):
        if i in used:
            continue
        cur = Found(a.text, list(a.box), a.score)
        grew = True
        while grew:
            grew = False
            for j, b in enumerate(rows):
                if j in used or j == i:
                    continue
                h = max(cur.box[3] - cur.box[1], b.box[3] - b.box[1])
                same_line = abs((cur.box[1] + cur.box[3]) - (b.box[1] + b.box[3])) / 2 <= LINE * h
                alike = min(cur.box[3] - cur.box[1], b.box[3] - b.box[1]) >= 0.6 * h
                gap = max(b.box[0] - cur.box[2], cur.box[0] - b.box[2])
                if same_line and alike and gap <= GAP * h:
                    left, right = (cur, b) if cur.box[0] <= b.box[0] else (b, cur)
                    cur = Found(f"{left.text} {right.text}",
                                [min(cur.box[0], b.box[0]), min(cur.box[1], b.box[1]), max(cur.box[2], b.box[2]), max(cur.box[3], b.box[3])],
                                min(cur.score, b.score))
                    used.add(j)
                    grew = True
        used.add(i)
        out.append(cur)
    return out


def read(img: Image.Image, tiles: list[tuple[float, float, float, float]]) -> list[Found]:
    """Phrases in the image, best first. tiles: crops as fractions of the image, read after the whole."""
    found = _read(img)
    w, h = img.size
    for x0, y0, x1, y1 in tiles:
        for f in _read(img.crop((round(x0 * w), round(y0 * h), round(x1 * w), round(y1 * h)))):
            b = f.box
            cut = ((x0 > 0 and b[0] <= EDGE) or (x1 < 1 and b[2] >= 1 - EDGE)
                   or (y0 > 0 and b[1] <= EDGE) or (y1 < 1 and b[3] >= 1 - EDGE))
            if cut:  # the quarters overlap and the whole image was read too, so the full text is in another pass
                continue
            found.append(Found(f.text, [x0 + b[0] * (x1 - x0), y0 + b[1] * (y1 - y0), x0 + b[2] * (x1 - x0), y0 + b[3] * (y1 - y0)], f.score))
    kept = []
    for f in found:
        t = normalise(f.text)
        if f.score >= MIN_SCORE and sum(ch.isalnum() for ch in t) >= MIN_CHARS:
            kept.append(Found(t, f.box, f.score))
    out = join(dedupe(kept))
    return sorted(out, key=lambda f: -f.score)[:MAX_PHRASES]
