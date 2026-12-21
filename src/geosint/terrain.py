"""Terrain around a point for the 3D view: AWS Terrain Tiles (terrarium) elevation draped with Esri imagery.

Tiles are cached under the cache directory like every other response (30 days, offline mode reads only
the cache). A 3x3 block of tiles centred on the point gives the mesh and the texture.
"""

from __future__ import annotations

import hashlib
import io
import math
import time
from dataclasses import dataclass

import numpy as np
from PIL import Image

from geosint import config
from geosint.net import Net, OfflineMiss

ELEVATION = "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png"
IMAGERY = "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"
TILE = 256
EARTH = 40075016.686


@dataclass
class Terrain:
    lat: float
    lon: float
    zoom: int
    size_m: float  # edge length of the square
    heights: np.ndarray  # metres, rows north to south
    texture: bytes  # JPEG of the same square
    origin: tuple[float, float]  # lat, lon of the north-west corner

    def local(self, lat: float, lon: float) -> tuple[float, float]:
        """Metres east and north of the centre."""
        x = (lon - self.lon) * math.cos(math.radians(self.lat)) * EARTH / 360
        y = (lat - self.lat) * EARTH / 360
        return x, y

    def height_at(self, lat: float, lon: float) -> float:
        x, y = self.local(lat, lon)
        n = self.heights.shape[0]
        col = int(round((x / self.size_m + 0.5) * (n - 1)))
        row = int(round((0.5 - y / self.size_m) * (n - 1)))
        if 0 <= row < n and 0 <= col < n:
            return float(self.heights[row, col])
        return float(np.median(self.heights))


def zoom_for(radius_m: float | None) -> int:
    """Zoom whose 3x3 block covers about four times the radius."""
    want = max(600.0, 4 * (radius_m or 500.0))
    z = int(math.floor(math.log2(EARTH * 3 / want)))
    return max(10, min(15, z))


def _tile_xy(lat: float, lon: float, z: int) -> tuple[float, float]:
    n = 2**z
    x = (lon + 180) / 360 * n
    y = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n
    return x, y


def _latlon(x: float, y: float, z: int) -> tuple[float, float]:
    n = 2**z
    lon = x / n * 360 - 180
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / n))))
    return lat, lon


def _cached(net: Net, url: str) -> bytes:
    path = config.cache_dir() / "tiles" / (hashlib.sha256(url.encode()).hexdigest()[:24] + ".bin")
    if path.is_file() and (net.offline or time.time() - path.stat().st_mtime < net.cache_days * 86400):
        return path.read_bytes()
    if net.offline:
        raise OfflineMiss(url)
    data, _ = net.get_bytes(url, engine="terrain")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return data


def _mosaic(net: Net, template: str, x0: int, y0: int, z: int) -> Image.Image:
    out = Image.new("RGB", (3 * TILE, 3 * TILE))
    for dy in range(3):
        for dx in range(3):
            tile = Image.open(io.BytesIO(_cached(net, template.format(z=z, x=x0 + dx, y=y0 + dy)))).convert("RGB")
            out.paste(tile.resize((TILE, TILE)), (dx * TILE, dy * TILE))
    return out


def load(net: Net, lat: float, lon: float, radius_m: float | None = None, grid: int = 96) -> Terrain:
    z = zoom_for(radius_m)
    fx, fy = _tile_xy(lat, lon, z)
    x0, y0 = int(fx) - 1, int(fy) - 1
    # the 3x3 block, cropped to the largest square centred on the point
    px, py = (fx - x0) * TILE, (fy - y0) * TILE
    half = int(min(px, py, 3 * TILE - px, 3 * TILE - py))
    box = (int(px) - half, int(py) - half, int(px) + half, int(py) + half)
    elev = np.asarray(_mosaic(net, ELEVATION, x0, y0, z).crop(box), dtype=np.float64)
    heights = elev[..., 0] * 256 + elev[..., 1] + elev[..., 2] / 256 - 32768
    img = Image.fromarray(heights.astype(np.float32), mode="F").resize((grid, grid), Image.BILINEAR)
    tex = _mosaic(net, IMAGERY, x0, y0, z).crop(box)
    buf = io.BytesIO()
    tex.save(buf, "JPEG", quality=85)
    m_per_px = EARTH * math.cos(math.radians(lat)) / (TILE * 2**z)
    nw = _latlon(x0 + box[0] / TILE, y0 + box[1] / TILE, z)
    return Terrain(lat, lon, z, 2 * half * m_per_px, np.asarray(img), buf.getvalue(), nw)


def mesh(t: Terrain, scale: float, exaggeration: float = 1.5) -> list[list[list[float]]]:
    """Grid of [x, y, z] in scene units for ui.scene.texture: rows north to south, x east, z up."""
    n = t.heights.shape[0]
    base = float(np.min(t.heights))
    rows = []
    for r in range(n):
        y = (0.5 - r / (n - 1)) * t.size_m * scale
        rows.append([[(c / (n - 1) - 0.5) * t.size_m * scale, y, (float(t.heights[r, c]) - base) * scale * exaggeration] for c in range(n)])
    return rows
