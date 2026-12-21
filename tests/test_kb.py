from geosint.kb import score
from geosint.models import Clue


def test_slovenian_text_and_plate():
    s, fs = score.score([
        Clue("text", "LEKARNA", confidence=0.9, language="sl", script="Latn"),
        Clue("infrastructure", "plate", confidence=0.7, attrs={"plate_band_code": "SLO"}),
    ])
    assert next(iter(s)) == "SI" and s["SI"] > 0.95
    assert {f.kind for f in fs} == {"language", "script", "plates"}


def test_script_alone_stays_spread():
    s, _ = score.score([Clue("text", "x", confidence=0.8, script="Cyrl")])
    assert max(s.values()) < 0.1


def test_latin_inscription_not_a_country():
    s, fs = score.score([Clue("text", "AVE GRATIA PLENA", confidence=0.9, language="la", script="Latn")])
    assert all(f.kind != "language" for f in fs)
    assert "VA" not in list(s)[:1]


def test_driving_side():
    s, _ = score.score([Clue("infrastructure", "cars on left", confidence=0.9, attrs={"driving_side": "left"}),
                        Clue("text", "x", confidence=0.9, language="en", script="Latn")])
    from geosint.kb.score import countries

    side = {k: v["driving"] for k, v in countries().items()}
    assert all(side[cc] != "right" for cc in list(s)[:8])
    assert "US" not in s


def test_phone_international():
    assert score.phone_countries("+386 1 300 12 00") == ["SI"]
    assert score.phone_countries("12") == []


def test_postcode_regex():
    assert "SI" in score.postcode_countries("1000")
    assert score.postcode_countries("SW1A 1AA") == ["GB"]


def test_curated_cue():
    s, fs = score.score([Clue("infrastructure", "yellow centre line", confidence=0.9, attrs={"cues": ["yellow_centre_line"]})])
    assert fs[0].kind == "road_lines"
    assert set(s) <= set(fs[0].likelihood)


def test_no_clues_no_scores():
    assert score.score([]) == ({}, [])
