"""Small geodesy helpers."""

from __future__ import annotations

import math

R_EARTH = 6371008.8


def haversine(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R_EARTH * math.asin(min(1.0, math.sqrt(a)))


def destination(lat: float, lon: float, bearing_deg: float, dist_m: float) -> tuple[float, float]:
    d = dist_m / R_EARTH
    b = math.radians(bearing_deg)
    p1, l1 = math.radians(lat), math.radians(lon)
    p2 = math.asin(math.sin(p1) * math.cos(d) + math.cos(p1) * math.sin(d) * math.cos(b))
    l2 = l1 + math.atan2(math.sin(b) * math.sin(d) * math.cos(p1), math.cos(d) - math.sin(p1) * math.sin(p2))
    return math.degrees(p2), (math.degrees(l2) + 540) % 360 - 180


def circle(lat: float, lon: float, radius_m: float, n: int = 48) -> list[tuple[float, float]]:
    """Polygon ring (lon, lat) approximating a circle."""
    pts = [destination(lat, lon, 360 * i / n, radius_m) for i in range(n)]
    ring = [(lo, la) for la, lo in pts]
    return ring + [ring[0]]


def fmt_radius(m: float | None) -> str:
    if m is None:
        return ""
    if m >= 10000:
        return f"±{m / 1000:.0f} km"
    if m >= 1000:
        return f"±{m / 1000:.1f} km"
    return f"±{round(m / 10) * 10:.0f} m" if m >= 100 else f"±{m:.0f} m"


def links(lat: float, lon: float, heading: float | None = None) -> dict[str, str]:
    """Map links for a point. Street View opens the nearest panorama, facing `heading` when known."""
    ll = f"{lat:.6f},{lon:.6f}"
    sv = f"https://www.google.com/maps/@?api=1&map_action=pano&viewpoint={ll}"
    if heading is not None:
        sv += f"&heading={heading % 360:.0f}"
    return {
        "google_maps": f"https://www.google.com/maps?q={ll}",
        "openstreetmap": f"https://www.openstreetmap.org/?mlat={lat:.6f}&mlon={lon:.6f}&zoom=17",
        "street_view": sv,
        "google_earth_3d": f"https://earth.google.com/web/@{lat:.6f},{lon:.6f},0a,800d,35y,{0 if heading is None else heading % 360:.0f}h,60t,0r",
    }
