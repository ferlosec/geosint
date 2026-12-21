from datetime import datetime

import pytest

from geosint.verify.weather import Hour, WeatherDay, compare


def hours(cloud, precip=0.0, snow=0.0, temp=15.0):
    return [Hour(f"2024-03-14T{h:02d}:00", 0, cloud, precip, 0.0, snow, temp) for h in (9, 10, 11)]


def test_clear_vs_overcast_conflicts():
    res, why = compare({"sky": "clear"}, hours(100), 0)
    assert res == "CONFLICT" and "overcast recorded" in why


def test_consistent_passes():
    assert compare({"sky": "clear", "ground": "dry"}, hours(10), 0)[0] == "MATCH"


def test_snow_without_record_fails():
    assert compare({"ground": "snow"}, hours(20, temp=18), 0)[0] == "CONFLICT"


def test_unknown_skips():
    assert compare({}, hours(50), 0)[0] == "SKIP"


def test_dst_offset():
    """A zone with daylight saving time gives two offsets. The zone is taken from the system's own list."""
    import zoneinfo

    summer, winter = datetime(2018, 8, 22, 12, 0), datetime(2018, 1, 22, 12, 0)
    for name in sorted(zoneinfo.available_timezones()):
        zone = zoneinfo.ZoneInfo(name)
        if zone.utcoffset(summer) != zone.utcoffset(winter):
            break
    else:
        pytest.skip("no time zone data with daylight saving time")
    w = WeatherDay(utc_offset_s=int(zone.utcoffset(winter).total_seconds()), timezone=name)
    assert w.offset_at(summer) == zone.utcoffset(summer) != w.offset_at(winter) == zone.utcoffset(winter)
    assert WeatherDay(utc_offset_s=3600, timezone="<no such zone>").offset_at(summer).total_seconds() == 3600
