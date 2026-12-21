"""DWT-DCT decoding against an encoder written from invisible-watermark's EmbedMaxDct (MIT)."""

import cv2
import numpy as np
import pywt
from PIL import Image

from geosint.provenance import generators, watermark


def _embed(bgr: np.ndarray, bits: list[int], scale: int = 36, block: int = 4) -> np.ndarray:
    row, col = bgr.shape[:2]
    yuv = cv2.cvtColor(bgr, cv2.COLOR_BGR2YUV).astype(np.float64)
    for channel in (1,):  # scales [0, 36, 36]: the reference loop covers channels 0 and 1
        ca, (h, v, d) = pywt.dwt2(yuv[: row // 4 * 4, : col // 4 * 4, channel], "haar")
        num = 0
        for i in range(ca.shape[0] // block):
            for j in range(ca.shape[1] // block):
                blk = ca[i * block : i * block + block, j * block : j * block + block]
                bit = bits[num % len(bits)]
                pos = np.argmax(abs(blk.flatten()[1:])) + 1
                a, b = pos // block, pos % block
                val = blk[a][b]
                if val >= 0.0:
                    blk[a][b] = (val // scale + 0.25 + 0.5 * bit) * scale
                else:
                    blk[a][b] = -1.0 * (abs(val) // scale + 0.25 + 0.5 * bit) * scale
                num += 1
        yuv[: row // 4 * 4, : col // 4 * 4, channel] = pywt.idwt2((ca, (v, h, d)), "haar")
    return cv2.cvtColor(np.clip(yuv, 0, 255).astype(np.uint8), cv2.COLOR_YUV2BGR)


def _photo(seed=0, size=(512, 512)):
    rng = np.random.default_rng(seed)
    base = cv2.GaussianBlur(rng.integers(0, 255, (*size, 3), dtype=np.uint8), (0, 0), 3)
    return base


def test_sdxl_payload_decoded():
    entry = next(w for w in generators.watermarks() if w["id"] == "sdxl")
    bits = watermark.payload_bits(entry)
    assert len(bits) == 48
    marked = _embed(_photo(), bits)
    img = Image.fromarray(cv2.cvtColor(marked, cv2.COLOR_BGR2RGB))
    hits = watermark.check(img)
    assert [h.id for h in hits] == ["sdxl"]
    assert hits[0].agreement >= 0.9


def test_unmarked_image_has_no_hit():
    img = Image.fromarray(cv2.cvtColor(_photo(7), cv2.COLOR_BGR2RGB))
    assert watermark.check(img) == []


def test_text_payload_bits():
    entry = next(w for w in generators.watermarks() if w["id"] == "sd1")
    assert len(watermark.payload_bits(entry)) == 8 * len("StableDiffusionV1")


def test_small_images_skipped():
    assert watermark.check(Image.new("RGB", (100, 100))) == []
