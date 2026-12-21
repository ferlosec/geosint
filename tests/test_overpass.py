from geosint.models import Clue
from geosint.verify import overpass


class FakeNet:
    def __init__(self, payload, status=200):
        self.payload, self.status, self.calls = payload, status, []

    def request(self, method, url, **kw):
        self.calls.append(url)
        entry = {"status": self.status, "json": self.payload, "cached": False}
        valid = kw.get("valid")
        if valid and self.status == 200 and not valid(entry):
            entry["status"] = None
        return entry


ELEMENTS = {"elements": [
    {"type": "node", "lat": 1.0510, "lon": 2.5080, "tags": {"amenity": "pharmacy", "name": "Abcdefghij Klmnop"}},
    {"type": "way", "center": {"lat": 1.0515, "lon": 2.5085}, "tags": {"bridge": "yes", "highway": "footway"}},
    {"type": "way", "center": {"lat": 1.0600, "lon": 2.5200}, "tags": {"bridge": "yes"}},
]}


def feats():
    return overpass.features_for([Clue("text", "x", osm=["pharmacy", "bridge", "castle"], attrs={"brand": "Abcdefghij"})])


def test_features_and_query():
    fs = feats()
    keys = [f.key for f in fs]
    assert keys == ["pharmacy", "bridge", "castle", "name:abcdefghij"]
    q = overpass.build_query(fs, 1.05, 2.5, 500)
    assert '(around:500,1.050000,2.500000)' in q and q.startswith("[out:json]")


def test_classification_and_best_fit():
    res = overpass.check(FakeNet(ELEMENTS), feats(), 1.05, 2.508, 500)
    assert len(res.found["pharmacy"]) == 1
    assert len(res.found["bridge"]) == 2
    assert "castle" not in res.found
    assert len(res.found["name:abcdefghij"]) == 1
    assert res.spread_m is not None and res.spread_m < 80


def test_selector_matching():
    m = overpass._matches
    assert m('nwr["building"~"^(church|cathedral)$"]', {"building": "cathedral"}, "way")
    assert not m('node["highway"="bus_stop"]', {"highway": "bus_stop"}, "way")
    assert m('nwr["name"~"a\\\\.Bcdef",i]', {"name": "A.BCDEF store"}, "node")
    assert not m('nwr["name"~"a\\\\.Bcdef",i]', {"name": "aXBcdef"}, "node")


def test_error_page_not_taken_as_empty(monkeypatch):
    monkeypatch.setattr(overpass.time, "sleep", lambda s: None)
    net = FakeNet("not json", status=200)
    res = overpass.check(net, feats(), 1.05, 2.5, 300)
    assert res.error
    assert len(net.calls) == len(overpass.SCHEDULE)


def test_endpoints_from_the_config_replace_the_built_in_list():
    assert overpass.schedule(None) == overpass.SCHEDULE and overpass.schedule([]) == overpass.SCHEDULE
    got = overpass.schedule(["https://<a>/api", "https://<b>/api"])
    assert got == (("https://<a>/api", 0), ("https://<b>/api", overpass.MIRROR_WAIT_S))
