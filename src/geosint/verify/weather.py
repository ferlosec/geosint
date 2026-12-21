"""Historical weather from the Open-Meteo archive (ERA5 reanalysis), hourly, at the candidate.

https://open-meteo.com/en/docs/historical-weather-api . Data CC-BY 4.0.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from geosint.net import Net

URL = "https://archive-api.open-meteo.com/v1/archive"
HOURLY = "weather_code,cloud_cover,precipitation,rain,snowfall,snow_depth,temperature_2m"


@dataclass
class Hour:
    time: str
    weather_code: int | None
    cloud_cover: float | None
    precipitation: float | None
    snowfall: float | None
    snow_depth: float | None
    temperature: float | None


@dataclass
class WeatherDay:
    utc_offset_s: int = 0
    timezone: str = ""
    hours: list[Hour] = field(default_factory=list)
    cached: bool = False
    error: str = ""

    def offset_at(self, local: datetime) -> timedelta | None:
        """UTC offset in force at `local` (DST aware) from the IANA zone Open-Meteo resolved."""
        if not self.timezone:
            return None
        try:
            from zoneinfo import ZoneInfo

            return ZoneInfo(self.timezone).utcoffset(local.replace(tzinfo=None))
        except Exception:  # noqa: BLE001 - unknown zone or missing tzdata
            return timedelta(seconds=self.utc_offset_s)

    def around(self, local: datetime, span_h: int = 1) -> list[Hour]:
        want = {(local + timedelta(hours=h)).strftime("%Y-%m-%dT%H:00") for h in range(-span_h, span_h + 1)}
        return [h for h in self.hours if h.time in want]

    def precipitation_before(self, local: datetime, hours: int = 6) -> float:
        want = {(local - timedelta(hours=h)).strftime("%Y-%m-%dT%H:00") for h in range(0, hours + 1)}
        return sum(h.precipitation or 0 for h in self.hours if h.time in want)


def fetch(net: Net, lat: float, lon: float, day: date) -> WeatherDay:
    start = day - timedelta(days=1)
    params = {
        "latitude": f"{lat:.4f}",
        "longitude": f"{lon:.4f}",
        "start_date": start.isoformat(),
        "end_date": day.isoformat(),
        "hourly": HOURLY,
        "timezone": "auto",
    }
    try:
        entry = net.request("GET", URL, params=params, engine="weather")
    except Exception as exc:  # noqa: BLE001
        return WeatherDay(error=str(exc)[:200])
    d = entry.get("json") or {}
    if entry.get("status") != 200 or "hourly" not in d:
        return WeatherDay(error=str(d.get("reason") or f"HTTP {entry.get('status')}"), cached=entry["cached"])
    h = d["hourly"]
    hours = [
        Hour(
            time=t,
            weather_code=h.get("weather_code", [None])[i],
            cloud_cover=h.get("cloud_cover", [None])[i],
            precipitation=h.get("precipitation", [None])[i],
            snowfall=h.get("snowfall", [None])[i],
            snow_depth=h.get("snow_depth", [None])[i],
            temperature=h.get("temperature_2m", [None])[i],
        )
        for i, t in enumerate(h.get("time", []))
    ]
    return WeatherDay(utc_offset_s=int(d.get("utc_offset_seconds") or 0), timezone=d.get("timezone", ""), hours=hours, cached=entry["cached"])


def compare(obs: dict, hours: list[Hour], prior_precip: float) -> tuple[str, str]:
    """Return (MATCH|CONFLICT|SKIP, reason). Only contradictions that weather data can establish fail."""
    if not hours:
        return "SKIP", "no hourly data"
    cloud = [h.cloud_cover for h in hours if h.cloud_cover is not None]
    mean_cloud = sum(cloud) / len(cloud) if cloud else None
    precip = sum(h.precipitation or 0 for h in hours)
    snow_depth = max((h.snow_depth or 0) for h in hours)
    temp = [h.temperature for h in hours if h.temperature is not None]
    t = sum(temp) / len(temp) if temp else None
    fact = "recorded " + describe(mean_cloud, precip, snow_depth, t)
    sky = obs.get("sky")
    ground = obs.get("ground")
    fails = []
    checked = 0
    if sky == "clear" and mean_cloud is not None:
        checked += 1
        if mean_cloud > 85:
            fails.append("clear sky observed, overcast recorded")
    if sky == "overcast" and mean_cloud is not None:
        checked += 1
        if mean_cloud < 15:
            fails.append("overcast observed, clear sky recorded")
    if ground == "snow":
        checked += 1
        if snow_depth == 0 and (t is None or t > 8):
            fails.append("snow observed, none recorded")
    if ground == "dry":
        checked += 1
        if precip > 2.0:
            fails.append("dry ground observed, rain recorded")
    if ground == "wet":
        checked += 1
        if precip + prior_precip == 0 and (t is None or t > 0):
            fails.append("wet ground observed, no precipitation in the prior 6 h")
    if obs.get("precipitation") is True:
        checked += 1
        if precip == 0:
            fails.append("precipitation observed, none recorded")
    if not checked:
        return "SKIP", fact
    if fails:
        return "CONFLICT", "; ".join(fails) + f" ({fact})"
    return "MATCH", fact


def sky_label(cloud: float | None) -> str:
    """Sky words from ERA5 total cloud cover. Bands follow WMO oktas (0-2 clear, 3-5 partly, 6-7 mostly, 8 overcast)."""
    if cloud is None:
        return "sky unknown"
    if cloud < 25:
        return "clear"
    if cloud < 62.5:
        return "partly cloudy"
    if cloud < 87.5:
        return "mostly cloudy"
    return "overcast"


def describe(cloud: float | None, precip: float, snow_depth: float, temp: float | None) -> str:
    """Conditions in words, built only from the recorded values, each value in brackets."""
    parts = [f"{sky_label(cloud)}" + (f" (cloud {cloud:.0f}%)" if cloud is not None else "")]
    parts.append(("dry" if precip < 0.1 else "rain" if (temp is None or temp > 1) else "snowfall") + f" ({precip:.1f} mm)")
    if temp is not None:
        parts.append(f"{temp:.0f}°C")
    if snow_depth:
        parts.append(f"snow on ground {snow_depth * 100:.0f} cm")
    return ", ".join(parts)
