"""The input image as it may be shown: faces blurred, clue boxes drawn."""

from __future__ import annotations

import base64
import io
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from geosint import faces
from geosint.models import Result

BOX = "#22d3ee"  # a clue of a type with no colour of its own
TAG_DARK, TAG_LIGHT = "#020617", "#ffffff"

KIND_COLORS = {  # one colour per clue type: boxes on the photo, legend, dots in tables
    "text": "#ef4444",
    "landmark": "#3b82f6",
    "building": "#a855f7",
    "infrastructure": "#f59e0b",
    "road": "#f97316",
    "landuse": "#eab308",
    "vegetation": "#22c55e",
    "terrain": "#14b8a6",
    "water": "#06b6d4",
    "skyline": "#ec4899",
    "sky": "#93c5fd",
    "weather": "#e2e8f0",
    "shadow": "#94a3b8",
}


# one colour per clue ID on the photo, the same in the console and the report: C1 the first, then in turn
CLUE_COLORS = ("#ef4444", "#3b82f6", "#22c55e", "#f59e0b", "#a855f7", "#06b6d4", "#ec4899", "#84cc16",
               "#f97316", "#6366f1", "#14b8a6", "#eab308")


def clue_color(i: int) -> str:
    """The colour of clue C<i> (from 1)."""
    return CLUE_COLORS[(i - 1) % len(CLUE_COLORS)]


# one meaning per colour, the same in the console and the report
OUTCOME_COLORS = {"MATCH": "#22c55e", "CONFLICT": "#f87171", "NOT FOUND": "#94a3b8", "CAN'T CHECK": "#94a3b8"}
WHOLE_KINDS = ("sky", "weather", "shadow")  # about the whole image: a chip under the photo, never a box
WHOLE_AREA = 0.8  # a box covering more of the image than this is about the whole image


def clue_boxes(r: Result, sel: int = 1) -> tuple[list[dict], list[dict]]:
    """(boxes, whole-image clues) for the photo: id, label, outcome, colour, and x0, y0, x1, y1 as fractions.

    Boxes are clamped inside the photo. A clue about the whole image (weather, light, sky, or a box
    over most of it) gets no box: it is listed as a chip.
    """
    from geosint import signals

    rows = {x["clue"]: x for x in signals.rows(r) if x["clue"]}
    boxes, whole = [], []
    for i, c in enumerate(r.clues, start=1):
        row = rows.get(i)
        res = signals.outcome(row, sel) if row else "CAN'T CHECK"
        item = {"id": f"C{i}", "label": signals.what(c), "kind": c.kind, "outcome": res, "color": clue_color(i)}
        b = c.bbox
        if b:
            x0, y0, x1, y1 = (min(1.0, max(0.0, float(v))) for v in b)
            x0, x1 = min(x0, x1), max(x0, x1)
            y0, y1 = min(y0, y1), max(y0, y1)
            if (x1 - x0) * (y1 - y0) < WHOLE_AREA and x1 - x0 > 0.005 and y1 - y0 > 0.005 and c.kind not in WHOLE_KINDS:
                boxes.append({**item, "x0": x0, "y0": y0, "x1": x1, "y1": y1})
                continue
        whole.append(item)
    return boxes, whole


def tag_text(color: str) -> str:
    """Dark or light tag text, whichever reads better on the colour."""
    r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    return TAG_DARK if 0.299 * r + 0.587 * g + 0.114 * b > 140 else TAG_LIGHT


def kinds_shown(r: Result) -> list[str]:
    """Clue types that have a box on the photo, in the order of the legend."""
    have = {c.kind for c in r.clues if c.bbox}
    return [k for k in KIND_COLORS if k in have]


def safe_image(r: Result, max_side: int = 1400) -> Image.Image:
    with Image.open(r.input.path) as im:
        img = ImageOps.exif_transpose(im).convert("RGB")
    img = faces.blur(img, r.face_boxes)
    if max(img.size) > max_side:
        img.thumbnail((max_side, max_side))
    return img


def annotated(r: Result, kinds: set[str] | None = None, max_side: int = 1400, tag_px: int | None = None, sel: int = 1,
              only: set[str] | None = None) -> Image.Image:
    """The photo with a box in each clue's own colour and a solid C<n> tag outside each box.

    only: the clue IDs to draw (None: every box). Faces are blurred first.
    """
    img = safe_image(r, max_side)
    d = ImageDraw.Draw(img)
    w, h = img.size
    size = tag_px or max(15, round(max(w, h) / 60))
    lw = max(2, round(max(w, h) / 500))
    try:
        font = ImageFont.load_default(size=size)
    except TypeError:  # Pillow without scalable default font
        font = ImageFont.load_default()
    boxes, _ = clue_boxes(r, sel)
    boxes = [b for b in boxes if (kinds is None or b["kind"] in kinds) and (only is None or b["id"] in only)]
    for b in boxes:
        x0, y0, x1, y1 = b["x0"] * w, b["y0"] * h, b["x1"] * w, b["y1"] * h
        d.rectangle([x0, y0, x1, y1], outline=b["color"], width=lw)
    placed: list[tuple[float, float, float, float]] = []
    for b in boxes:  # tags last, outside the box, never on another tag
        tag = b["id"]
        bl, bt, br, bb = d.textbbox((0, 0), tag, font=font)
        pad = max(3, size // 4)
        tw, th = br - bl + 2 * pad, bb - bt + 2 * pad
        x0, y0, x1, y1 = b["x0"] * w, b["y0"] * h, b["x1"] * w, b["y1"] * h
        for tx, ty in ((x0, y0 - th - 2), (x0, y1 + 2), (x1 + 2, y0), (x0 - tw - 2, y0), (x0, y0)):
            tx, ty = min(max(0, tx), w - tw), min(max(0, ty), h - th)
            if not any(tx < px1 and tx + tw > px0 and ty < py1 and ty + th > py0 for px0, py0, px1, py1 in placed):
                break
        placed.append((tx, ty, tx + tw, ty + th))
        d.rectangle([tx, ty, tx + tw, ty + th], fill=b["color"])
        d.text((tx + pad - bl, ty + pad - bt), tag, fill=tag_text(b["color"]), font=font)
    return img


def to_data_uri(img: Image.Image, fmt: str = "JPEG") -> str:
    buf = io.BytesIO()
    img.save(buf, fmt, quality=85) if fmt == "JPEG" else img.save(buf, fmt)
    mime = "image/jpeg" if fmt == "JPEG" else "image/png"
    return f"data:{mime};base64," + base64.b64encode(buf.getvalue()).decode()


def png_uri(data: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(data).decode()


def save(r: Result, path: Path) -> None:
    annotated(r).save(path, quality=88)


SKYLINE_COLORS = ("#facc15", "#38bdf8", "#f472b6")


def skyline_overlays(img: Image.Image, fits: list[dict]) -> Image.Image:
    """The terrain horizons of the best skyline fits drawn on the photo, each with its label and correlation."""
    from PIL import ImageDraw

    out = img.convert("RGB").copy()
    d = ImageDraw.Draw(out)
    w, h = out.size
    lw = max(2, round(min(w, h) / 300))
    for k, f in enumerate(fits):
        col = SKYLINE_COLORS[k % len(SKYLINE_COLORS)]
        pts = [(x * w, y * h) for x, y in f["overlay"]]
        if len(pts) > 1:
            d.line(pts, fill=col, width=lw, joint="curve")
            lab = f"{f['label']} · r {f['r']:.2f}" if f.get("r") is not None else f["label"]
            x0, y0 = pts[0]
            d.rectangle([x0 + 4, max(0, y0 - 18 - 16 * k), x0 + 10 + 7 * len(lab), max(0, y0 - 18 - 16 * k) + 15], fill=(11, 15, 20))
            d.text((x0 + 7, max(0, y0 - 18 - 16 * k) + 1), lab, fill=col)
    return out
