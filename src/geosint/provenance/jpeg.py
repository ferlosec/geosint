"""JPEG encoder traces from quantization tables and chroma subsampling.

libjpeg (IJG) scales two fixed tables by one quality number. Pillow, GIMP, most web services and
most messaging apps write those tables. Camera firmware and Photoshop mostly do not. So: IJG tables
mean the last writer was general-purpose software, not a camera, whatever the EXIF says.
Tables: ITU-T T.81 Annex K. Scaling: IJG libjpeg jcparam.c jpeg_quality_scaling.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, JpegImagePlugin

LUMA = [
    16, 11, 10, 16, 24, 40, 51, 61, 12, 12, 14, 19, 26, 58, 60, 55,
    14, 13, 16, 24, 40, 57, 69, 56, 14, 17, 22, 29, 51, 87, 80, 62,
    18, 22, 37, 56, 68, 109, 103, 77, 24, 35, 55, 64, 81, 104, 113, 92,
    49, 64, 78, 87, 103, 121, 120, 101, 72, 92, 95, 98, 112, 100, 103, 99,
]
CHROMA = [
    17, 18, 24, 47, 99, 99, 99, 99, 18, 21, 26, 66, 99, 99, 99, 99,
    24, 26, 56, 99, 99, 99, 99, 99, 47, 66, 99, 99, 99, 99, 99, 99,
] + [99] * 32
SAMPLING = {0: "4:4:4", 1: "4:2:2", 2: "4:2:0"}


def ijg_table(base: list[int], quality: int) -> list[int]:
    q = max(1, min(100, quality))
    scale = 5000 // q if q < 50 else 200 - 2 * q
    return [max(1, min(255, (b * scale + 50) // 100)) for b in base]


@dataclass
class JpegTrace:
    is_jpeg: bool = False
    ijg_quality: int | None = None  # exact IJG match
    estimated_quality: int | None = None  # nearest IJG quality when tables are custom
    tables: int = 0
    subsampling: str = ""
    progressive: bool = False
    notes: list[str] = field(default_factory=list)

    @property
    def encoder(self) -> str:
        if not self.is_jpeg:
            return ""
        if self.ijg_quality is not None:
            return f"standard IJG tables, quality {self.ijg_quality}"
        return f"custom tables, nearest IJG quality {self.estimated_quality}"


def read(path: Path) -> JpegTrace:
    t = JpegTrace()
    try:
        with Image.open(path) as im:
            if not isinstance(im, JpegImagePlugin.JpegImageFile):
                return t
            t.is_jpeg = True
            qt = {k: list(v) for k, v in (im.quantization or {}).items()}
            t.tables = len(qt)
            t.subsampling = SAMPLING.get(JpegImagePlugin.get_sampling(im), "")
            t.progressive = bool(im.info.get("progressive") or im.info.get("progression"))
    except OSError:
        return t
    luma = qt.get(0)
    if not luma or len(luma) != 64:
        return t
    chroma = qt.get(1)
    best, err = None, None
    for q in range(1, 101):
        lt = ijg_table(LUMA, q)
        if lt == luma and (chroma is None or ijg_table(CHROMA, q) == chroma):
            t.ijg_quality = q
            break
        e = sum(abs(a - b) for a, b in zip(lt, luma, strict=True))
        if err is None or e < err:
            best, err = q, e
    if t.ijg_quality is None:
        t.estimated_quality = best
    return t


GRID_RATIO = 1.5  # a block-boundary phase this many times the median phase is a JPEG grid
GRID_LEAD = 1.25  # and this far above the next phase, so periodic texture is not taken for a grid
GRID_SIDE = 1024  # analysed window, centred


@dataclass
class Grid:
    phase_x: int  # column where 8x8 block boundaries fall, 0-7 (0 = aligned with the image edge)
    phase_y: int
    strength: float  # boundary energy at that phase over the median phase

    @property
    def shift(self) -> tuple[int, int]:
        """Pixels removed from the left and top edges since that compression (modulo 8)."""
        return (8 - self.phase_x) % 8, (8 - self.phase_y) % 8


def _phases(g, axis: int):
    import numpy as np

    d = np.abs(np.diff(g, axis=axis))
    # a step bigger than its neighbours: smooth gradients and object edges cancel out, block seams stay
    e = np.clip(d - 0.5 * (np.roll(d, 1, axis=axis) + np.roll(d, -1, axis=axis)), 0, None)
    prof = e.mean(axis=1 - axis)[1:-1]
    k = (np.arange(1, len(prof) + 1) + 1) % 8  # diff index i is the seam before pixel i+1
    p = np.array([prof[k == j].mean() for j in range(8)])
    med = float(np.median(p))
    return p / med if med > 0 else p * 0


def _peak(p) -> tuple[int, float] | None:
    order = sorted(range(8), key=lambda j: -p[j])
    top, second = order[0], order[1]
    if p[top] >= GRID_RATIO and p[top] >= GRID_LEAD * p[second]:
        return top, float(p[top])
    return None


def grid(img: Image.Image) -> Grid | None:
    """The strongest 8x8 JPEG block grid in the pixels, or None.

    Phase 0 on both axes: compressed as a JPEG at this framing. Any other phase: compressed, then
    cropped, then saved again at a higher quality. Blocking artefact grid method after Li, Yuan and
    Yu, "Passive detection of doctored JPEG image via block artifact grid extraction", Signal
    Processing 89(9), 2009. A heavier second compression hides the older grid: no grid is not proof
    of no crop.
    """
    import numpy as np

    g = np.asarray(img.convert("L"), dtype=np.float32)
    h, w = g.shape
    if min(h, w) < 64:
        return None
    y0, x0 = max(0, h // 2 - GRID_SIDE // 2) // 8 * 8, max(0, w // 2 - GRID_SIDE // 2) // 8 * 8
    g = g[y0 : y0 + GRID_SIDE, x0 : x0 + GRID_SIDE]
    px, py = _peak(_phases(g, 1)), _peak(_phases(g, 0))
    if px is None or py is None:
        return None
    return Grid(px[0], py[0], round(min(px[1], py[1]), 2))
