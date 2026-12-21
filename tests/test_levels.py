"""Country, city and street levels: the verdict comes from the deepest level that passes."""

from geosint import levels
from geosint.models import CONFLICT, MATCH, Candidate

STRONG = 0.7
FIXED = {"passed": 0, "spread_m": None, "max_spread_m": 100, "strength": 0, "min_strength": 2.0}


def cand(**kw):
    base = dict(name="<place>", lat=1.0, lon=2.0, country="AA", city="<city>", providers=["p1"])
    base.update(kw)
    return Candidate(**base)


def run(cands, scores=None, fixed=FIXED, rival=None):
    return levels.assess(cands, scores or {}, STRONG, fixed, 2000, rival, "<country>")


def test_a_weak_first_read_alone_passes_nothing():
    lv = run([cand(model_confidence=0.3)])
    assert levels.deepest(lv) == ""
    assert lv["city"].pct < 100 * levels.THRESHOLD["city"]


def test_a_confident_first_read_passes_the_country_but_not_the_city():
    lv = run([cand(model_confidence=0.9)])
    assert levels.deepest(lv) == "country"  # checks never block an answer; the city needs agreement or a check


def test_models_that_agree_raise_the_levels():
    one = run([cand(model_confidence=0.8)])
    two = run([cand(model_confidence=0.8, providers=["p1", "p2"])])
    assert two["city"].pct > one["city"].pct and two["country"].pct > one["country"].pct
    assert two["city"].passed and not one["city"].passed


def test_named_place_with_a_first_read_passes_city_not_street():
    c = cand(model_confidence=0.8, checks={"landmark": MATCH})
    lv = run([c], scores={"AA": 1.0})
    assert levels.deepest(lv) == "city" and not lv["street"].passed


def test_named_place_whose_photos_do_not_match_counts_less():
    seen = run([cand(model_confidence=0.6, checks={"landmark": MATCH})])
    unseen = run([cand(model_confidence=0.6, checks={"landmark": MATCH, "visual": "NOT FOUND"})])
    assert unseen["city"].pct < seen["city"].pct


def test_confirmed_named_place_is_street_level():
    c = cand(model_confidence=0.8, checks={"landmark": MATCH, "landmark_confirmed": MATCH, "visual": MATCH})
    lv = run([c])
    assert levels.deepest(lv) == "street" and lv["street"].pct > 0  # never "Street 0%" next to a confirmed named place
    assert lv["street"].pct <= lv["city"].pct <= lv["country"].pct


def test_photo_match_and_map_cluster_pass_street():
    c = cand(checks={"landmark": MATCH, "visual": MATCH}, strength=2.5)
    fixed = {**FIXED, "passed": 3, "spread_m": 60.0, "strength": 2.5}
    lv = run([c], fixed=fixed)
    assert levels.deepest(lv) == "street"
    assert lv["street"].pct <= lv["city"].pct <= lv["country"].pct


def test_the_named_place_bonus_is_not_counted_as_map_evidence():
    with_bonus = cand(checks={"landmark": MATCH, "map_strength": "0.000"}, strength=STRONG)
    assert not any("map features" in s for s in run([with_bonus])["city"].signals)


def test_a_rival_area_halves_city_and_street():
    c = cand(model_confidence=0.8, checks={"landmark": MATCH}, strength=1.0)
    alone = run([c], scores={"AA": 1.0})
    lv = run([c, cand(lat=10.0, strength=1.0)], scores={"AA": 1.0}, rival=2)
    assert lv["city"].pct < alone["city"].pct and not lv["city"].passed


def test_a_conflict_lowers_but_not_found_does_not():
    base = cand(model_confidence=0.8, checks={"landmark": MATCH}, strength=1.0)
    hit = cand(model_confidence=0.8, checks={"landmark": MATCH, "weather": CONFLICT}, strength=1.0)
    missing = cand(model_confidence=0.8, checks={"landmark": MATCH, "overpass": "0/4"}, strength=1.0)
    a, b, c = (run([x], scores={"AA": 1.0}) for x in (base, hit, missing))
    assert b["city"].pct < a["city"].pct and any(s.startswith("against:") for s in b["city"].signals)
    assert c["city"].pct == a["city"].pct  # features missing from the map change nothing
    assert levels.conflicts(hit) == ["recorded weather"] and levels.conflicts(base) == []


def test_gps_alone_is_a_claim():
    lv = run([cand(providers=["exif"], from_gps=True)])
    assert not lv["city"].passed and not lv["country"].passed


def test_a_whole_region_names_no_city():
    lv = run([cand(model_confidence=0.95, city="", checks={"broad": "1"})])
    assert lv["city"].pct == 0 and levels.deepest(lv) == "country"


def test_two_sources_on_one_country_pass_it():
    lv = run([cand(providers=["p1"], model_confidence=0.5), cand(providers=["p2"], model_confidence=0.5, lat=5.0, city="<other>")], scores={"AA": 1.0})
    assert lv["country"].passed and lv["country"].value == "<country> (AA)"
