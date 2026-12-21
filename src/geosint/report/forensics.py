"""Pixel checks: error level analysis, noise consistency, copy-move. Aids for the analyst's eye, never a verdict.

Each runs on the photo's own pixels; face regions are blurred in every picture it returns and ignored
when points are matched. Settings: data/pixels.toml. The plain explanation of what each can and cannot
show is in strings.PIXEL_CHECKS.
"""

from __future__ import annotations

import io
import math

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter

from geosint import faces, refdata


def settings() -> dict:
    return refdata.load("pixels.toml")


def ela(img: Image.Image, face_boxes: list | None = None, quality: int | None = None) -> Image.Image:
    """Re-save at a fixed JPEG quality and amplify the difference."""
    quality = quality or int(settings()["ela"]["quality"])
    rgb = img.convert("RGB")
    buf = io.BytesIO()
    rgb.save(buf, "JPEG", quality=quality)
    buf.seek(0)
    diff = ImageChops.difference(rgb, Image.open(buf).convert("RGB"))
    peak = max(hi for _, hi in diff.getextrema()) or 1
    out = diff.point(lambda v: min(255, int(v * 255 / peak)))
    out = out.filter(ImageFilter.MaxFilter(3))
    # face outlines remain readable in ELA: blur them here too
    return faces.blur(out, face_boxes or [])


def _scaled(img: Image.Image, face_boxes: list | None, max_side: int) -> tuple[Image.Image, list]:
    rgb = img.convert("RGB")
    k = min(1.0, max_side / max(rgb.size))
    if k < 1.0:
        rgb = rgb.resize((round(rgb.width * k), round(rgb.height * k)), Image.LANCZOS)
    return rgb, [[round(v * k) for v in b] for b in (face_boxes or [])]


def noise(img: Image.Image, face_boxes: list | None = None) -> tuple[Image.Image, dict]:
    """Noise level per block against the photo's median. Returns (map over the photo, numbers)."""
    import cv2

    s = settings()["noise"]
    rgb, boxes = _scaled(img, face_boxes, int(s["max_side"]))
    g = np.asarray(rgb.convert("L"), np.uint8)
    gf = g.astype(np.float32)
    # Immerkaer: a kernel blind to flat areas and straight ramps leaves mostly noise; edge pixels are left out
    lap = np.abs(cv2.filter2D(gf, -1, np.array([[1, -2, 1], [-2, 4, -2], [1, -2, 1]], np.float32)))
    grad = np.hypot(cv2.Sobel(gf, cv2.CV_32F, 1, 0), cv2.Sobel(gf, cv2.CV_32F, 0, 1))
    flat = grad <= np.percentile(grad, float(s["flat_percentile"]))
    b = int(s["block"])
    nh, nw = g.shape[0] // b, g.shape[1] // b
    if nh < 2 or nw < 2:
        return faces.blur(rgb, boxes), {"blocks": 0}

    def blocks(a):
        return a[: nh * b, : nw * b].reshape(nh, b, nw, b).swapaxes(1, 2).reshape(nh, nw, b * b)

    lb, fb = blocks(lap), blocks(flat)
    n_flat = fb.sum(axis=2)
    sigma = math.sqrt(math.pi / 2) / 6 * (lb * fb).sum(axis=2) / np.maximum(n_flat, 1)
    level = g[: nh * b, : nw * b].reshape(nh, b, nw, b).mean(axis=(1, 3))
    lo = float(s["min_level"])
    valid = (level > lo) & (level < 255 - lo) & (sigma > 0) & (n_flat >= float(s["min_flat_share"]) * b * b)
    for x0, y0, x1, y1 in boxes:  # faces are not measured
        valid[max(0, y0 // b): y1 // b + 1, max(0, x0 // b): x1 // b + 1] = False
    if not valid.any():
        return faces.blur(rgb, boxes), {"blocks": int(nh * nw), "measured": 0}
    ref = float(np.median(sigma[valid]))
    ratio = np.zeros_like(sigma)
    ratio[valid] = np.log2(np.maximum(sigma[valid], 1e-6) / max(ref, 1e-6))
    odd = valid & (np.abs(ratio) >= math.log2(float(s["odd_ratio"])))
    base = faces.blur(rgb, boxes).convert("L").convert("RGB")
    over = Image.new("RGBA", base.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(over)
    shown = math.log2(float(s["odd_ratio"])) / 2  # blocks nearer the median than this are left clear
    for i in range(nh):
        for j in range(nw):
            if not valid[i, j] or abs(ratio[i, j]) < shown:
                continue
            a = int(min(1.0, abs(ratio[i, j]) / (2 * math.log2(float(s["odd_ratio"])))) * 190)
            col = (239, 68, 68, a) if ratio[i, j] > 0 else (56, 189, 248, a)  # red: noisier, blue: quieter
            d.rectangle([j * b, i * b, (j + 1) * b - 1, (i + 1) * b - 1], fill=col)
    out = Image.alpha_composite(base.convert("RGBA"), over).convert("RGB")
    return out, {"blocks": int(nh * nw), "measured": int(valid.sum()), "median_sigma": round(ref, 2),
                 "noisier": int((odd & (ratio > 0)).sum()), "quieter": int((odd & (ratio < 0)).sum()),
                 "share_odd": round(float(odd.sum()) / float(valid.sum()), 3), "block_px": b, "odd_ratio": float(s["odd_ratio"])}


def copy_move(img: Image.Image, face_boxes: list | None = None) -> tuple[Image.Image, dict]:
    """Patches that appear twice in the photo: keypoints matched to other keypoints, grouped by their shift."""
    import cv2

    s = settings()["copy_move"]
    rgb, boxes = _scaled(img, face_boxes, int(s["max_side"]))
    g = np.asarray(rgb.convert("L"), np.uint8)
    mask = np.full(g.shape, 255, np.uint8)
    for x0, y0, x1, y1 in boxes:  # faces are not matched
        mask[max(0, y0): y1, max(0, x0): x1] = 0
    orb = cv2.ORB_create(nfeatures=int(s["features"]))
    kp, des = orb.detectAndCompute(g, mask)
    groups: dict[tuple[int, int], list] = {}
    if des is not None and len(kp) >= 3:
        for m in cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(des, des, k=3):
            if len(m) < 3:
                continue
            best, nxt = m[1], m[2]  # m[0] is the point itself
            if best.distance > float(s["max_hamming"]) or best.distance > float(s["ratio"]) * max(nxt.distance, 1):
                continue
            p, q = kp[best.queryIdx].pt, kp[best.trainIdx].pt
            if math.hypot(q[0] - p[0], q[1] - p[1]) < float(s["min_shift_px"]):
                continue
            if (q[0], q[1]) < (p[0], p[1]):
                p, q = q, p
            bin_ = float(s["shift_bin_px"])
            key = (round((q[0] - p[0]) / bin_), round((q[1] - p[1]) / bin_))
            pair = (round(p[0], 1), round(p[1], 1), round(q[0], 1), round(q[1], 1))
            if pair not in groups.setdefault(key, []):
                groups[key].append(pair)
    found = sorted(([k, v] for k, v in groups.items() if len(v) >= int(s["min_pairs"])), key=lambda kv: -len(kv[1]))
    out = faces.blur(rgb, boxes)
    d = ImageDraw.Draw(out)
    cols = ((250, 204, 21), (56, 189, 248), (244, 114, 182), (34, 197, 94), (249, 115, 22))
    lw = max(1, round(max(out.size) / 800))
    for n, (_, pairs) in enumerate(found):
        c = cols[n % len(cols)]
        for x0, y0, x1, y1 in pairs:
            d.line([x0, y0, x1, y1], fill=c, width=lw)
            for x, y in ((x0, y0), (x1, y1)):
                d.ellipse([x - 3 * lw, y - 3 * lw, x + 3 * lw, y + 3 * lw], outline=c, width=lw)
    bin_ = float(s["shift_bin_px"])
    return out, {"keypoints": len(kp), "groups": [{"pairs": len(v), "shift_px": [round(k[0] * bin_), round(k[1] * bin_)]} for k, v in found],
                 "min_pairs": int(s["min_pairs"])}
