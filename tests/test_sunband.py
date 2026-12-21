from datetime import datetime, timedelta

import numpy as np

from geosint.verify import sun, sunband


def test_band_holds_the_places_where_the_sun_stood_so():
    local, off = datetime(2026, 6, 21, 11, 30), timedelta(hours=2)
    b = sunband.compute(local, off, "file", 60.0, 10.0)
    lats, lons = sunband._centres(b.cell)
    el, _ = sun.grid(local.replace(tzinfo=sunband.timezone(off)), lats, lons)
    assert np.array_equal(b.fit, (el > 0) & (el >= 50) & (el <= 70))
    assert np.array_equal(b.up, el > 0)
    # 09:30 UTC: night at 150° west, day at 20° east
    assert not b.sun_up(0.0, -150.0) and b.sun_up(30.0, 20.0)


def test_rectangles_cover_the_mask_exactly():
    rnd = np.random.default_rng(3)
    mask = rnd.random((30, 60)) > 0.6
    out = np.zeros_like(mask)
    for s, w, n, e in sunband.rects(mask, 6.0):
        i0, i1 = int(round((90 - n) / 6)), int(round((90 - s) / 6))
        j0, j1 = int(round((w + 180) / 6)), int(round((e + 180) / 6))
        assert not out[i0:i1, j0:j1].any()
        out[i0:i1, j0:j1] = True
    assert np.array_equal(out, mask)


def test_unknown_offset_keeps_longitudes_a_time_zone_can_cover():
    local = datetime(2026, 3, 20, 12, 0)
    known = sunband.compute(local, timedelta(0), "file", None, None)
    unknown = sunband.compute(local, None, "file", None, None)
    assert unknown.share(unknown.up) > known.share(known.up) * 0.9
    # local noon: the sun is up near every time zone's own meridian, and never where every zone is in night
    assert unknown.sun_up(0.0, 120.0) and unknown.sun_up(0.0, -75.0)


def test_parse_when():
    assert sunband.parse_when("2026-06-21 11:30") == (datetime(2026, 6, 21, 11, 30), None)
    assert sunband.parse_when("2026-06-21T11:30+05:30") == (datetime(2026, 6, 21, 11, 30), timedelta(hours=5, minutes=30))
    assert sunband.parse_when("2026-06-21 11:30 -03:00")[1] == timedelta(hours=-3)
    assert sunband.parse_when("2026-06-21 11:30Z")[1] == timedelta(0)


def test_analyst_time_rules_out_places_in_night():
    from test_new_engines import _result

    from geosint.engine import Engine
    from geosint.models import CONFLICT, Candidate

    r = _result()
    b = sunband.compute(datetime(2026, 6, 21, 12, 0), timedelta(0), "analyst", None, None)
    day, night = Candidate(name="day", lat=0.0, lon=0.0), Candidate(name="night", lat=0.0, lon=180.0)
    Engine._band_checks(Engine.__new__(Engine), b, [day, night], r)
    assert night.checks.get("sun") == CONFLICT and "sun" not in day.checks
    assert any("below the horizon" in e.check for e in r.evidence)
