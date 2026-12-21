"""Static maps with staticmap and OpenStreetMap tiles. Tiles are cached on disk.

Tile usage policy: https://operations.osmfoundation.org/policies/tiles/ . Attribution is drawn on
every map: "© OpenStreetMap contributors".
"""

from __future__ import annotations

import io
import threading
from pathlib import Path

import httpx
from PIL import Image, ImageDraw
from staticmap import CircleMarker, Line, Polygon, StaticMap

from geosint import config
from geosint.geo import circle
from geosint.models import MATCH, Result

TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
ATTRIBUTION = "© OpenStreetMap contributors"
_lock = threading.Lock()

COLORS = ["#c0392b", "#2c3e50", "#7f8c8d", "#95a5a6", "#bdc3c7"]


class CachedMap(StaticMap):
    def __init__(self, *a, tile_dirs: list[Path], offline: bool = False, **kw):
        super().__init__(*a, url_template=TILE_URL, headers={"User-Agent": config.USER_AGENT}, tile_request_timeout=20, **kw)
        self.tile_dirs = tile_dirs
        self.offline = offline

    def get(self, url, **kwargs):  # noqa: D401 - staticmap hook
        z, x, y = url.rsplit("/", 3)[-3:]
        rel = Path(z) / x / y
        for d in self.tile_dirs:
            p = d / rel
            if p.is_file():
                return 200, p.read_bytes()
        if self.offline:
            return 404, None
        with _lock:  # one tile at a time: OSM policy
            r = httpx.get(url, headers=self.headers, timeout=20, follow_redirects=True)
        if r.status_code == 200:
            out = self.tile_dirs[-1] / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(r.content)
        return r.status_code, r.content

    def _draw_features(self, image):
        """Areas and lines first, markers on top: staticmap draws polygons last, over the markers."""
        markers = self.markers
        self.markers = []
        super()._draw_features(image)
        lines, polygons = self.lines, self.polygons
        self.lines, self.polygons, self.markers = [], [], markers
        try:
            super()._draw_features(image)
        finally:
            self.lines, self.polygons = lines, polygons


def tile_dirs(extra: Path | None = None) -> list[Path]:
    dirs = [extra] if extra else []
    return dirs + [config.cache_dir() / "tiles"]


def render(r: Result, width: int = 760, height: int = 420, offline: bool = False, extra_tiles: Path | None = None,
           focus: bool = False) -> bytes | None:
    """PNG bytes, or None when there is nothing to draw or tiles are unavailable.
    focus: the answer alone, zoomed to its radius."""
    shown = r.candidates[: 1 if focus else 5]
    pts = [(c.lon, c.lat) for c in shown]
    if r.claim and r.claim.lat is not None and not focus:
        pts.append((r.claim.lon, r.claim.lat))
    if not pts:
        return None
    m = CachedMap(width, height, padding_x=40, padding_y=40, tile_dirs=tile_dirs(extra_tiles), offline=offline)
    best = r.candidates[0] if r.candidates else None
    if best and r.radius_m and r.lat is not None:
        ring = circle(r.lat, r.lon, r.radius_m)
        m.add_polygon(Polygon(ring, "#c0392b33", "#c0392b"))
    for i, c in enumerate(shown):
        color = COLORS[min(i, len(COLORS) - 1)]
        if i and c.radius_m:
            m.add_line(Line(circle(c.lat, c.lon, c.radius_m), color + "99", 1))
        m.add_marker(CircleMarker((c.lon, c.lat), "white", 14))
        m.add_marker(CircleMarker((c.lon, c.lat), color, 10))
    from geosint import views
    from geosint.report.annotate import clue_color
    from geosint.verify import camera

    if focus and best is not None:  # each map feature found, in the colour of its box in the photo
        seen = set()
        for e in r.evidence:
            d = e.detail or {}
            if e.result != MATCH or 1 not in e.candidates or d.get("lat") is None or e.engine in ("camera", "geocode"):
                continue
            ids = [i for i in d.get("clues") or [] if isinstance(i, int)]
            key = (round(d["lat"], 5), round(d["lon"], 5))
            if not ids or key in seen:
                continue
            seen.add(key)
            m.add_marker(CircleMarker((d["lon"], d["lat"]), "#0b0f14", 11))
            m.add_marker(CircleMarker((d["lon"], d["lat"]), clue_color(ids[0]), 7))

    cam = views.camera(r)
    if cam is not None:  # where the camera stood and what it saw
        reach = max(cam["radius_m"] * 4, 250.0)
        m.add_polygon(Polygon([(lo, la) for la, lo in camera.wedge(cam["lat"], cam["lon"], cam["heading"], cam["fov"], reach)],
                              "#facc1533", "#facc15"))
        m.add_marker(CircleMarker((cam["lon"], cam["lat"]), "#0b0f14", 12))
        m.add_marker(CircleMarker((cam["lon"], cam["lat"]), "#facc15", 8))
    if r.claim and r.claim.lat is not None and not focus:
        m.add_marker(CircleMarker((r.claim.lon, r.claim.lat), "white", 14))
        m.add_marker(CircleMarker((r.claim.lon, r.claim.lat), "#8e44ad", 10))
    try:
        zoom = None
        if focus and r.radius_m:
            zoom = _zoom_for(r.radius_m, r.lat or 0.0, min(width, height))
        elif len(pts) == 1 or _span_small(pts):
            zoom = 16 if (r.radius_m or 0) < 400 else 14
        img = m.render(zoom=zoom)
    except Exception:  # noqa: BLE001 - tiles missing offline or tile server refused
        return None
    _attribute(img)
    _labels(img, m, r, len(shown))
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "PNG", optimize=True)
    return buf.getvalue()


def _span_small(pts) -> bool:
    lons = [p[0] for p in pts]
    lats = [p[1] for p in pts]
    return max(lons) - min(lons) < 0.002 and max(lats) - min(lats) < 0.002


def _attribute(img: Image.Image) -> None:
    d = ImageDraw.Draw(img)
    tw = d.textlength(ATTRIBUTION)
    w, h = img.size
    d.rectangle([w - tw - 10, h - 16, w, h], fill=(255, 255, 255, 220))
    d.text((w - tw - 5, h - 14), ATTRIBUTION, fill=(40, 40, 40))


def _zoom_for(radius_m: float, lat: float, px: int) -> int:
    """The closest zoom at which the radius circle fills about a third of the shorter side."""
    import math

    for z in range(18, 2, -1):
        m_per_px = 156543.03 * math.cos(math.radians(lat)) / 2**z
        if radius_m * 2 / m_per_px <= px / 2:
            return z
    return 3


def _labels(img: Image.Image, m: StaticMap, r: Result, n: int = 5) -> None:
    d = ImageDraw.Draw(img)
    for i, c in enumerate(r.candidates[:n], start=1):
        x = m._x_to_px(_lon_x(c.lon, m.zoom))
        y = m._y_to_px(_lat_y(c.lat, m.zoom))
        if 0 <= x < img.width and 0 <= y < img.height:
            d.rectangle([x + 8, y - 8, x + 20, y + 6], fill=(255, 255, 255))
            d.text((x + 10, y - 7), str(i), fill=(20, 20, 20))


def _lon_x(lon, zoom):
    from staticmap.staticmap import _lon_to_x

    return _lon_to_x(lon, zoom)


def _lat_y(lat, zoom):
    from staticmap.staticmap import _lat_to_y

    return _lat_to_y(lat, zoom)
