"""Sun diagram as inline SVG: polar plot, north up, azimuth clockwise, horizon on the rim.

Shows the sun's path on the capture date at the location, the elevation band estimated from
shadows, the part of the path inside that band (the time windows), and the sun at capture time.
"""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta, timezone

from geosint.models import Result
from geosint.verify import sun

R = 120
C = 150


def _xy(az: float, el: float) -> tuple[float, float]:
    r = R * (90 - max(0.0, el)) / 90
    a = math.radians(az)
    return C + r * math.sin(a), C - r * math.cos(a)


def _offset(s: str) -> timedelta | None:
    if not s or len(s) < 6:
        return None
    sign = -1 if s[0] == "-" else 1
    return sign * timedelta(hours=int(s[1:3]), minutes=int(s[4:6]))


def svg(r: Result, dark: bool = True) -> str:
    t = r.time
    lat, lon = r.lat, r.lon
    if lat is None and r.candidates:
        lat, lon = r.candidates[0].lat, r.candidates[0].lon
    if lat is None or not t.date:
        return ""
    off = _offset(t.utc_offset) or timedelta(hours=round(lon / 15))
    tz = timezone(off)
    day = date.fromisoformat(t.date)
    fg, dim, grid = ("#e2e8f0", "#94a3b8", "#334155") if dark else ("#0f172a", "#475569", "#cbd5e1")
    out = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 300 316" width="300" height="316" font-family="ui-monospace,monospace" font-size="10">']
    for el in (0, 30, 60):
        out.append(f'<circle cx="{C}" cy="{C}" r="{R * (90 - el) / 90:.1f}" fill="none" stroke="{grid}"/>')
        out.append(f'<text x="{C + 3}" y="{C - R * (90 - el) / 90 + 11:.1f}" fill="{dim}">{el}°</text>')
    for az, lab in ((0, "N"), (90, "E"), (180, "S"), (270, "W")):
        x, y = _xy(az, -1)
        x2, y2 = _xy(az, 90)
        out.append(f'<line x1="{x:.1f}" y1="{y:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{grid}"/>')
        lx, ly = C + (R + 12) * math.sin(math.radians(az)), C - (R + 12) * math.cos(math.radians(az)) + 4
        out.append(f'<text x="{lx:.1f}" y="{ly:.1f}" fill="{fg}" text-anchor="middle" font-weight="bold">{lab}</text>')
    if t.estimate_deg is not None and t.tolerance_deg is not None:
        lo, hi = max(0.0, t.estimate_deg - t.tolerance_deg), min(90.0, t.estimate_deg + t.tolerance_deg)
        r_out, r_in = R * (90 - lo) / 90, R * (90 - hi) / 90
        out.append(f'<path d="M {C - r_out} {C} a {r_out} {r_out} 0 1 0 {2 * r_out} 0 a {r_out} {r_out} 0 1 0 {-2 * r_out} 0 '
                   f'M {C - r_in} {C} a {r_in} {r_in} 0 1 1 {2 * r_in} 0 a {r_in} {r_in} 0 1 1 {-2 * r_in} 0" '
                   f'fill="#f59e0b" fill-opacity="0.15" fill-rule="evenodd"/>')
    pts, inband = [], []
    for m in range(0, 24 * 60, 6):
        dt = datetime(day.year, day.month, day.day, tzinfo=tz) + timedelta(minutes=m)
        p = sun.position(dt, lat, lon)
        if p.elevation > 0:
            x, y = _xy(p.azimuth, p.elevation)
            pts.append(f"{x:.1f},{y:.1f}")
            if t.estimate_deg is not None and abs(p.elevation - t.estimate_deg) <= (t.tolerance_deg or 0):
                inband.append((x, y))
        if m % 120 == 0 and p.elevation > 0:
            x, y = _xy(p.azimuth, p.elevation)
            out.append(f'<text x="{x + 4:.1f}" y="{y - 3:.1f}" fill="{dim}" font-size="8">{dt:%H}</text>')
    if pts:
        out.append(f'<polyline points="{" ".join(pts)}" fill="none" stroke="{dim}" stroke-width="1.5"/>')
    for x, y in inband:
        out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="2.2" fill="#f59e0b"/>')
    if t.sun_azimuth is not None and t.sun_elevation is not None and t.sun_elevation > 0:
        x, y = _xy(t.sun_azimuth, t.sun_elevation)
        out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="6" fill="#f43f5e" stroke="{fg}" stroke-width="1.5"/>')
    out.append(f'<text x="150" y="310" text-anchor="middle" fill="{dim}">{t.date}, {lat:.3f} {lon:.3f}, UTC{t.utc_offset or "?"}</text>')
    out.append("</svg>")
    return "".join(out)
