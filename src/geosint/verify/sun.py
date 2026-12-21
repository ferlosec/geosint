"""Solar position, NOAA algorithm (Meeus-based, as in the NOAA Solar Calculator spreadsheet).

Accuracy is better than 0.1 degree for dates between 1800 and 2100.
Reference: https://gml.noaa.gov/grad/solcalc/calcdetails.html
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone


@dataclass
class SunPos:
    azimuth: float  # degrees clockwise from north
    elevation: float  # degrees above horizon, refraction corrected


def _julian_day(dt: datetime) -> float:
    dt = dt.astimezone(timezone.utc)
    y, m = dt.year, dt.month
    d = dt.day + (dt.hour + (dt.minute + (dt.second + dt.microsecond / 1e6) / 60) / 60) / 24
    if m <= 2:
        y -= 1
        m += 12
    a = y // 100
    b = 2 - a + a // 4
    return int(365.25 * (y + 4716)) + int(30.6001 * (m + 1)) + d + b - 1524.5


def _decl_eqt(dt: datetime) -> tuple[float, float]:
    """Solar declination (radians) and the equation of time (minutes) at dt (NOAA)."""
    jd = _julian_day(dt)
    t = (jd - 2451545.0) / 36525.0
    l0 = (280.46646 + t * (36000.76983 + t * 0.0003032)) % 360
    m = 357.52911 + t * (35999.05029 - 0.0001537 * t)
    e = 0.016708634 - t * (0.000042037 + 0.0000001267 * t)
    mr = math.radians(m)
    c = (math.sin(mr) * (1.914602 - t * (0.004817 + 0.000014 * t))
         + math.sin(2 * mr) * (0.019993 - 0.000101 * t)
         + math.sin(3 * mr) * 0.000289)
    true_long = l0 + c
    omega = 125.04 - 1934.136 * t
    app_long = true_long - 0.00569 - 0.00478 * math.sin(math.radians(omega))
    eps0 = 23 + (26 + (21.448 - t * (46.815 + t * (0.00059 - t * 0.001813))) / 60) / 60
    eps = eps0 + 0.00256 * math.cos(math.radians(omega))
    decl = math.asin(math.sin(math.radians(eps)) * math.sin(math.radians(app_long)))
    y = math.tan(math.radians(eps / 2)) ** 2
    l0r = math.radians(l0)
    eqt = 4 * math.degrees(
        y * math.sin(2 * l0r) - 2 * e * math.sin(mr) + 4 * e * y * math.sin(mr) * math.cos(2 * l0r)
        - 0.5 * y * y * math.sin(4 * l0r) - 1.25 * e * e * math.sin(2 * mr)
    )
    return decl, eqt


def position(dt: datetime, lat: float, lon: float) -> SunPos:
    if dt.tzinfo is None:
        raise ValueError("datetime must be timezone-aware")
    decl, eqt = _decl_eqt(dt)
    utc = dt.astimezone(timezone.utc)
    minutes = utc.hour * 60 + utc.minute + utc.second / 60 + utc.microsecond / 6e7
    tst = (minutes + eqt + 4 * lon) % 1440
    ha = tst / 4 - 180 if tst / 4 >= 0 else tst / 4 + 180
    if ha < -180:
        ha += 360
    latr = math.radians(lat)
    cos_zen = math.sin(latr) * math.sin(decl) + math.cos(latr) * math.cos(decl) * math.cos(math.radians(ha))
    zen = math.degrees(math.acos(max(-1.0, min(1.0, cos_zen))))
    elev = 90 - zen
    denom = math.cos(latr) * math.sin(math.radians(zen))
    if abs(denom) < 1e-9:
        az = 180.0 if lat > 0 else 0.0
    else:
        cos_az = ((math.sin(latr) * math.cos(math.radians(zen))) - math.sin(decl)) / denom
        a = math.degrees(math.acos(max(-1.0, min(1.0, cos_az))))
        az = (a + 180) % 360 if ha > 0 else (540 - a) % 360
    return SunPos(azimuth=az, elevation=elev + _refraction(elev))


def _refraction(e: float) -> float:
    if e > 85:
        return 0.0
    te = math.tan(math.radians(e))
    if e > 5:
        r = 58.1 / te - 0.07 / te**3 + 0.000086 / te**5
    elif e > -0.575:
        r = 1735 + e * (-518.2 + e * (103.4 + e * (-12.79 + e * 0.711)))
    else:
        r = -20.774 / te
    return r / 3600


def windows(day: date, utc_offset: timedelta, lat: float, lon: float, elevation: float, tol: float, step_min: int = 2) -> list[tuple[datetime, datetime]]:
    """Local-time intervals on `day` where the sun's elevation is within tol of `elevation`."""
    tz = timezone(utc_offset)
    start = datetime(day.year, day.month, day.day, tzinfo=tz)
    out: list[tuple[datetime, datetime]] = []
    cur: datetime | None = None
    last: datetime | None = None
    for i in range(0, 24 * 60, step_min):
        t = start + timedelta(minutes=i)
        p = position(t, lat, lon)
        ok = p.elevation > 0 and abs(p.elevation - elevation) <= tol
        if ok and cur is None:
            cur = t
        if not ok and cur is not None:
            out.append((cur, last or cur))
            cur = None
        last = t
    if cur is not None:
        out.append((cur, last or cur))
    return out


def compass(az: float) -> str:
    names = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
    return names[int((az % 360) / 45 + 0.5) % 8]


def grid(dt: datetime, lats, lons):
    """Sun elevation and azimuth (degrees, no refraction) at every lat x lon of a grid, at one moment."""
    import numpy as np

    if dt.tzinfo is None:
        raise ValueError("datetime must be timezone-aware")
    decl, eqt = _decl_eqt(dt)
    utc = dt.astimezone(timezone.utc)
    minutes = utc.hour * 60 + utc.minute + utc.second / 60
    la, lo = np.meshgrid(np.radians(np.asarray(lats, float)), np.asarray(lons, float), indexing="ij")
    ha = np.radians(((minutes + eqt + 4 * lo) % 1440) / 4 - 180)
    sin_el = np.sin(la) * math.sin(decl) + np.cos(la) * math.cos(decl) * np.cos(ha)
    el = np.degrees(np.arcsin(np.clip(sin_el, -1, 1)))
    az = (np.degrees(np.arctan2(np.sin(ha), np.cos(ha) * np.sin(la) - np.tan(decl) * np.cos(la))) + 180) % 360
    return el, az
