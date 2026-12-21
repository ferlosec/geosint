from datetime import date, datetime, timedelta, timezone

import pytest

from geosint.verify import sun


def test_solstice_noon_mid_latitude():
    # on the prime meridian solar noon is about 12:02 UTC at the June solstice; elevation = 90 - 46 + 23.44
    p = sun.position(datetime(2026, 6, 21, 12, 2, tzinfo=timezone.utc), 46.0, 0.0)
    assert p.elevation == pytest.approx(67.44, abs=0.3)
    assert p.azimuth == pytest.approx(180, abs=2)


def test_equinox_equator_near_zenith():
    p = sun.position(datetime(2026, 3, 20, 12, 7, tzinfo=timezone.utc), 0.0, 0.0)
    assert p.elevation > 87


def test_night_is_negative():
    p = sun.position(datetime(2026, 12, 21, 0, 0, tzinfo=timezone.utc), 50.0, 0.0)  # local midnight, winter
    assert p.elevation < -30


def test_morning_azimuth_east_afternoon_west():
    am = sun.position(datetime(2026, 6, 21, 7, 0, tzinfo=timezone.utc), 46.0, 0.0)
    pm = sun.position(datetime(2026, 6, 21, 17, 0, tzinfo=timezone.utc), 46.0, 0.0)
    assert 45 < am.azimuth < 120
    assert 240 < pm.azimuth < 315


def test_naive_datetime_rejected():
    with pytest.raises(ValueError):
        sun.position(datetime(2026, 1, 1), 0, 0)


def test_windows_bracket_noon():
    wins = sun.windows(date(2026, 8, 22), timedelta(0), 46.0, 0.0, 50, 5)  # below the noon elevation (~56°)
    assert len(wins) == 2
    assert wins[0][1].hour < 12 < wins[1][0].hour + 1


def test_compass():
    assert sun.compass(0) == "N" and sun.compass(214) == "SW" and sun.compass(359) == "N"
