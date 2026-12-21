"""One evidence image: the photo with its clue boxes beside the map with the answer, the camera and its view.

Faces are hidden. The caption is the answer in one line: place, coordinates and radius, level, heading.
"""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from geosint import answer, views
from geosint.models import Result

HEIGHT = 560
PAD = 16
CAPTION = 64
BG = (11, 15, 20)
INK = (241, 245, 249)
MUTED = (148, 163, 184)


def _font(size: int):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow without a scalable default font
        return ImageFont.load_default()


def render(r: Result, offline: bool = False, extra_tiles: Path | None = None) -> bytes:
    """PNG bytes."""
    from geosint.report import annotate, maps

    photo = annotate.annotated(r, max_side=1400).convert("RGB")
    fits = views.skyline_fits(r)
    if fits:  # the terrain horizon of the best skyline fits, on the photo
        photo = annotate.skyline_overlays(photo, fits)
    photo = photo.resize((round(photo.width * HEIGHT / photo.height), HEIGHT))
    map_w = round(HEIGHT * 4 / 3)
    png = maps.render(r, width=map_w, height=HEIGHT, offline=offline, extra_tiles=extra_tiles, focus=True)
    mp = Image.open(io.BytesIO(png)).convert("RGB") if png else Image.new("RGB", (map_w, HEIGHT), (30, 41, 59))
    if not png:
        why = "Map tiles not available" if r.lat is not None else "No location"
        ImageDraw.Draw(mp).text((PAD, PAD), why, fill=MUTED, font=_font(15))
    w = PAD * 3 + photo.width + mp.width
    out = Image.new("RGB", (w, HEIGHT + PAD * 2 + CAPTION), BG)
    out.paste(photo, (PAD, PAD))
    out.paste(mp, (PAD * 2 + photo.width, PAD))
    a = answer.of(r)
    d = ImageDraw.Draw(out)
    d.text((PAD, HEIGHT + PAD * 2), a.title, fill=INK, font=_font(22))
    bits = []
    if a.lat is not None:
        bits.append(f"{a.lat:.6f}, {a.lon:.6f}")
    bits += a.chips
    cam = views.camera(r)
    if cam is not None:
        bits.append(f"camera from {cam['lines']} sight lines" if cam["lines"] else "camera from the skyline")
    bits.append(f"geosint {r.version} · sha256 {r.input.sha256[:12]}")
    d.text((PAD, HEIGHT + PAD * 2 + 30), " · ".join(bits), fill=MUTED, font=_font(15))
    buf = io.BytesIO()
    out.save(buf, "PNG", optimize=True)
    return buf.getvalue()
