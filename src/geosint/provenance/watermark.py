"""Decode DWT-DCT invisible watermarks (the imwatermark 'dwtDct' method) for known payloads.

Same arithmetic as invisible-watermark's EmbedMaxDct.decode: Haar DWT of the U channel,
4x4 blocks of the approximation band, largest non-DC coefficient modulo scale 36.
Payloads come from data/generators.toml. SynthID and other proprietary marks cannot be
checked offline.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np
import pywt
from PIL import Image

from geosint.provenance import generators

SCALES = (0, 36, 36)
BLOCK = 4
MATCH = 0.90  # fraction of bits that must agree
MIN_SIDE = 256  # the reference pipelines refuse to embed below this size


@dataclass
class WatermarkHit:
    id: str
    generator: str
    vendor: str
    agreement: float
    bits: int
    source: str


def payload_bits(entry: dict) -> list[int]:
    if entry.get("bits"):
        return [int(c) for c in entry["bits"]]
    data = entry["text"].encode("utf-8")
    return [int(b) for b in np.unpackbits(np.frombuffer(data, dtype=np.uint8))]


def _scores(bgr: np.ndarray, wm_len: int) -> np.ndarray:
    row, col = bgr.shape[:2]
    yuv = cv2.cvtColor(bgr, cv2.COLOR_BGR2YUV)
    sums = np.zeros(wm_len)
    counts = np.zeros(wm_len)
    for channel in range(2):
        scale = SCALES[channel]
        if scale <= 0:
            continue
        ca, _ = pywt.dwt2(yuv[: row // 4 * 4, : col // 4 * 4, channel], "haar")
        r, c = ca.shape[0] // BLOCK, ca.shape[1] // BLOCK
        blocks = ca[: r * BLOCK, : c * BLOCK].reshape(r, BLOCK, c, BLOCK).swapaxes(1, 2)
        flat = blocks.reshape(r * c, BLOCK * BLOCK)
        pos = np.argmax(np.abs(flat[:, 1:]), axis=1) + 1
        vals = np.abs(flat[np.arange(flat.shape[0]), pos])
        bits = ((vals % scale) > 0.5 * scale).astype(float)
        idx = np.arange(bits.size) % wm_len
        sums += np.bincount(idx, weights=bits, minlength=wm_len)
        counts += np.bincount(idx, minlength=wm_len)
    return sums / np.maximum(counts, 1)


def decode_bits(img: Image.Image, wm_len: int) -> list[int]:
    bgr = cv2.cvtColor(np.asarray(img.convert("RGB")), cv2.COLOR_RGB2BGR)
    return [int(s * 255 > 127) for s in _scores(bgr, wm_len)]


def check(img: Image.Image) -> list[WatermarkHit]:
    if min(img.size) < MIN_SIDE:
        return []
    hits = []
    for entry in generators.watermarks():
        if entry.get("method") != "dwtDct":
            continue
        want = payload_bits(entry)
        got = decode_bits(img, len(want))
        agree = sum(a == b for a, b in zip(want, got, strict=True)) / len(want)
        if agree >= MATCH:
            hits.append(
                WatermarkHit(entry["id"], entry["generator"], entry["vendor"], round(agree, 3), len(want), entry["source"])
            )
    return hits
