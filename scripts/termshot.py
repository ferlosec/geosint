"""Render a recorded rich Console to PNG with a monospace font, like a terminal screenshot.

Used by scripts/screenshots.py. Needs a monospace TTF with box-drawing glyphs (DejaVu Sans Mono).
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from rich.console import Console
from rich.segment import Segment

BG = (13, 17, 23)
FG = (201, 209, 217)
FONTS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/Library/Fonts/DejaVuSansMono.ttf",
    "C:/Windows/Fonts/consola.ttf",
]


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    for f in FONTS:
        p = Path(f.replace("SansMono.ttf", "SansMono-Bold.ttf") if bold else f)
        if p.is_file():
            return ImageFont.truetype(str(p), size)
    return ImageFont.load_default()


def _rgb(color, console: Console, default):
    if color is None or color.is_default:
        return default
    t = color.get_truecolor(foreground=True)
    return (t.red, t.green, t.blue)


# box-drawing glyphs drawn as lines so they meet across cells: direction -> 1 single, 2 double
BOX = {
    "─": {"l": 1, "r": 1}, "│": {"u": 1, "d": 1}, "┤": {"u": 1, "d": 1, "l": 1}, "├": {"u": 1, "d": 1, "r": 1},
    "═": {"l": 2, "r": 2}, "║": {"u": 2, "d": 2}, "╔": {"r": 2, "d": 2}, "╗": {"l": 2, "d": 2},
    "╚": {"u": 2, "r": 2}, "╝": {"u": 2, "l": 2}, "╟": {"u": 2, "d": 2, "r": 1}, "╢": {"u": 2, "d": 2, "l": 1},
    "╤": {"l": 2, "r": 2, "d": 1}, "╧": {"l": 2, "r": 2, "u": 1},
}


def _box(d: ImageDraw.ImageDraw, ch: str, x0: int, y0: int, cw: int, lh: int, fg) -> bool:
    if ch == "█":
        d.rectangle([x0, y0, x0 + cw - 1, y0 + lh - 1], fill=fg)
        return True
    if ch in "▀▄":
        half = lh // 2
        top = ch == "▀"
        d.rectangle([x0, y0 if top else y0 + half, x0 + cw - 1, (y0 + half - 1) if top else (y0 + lh - 1)], fill=fg)
        return True
    dirs = BOX.get(ch)
    if not dirs:
        return False
    cx, cy, g = x0 + cw // 2, y0 + lh // 2, max(2, cw // 4)
    ends = {"l": (x0, cy), "r": (x0 + cw - 1, cy), "u": (cx, y0), "d": (cx, y0 + lh - 1)}
    for k, kind in dirs.items():
        ex, ey = ends[k]
        offs = (0,) if kind == 1 else (-g // 2 - 1, g // 2 + 1)
        for o in offs:
            if k in "lr":
                d.line([(cx, cy + o), (ex, ey + o)], fill=fg, width=1)
            else:
                d.line([(cx + o, cy), (ex + o, ey)], fill=fg, width=1)
    if len(dirs) == 2 and all(v == 2 for v in dirs.values()) and set(dirs) not in ({"l", "r"}, {"u", "d"}):
        # double corner: close the gap where the parallel lines meet
        o = g // 2 + 1
        d.rectangle([cx - o, cy - o, cx + o, cy + o], outline=fg)
    return True


def render(console: Console, out: Path, size: int = 15, pad: int = 18) -> None:
    lines = list(Segment.split_lines(console._record_buffer))  # noqa: SLF001 - recorded output
    regular, bold = _font(size), _font(size, True)
    cw = regular.getbbox("M")[2]
    lh = int(size * 1.32)
    width = max((sum(s.cell_length for s in ln) for ln in lines), default=1)
    img = Image.new("RGB", (pad * 2 + cw * width, pad * 2 + lh * len(lines)), BG)
    d = ImageDraw.Draw(img)
    for y, ln in enumerate(lines):
        x = 0
        for seg in ln:
            st = seg.style
            fg = _rgb(st.color, console, FG) if st else FG
            if st and st.dim:
                fg = tuple(int(c * 0.6 + b * 0.4) for c, b in zip(fg, BG, strict=True))
            if st and st.bgcolor and not st.bgcolor.is_default:
                bg = _rgb(st.bgcolor, console, BG)
                d.rectangle([pad + x * cw, pad + y * lh, pad + (x + seg.cell_length) * cw, pad + (y + 1) * lh], fill=bg)
            font = bold if st and st.bold else regular
            for i, ch in enumerate(seg.text):
                if ch != " " and not _box(d, ch, pad + (x + i) * cw, pad + y * lh, cw, lh, fg):
                    d.text((pad + (x + i) * cw, pad + y * lh + 1), ch, font=font, fill=fg)
            x += seg.cell_length
    img.save(out, optimize=True)
