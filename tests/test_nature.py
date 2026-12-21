"""Checks without text: Köppen rules, land cover words, tile names, terrain and water outcomes."""

from geosint import refdata
from geosint.models import CANT_CHECK, CONFLICT, MATCH, NOT_FOUND, Clue
from geosint.verify import nature


def test_koppen_rules():
    hot_wet = nature.koppen([27.0] * 12, [200.0] * 12, 0.0)
    assert hot_wet == "Af"
    dry = nature.koppen([25.0] * 12, [2.0] * 12, 20.0)
    assert dry.startswith("BW")
    polar = nature.koppen([-20.0] * 6 + [5.0] * 6, [30.0] * 12, 70.0)
    assert polar == "ET"
    temperate = nature.koppen([2, 3, 6, 10, 14, 17, 19, 19, 15, 11, 6, 3], [60.0] * 12, 48.0)
    assert temperate == "Cfb"
    dry_summer = nature.koppen([10, 11, 13, 15, 19, 23, 26, 26, 23, 19, 14, 11],
                               [90, 80, 60, 40, 20, 5, 1, 2, 15, 60, 90, 100], 38.0)
    assert dry_summer == "Csa"


def test_tile_names_follow_the_3_degree_grid():
    assert nature._tile_name(1.5, 2.5, 3)[0] == "N00E000"
    assert nature._tile_name(-0.5, -0.5, 3)[0] == "S03W003"


def test_landcover_words_come_from_the_data_file():
    classes = refdata.load("nature.toml")["landcover"]["class"]
    code, k = next(iter(classes.items()))
    clues = [Clue("vegetation", f"dense {k['words'][0]}"), Clue("text", k["words"][0], value=k["words"][0])]
    assert nature.landcover_wanted(clues) == {int(code): [1]}  # text clues are not land cover


def test_terrain_outcomes(monkeypatch):
    rules = refdata.load("nature.toml")["terrain"]["relief"]
    clue = [Clue("terrain", "<relief>", attrs={"relief": "mountains"})]
    monkeypatch.setattr(nature, "relief", lambda net, lat, lon, r: (rules["mountains"]["pass_m"] + 1, 0, 1, "<dem>"))
    assert nature.check_terrain(None, clue, 0, 0)[0].result == MATCH
    monkeypatch.setattr(nature, "relief", lambda net, lat, lon, r: (rules["mountains"]["fail_m"] - 1, 0, 1, "<dem>"))
    assert nature.check_terrain(None, clue, 0, 0)[0].result == CONFLICT
    monkeypatch.setattr(nature, "relief", lambda net, lat, lon, r: (rules["mountains"]["fail_m"] + 1, 0, 1, "<dem>"))
    assert nature.check_terrain(None, clue, 0, 0)[0].result == CANT_CHECK


def test_water_outcomes(monkeypatch):
    from geosint.verify import overpass

    clue = [Clue("water", "<water>", attrs={"water": "lake"})]
    monkeypatch.setattr(overpass, "nearest", lambda *a: ({"lat": 0, "lon": 0, "name": "", "distance_m": 10.0}, True))
    assert nature.check_water(None, clue, 0, 0)[0].result == MATCH
    monkeypatch.setattr(overpass, "nearest", lambda *a: (None, True))
    o = nature.check_water(None, clue, 0, 0)[0]
    assert o.result == NOT_FOUND and "mapped" in o.check  # missing map data is not evidence against a place


def test_every_source_is_cited():
    d = refdata.load("nature.toml")
    for part in ("landcover", "climate", "terrain", "water"):
        assert d[part]["source"] and d[part]["url"]


def test_float_predictor_round_trip():
    import numpy as np

    from geosint.verify import nature

    heights = np.random.default_rng(1).uniform(-50, 4000, size=(3, 5)).astype(np.float32)
    planes = heights.astype(">f4").view(np.uint8).reshape(3, 5, 4).transpose(0, 2, 1).reshape(3, 20)  # byte planes, MSB first
    diff = np.diff(planes, axis=1, prepend=0).astype(np.uint8)  # what the writer stores
    assert np.array_equal(nature.float_predictor(diff.tobytes(), 3, 5), heights)


def test_utm_matches_the_zone_central_meridian():
    from geosint.verify import satellite

    x, y = satellite.utm(0.0, 9.0, 32, False)  # on the equator at the central meridian of zone 32
    assert abs(x - 500000) < 0.01 and abs(y) < 0.01
    x, _ = satellite.utm(10.0, 8.0, 32, False)
    assert x < 500000  # west of the central meridian
    _, y = satellite.utm(-10.0, 9.0, 32, True)
    assert 8_800_000 < y < 10_000_000  # southern hemisphere false northing


def test_snow_clues_use_the_data_file_words():
    from geosint.verify import satellite

    word = satellite.cfg()["words"][0]
    clues = [Clue("weather", f"<{word}>"), Clue("text", word), Clue("terrain", "<other>")]
    assert satellite.snow_clues(clues) == [1]  # text on a sign is not weather
