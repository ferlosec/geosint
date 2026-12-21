"""Region search on a synthetic map: no network."""

import math

from geosint import search
from geosint.models import Candidate
from geosint.verify import overpass


class FakeNet:
    overpass = None

    def __init__(self, elements):
        self.elements, self.log = elements, []

    def request(self, method, url, **kw):
        self.log.append({"url": url})
        return {"status": 200, "json": {"elements": self.elements}, "cached": False}


def _at(lat0, lon0, east, north):
    k = math.cos(math.radians(lat0))
    return lat0 + math.degrees(north / 6_371_000), lon0 + math.degrees(east / (6_371_000 * k))


def _feats():
    rare = overpass.Feature(key="rare", label="rare thing", selectors=['nwr["x"="rare"]'], specificity=0.9)
    common = overpass.Feature(key="common", label="common thing", selectors=['nwr["x"="common"]'], specificity=0.2)
    return [rare, common]


def _map(lat0, lon0):
    els, n = [], 0
    def add(e, nn, kind):
        nonlocal n
        lat, lon = _at(lat0, lon0, e, nn)
        n += 1
        els.append({"type": "node", "id": n, "lat": lat, "lon": lon, "tags": {"x": kind}})
    for i in range(-8, 9):  # common things everywhere
        for j in range(-8, 9):
            add(i * 900.0, j * 900.0, "common")
    add(3000.0, -2000.0, "rare")  # the rare thing with a common thing next to it: the place
    add(3100.0, -2050.0, "common")
    add(-6000.0, 6000.0, "rare")  # a rare thing alone, far from any common one
    return els


def test_bits_rank_rarity():
    assert search.bits(1, 300, 10_000, 8) > search.bits(300, 300, 10_000, 8) >= 0


def test_search_finds_the_point_with_every_clue_in_view():
    lat0, lon0 = 10.0, 20.0
    net = FakeNet(_map(lat0, lon0))
    res = search.run(net, _feats(), lat0, lon0, 10_000, "test", search.Filters(min_share=1.0, keep=3))
    assert res.points, res.stopped
    best = res.points[0]
    want = _at(lat0, lon0, 3000.0, -2000.0)
    assert math.hypot(best.lat - want[0], best.lon - want[1]) < 1e-4
    assert set(best.hits) == {"rare", "common"}
    assert res.rarity["rare"]["bits"] > res.rarity["common"]["bits"]
    names = [s.name for s in res.stages]
    assert names[:4] == ["objects", "points", "clues in view", "merged"] and names[-1] == "kept"
    assert all(s.n_out <= s.n_in or s.name == "objects" for s in res.stages)


def test_detail_reorders_and_budget_stops():
    lat0, lon0 = 10.0, 20.0
    net = FakeNet(_map(lat0, lon0))
    far = _at(lat0, lon0, -6000.0, 6000.0)
    def detail(lat, lon, hits):
        return {"bits": 50.0} if abs(lat - far[0]) < 1e-4 else {"bits": -1.0}
    res = search.run(net, _feats(), lat0, lon0, 10_000, "test", search.Filters(min_share=0.5, keep=1), detail=detail)
    assert abs(res.points[0].lat - far[0]) < 1e-4  # land and terrain checks can lift a point
    res = search.run(FakeNet(_map(lat0, lon0)), _feats(), lat0, lon0, 10_000, "test", search.Filters(), cancelled=lambda: True, detail=detail)
    assert res.stopped == "cancelled" and res.stages  # cancel keeps what was found


def test_region_from_analyst_or_place():
    s = search.settings()
    c = Candidate("<place>", 1.0, 2.0, radius_m=500)
    lat, lon, r, src = search.region([c], search.Filters(), s)
    assert (lat, lon) == (1.0, 2.0) and r == s["region"]["default_km"] * 1000
    lat, lon, r, src = search.region([c], search.Filters(lat=5.0, lon=6.0, radius_km=999), s)
    assert (lat, lon) == (5.0, 6.0) and r == s["region"]["max_km"] * 1000 and src == "set by the analyst"


def test_feature_filter():
    lat0, lon0 = 10.0, 20.0
    res = search.run(FakeNet(_map(lat0, lon0)), _feats(), lat0, lon0, 10_000, "test", search.Filters(features=["rare"], min_share=1.0))
    assert set(res.rarity) == {"rare"} and len(res.points) == 2
