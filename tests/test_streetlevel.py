"""Street-level sources: response parsing, grid cover, failed sources named. No network: a fake Net."""

import math

from geosint import config, streetlevel
from geosint.geo import haversine


class FakeNet:
    def __init__(self, answers):
        self.answers = answers
        self.calls = []

    def request(self, method, url, params=None, engine="", **kw):
        self.calls.append((url, params))
        a = self.answers.get(url)
        if isinstance(a, Exception):
            raise a
        return {"status": 200, "json": a, "cached": False}


LAT, LON = 10.0, 20.0  # neutral test point


def test_panoramax_and_kartaview_are_parsed():
    net = FakeNet({
        streetlevel.PANORAMAX: {"features": [{"id": "abcdef0123", "geometry": {"coordinates": [LON + 0.001, LAT]},
                                              "assets": {"thumb": {"href": "<thumb-p>"}}, "links": [{"rel": "self", "href": "<page-p>"}],
                                              "properties": {"license": "<licence>", "view:azimuth": 90, "datetime": "2001-02-03T04:05:06"}}]},
        streetlevel.KARTAVIEW: {"result": {"data": [{"id": "7", "lat": str(LAT + 0.001), "lng": str(LON), "imageThUrl": "<thumb-k>",
                                                     "heading": "45.5", "sequenceId": "1", "sequenceIndex": "2", "shotDate": "2001-02-03 04:05"}]}},
    })
    p = streetlevel.panoramax(net, LAT, LON, 300)[0]
    k = streetlevel.kartaview(net, LAT, LON, 300)[0]
    assert (p.source, p.thumb, p.page, p.licence, p.heading, p.taken) == ("Panoramax", "<thumb-p>", "<page-p>", "<licence>", 90, "2001-02-03")
    assert (k.source, k.thumb, k.heading, k.taken) == ("KartaView", "<thumb-k>", 45.5, "2001-02-03")
    assert abs(p.distance_m - haversine(LAT, LON, LAT, LON + 0.001)) < 1
    w, s, e, n = map(float, net.calls[0][1]["bbox"].split(","))
    assert s < LAT < n and w < LON < e


def test_a_failed_source_is_named_and_the_others_still_count(monkeypatch):
    net = FakeNet({streetlevel.PANORAMAX: {"features": []}, streetlevel.KARTAVIEW: RuntimeError("down")})
    monkeypatch.setattr(streetlevel, "commons", lambda *a, **k: [])
    photos, failed = streetlevel.search(net, config.Config(), LAT, LON, 300)
    assert photos == [] and failed == ["KartaView"]


def test_mapillary_only_with_a_token():
    cfg = config.Config()
    assert "Mapillary" not in streetlevel.sources(cfg)
    cfg.keys["mapillary"] = "<token>"
    assert "Mapillary" in streetlevel.sources(cfg)


def test_grid_covers_the_circle():
    assert len(streetlevel.grid(LAT, LON, 500)) == 1
    for radius in (3000, 20000):
        pts = streetlevel.grid(LAT, LON, radius)
        assert 1 < len(pts) <= streetlevel.GRID_MAX ** 2
        for ang in range(0, 360, 30):  # every point of the circle is inside one cell's search radius
            dlat = radius * 0.99 * math.sin(math.radians(ang)) / 111_320
            dlon = radius * 0.99 * math.cos(math.radians(ang)) / (111_320 * math.cos(math.radians(LAT)))
            q = (LAT + dlat, LON + dlon)
            assert min(haversine(q[0], q[1], a, b) - r for a, b, r in pts) <= 0 or radius > 3 * 10_000
