"""Brand list (Name Suggestion Index): region codes, outcomes. No network."""

from geosint.models import CONFLICT, MATCH, NOT_FOUND
from geosint.verify import brands

TREE = {"900": ["901", "AA"], "901": ["BB", "CC"]}  # neutral region codes for the test
ISO3 = {"DDD": "DD"}


def test_location_codes_resolve_to_countries():
    assert brands._countries("aa", TREE, ISO3) == {"AA"}
    assert brands._countries("bb-xyz.geojson", TREE, ISO3) == {"BB"}
    assert brands._countries("900", TREE, ISO3) == {"AA", "BB", "CC"}
    assert brands._countries("ddd", TREE, ISO3) == {"DD"}
    assert brands._countries("001", TREE, ISO3) is None  # the whole world: no limit
    assert brands._countries([1.0, 2.0, 50], TREE, ISO3) is None


def test_outcomes():
    local = [{"name": "<brand>", "include": ["AA", "BB"], "exclude": []}]
    world = [{"name": "<brand>", "include": None, "exclude": []}]
    assert brands.check(local, "AA") == MATCH
    assert brands.check(local, "CC") == CONFLICT  # listed only elsewhere
    assert brands.check(world, "CC") == NOT_FOUND  # no limit: says nothing
    assert brands.check(local + world, "CC") == NOT_FOUND  # one listing without a limit: no conflict
    assert brands.check([{"name": "<brand>", "include": None, "exclude": ["CC"]}], "CC") == CONFLICT


def test_only_text_read_in_the_photo_is_looked_up(monkeypatch):
    from geosint import config
    from geosint.clues.fuse import Fused
    from geosint.engine import Engine
    from geosint.models import Clue
    from geosint.net import Net

    asked = []
    monkeypatch.setattr(brands, "lookup", lambda net, name: asked.append(name) or [{"name": name, "include": ["AA"], "exclude": []}])
    eng = Engine(config.Config(), Net(offline=True))
    hits = eng._brand_hits(Fused(clues=[Clue("water", "<scene word>"), Clue("text", "<sign>", value="<sign text>")]))
    assert asked == ["<sign text>"] and list(hits) == [2]
