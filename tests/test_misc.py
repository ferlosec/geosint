import json

import pytest
from PIL import Image

from geosint import faces, inputs
from geosint.geo import fmt_radius, haversine
from geosint.net import Net, OfflineMiss


def test_haversine_ljubljana_maribor():
    assert haversine(0.0, 0.0, 0.0, 1.0) == pytest.approx(111_195, rel=0.01)  # one degree on the equator


def test_fmt_radius():
    assert fmt_radius(347) == "±350 m" and fmt_radius(1200) == "±1.2 km" and fmt_radius(30) == "±30 m"


def test_clean_arg_quotes_and_wsl():
    assert inputs.clean_arg('  "photo.jpg" ') == "photo.jpg"
    assert inputs.wsl_path(r"C:\Users\me\a b.jpg", force=True) == "/mnt/c/Users/me/a b.jpg"
    assert inputs.wsl_path(r"C:\x.jpg", force=False) == r"C:\x.jpg"
    assert inputs.clean_arg("'https://example.org/a.jpg'") == "https://example.org/a.jpg"


def test_describe_hashes(fix):
    info = inputs.describe(fix / "plain.png")
    assert len(info.sha256) == 64 and info.media_type == "image" and info.width == 320 and len(info.phash) == 16


def test_blur_changes_only_box():
    img = Image.new("RGB", (200, 200), (255, 255, 255))
    for x in range(60, 140, 4):
        for y in range(60, 140):
            img.putpixel((x, y), (0, 0, 0))
    out = faces.blur(img, [[70, 70, 130, 130]])
    assert out.getpixel((100, 100)) != img.getpixel((100, 100)) or out.getpixel((101, 100)) != img.getpixel((101, 100))
    assert out.getpixel((5, 5)) == (255, 255, 255)


def test_detect_on_blank_finds_nothing():
    assert faces.detect(Image.new("RGB", (640, 480), (128, 128, 128))) == []


def test_net_offline_miss(tmp_path):
    net = Net(cache_root=tmp_path, offline=True)
    with pytest.raises(OfflineMiss):
        net.request("GET", "https://example.org/x", params={"q": "a"})
    assert net.log[-1]["note"] == "offline miss"


def test_secrets_never_in_cache_key_or_log(tmp_path):
    k1 = Net.cache_key("GET", "https://x", {"q": "a", "key": "SECRET1"}, None)
    k2 = Net.cache_key("GET", "https://x", {"q": "a", "key": "SECRET2"}, None)
    assert k1 == k2
    net = Net(cache_root=tmp_path, offline=True)
    with pytest.raises(OfflineMiss):
        net.request("GET", "https://x", params={"q": "a", "api_key": "TOPSECRET"})
    assert "TOPSECRET" not in json.dumps(net.log)


def test_fixture_cache_read(tmp_path):
    fx = tmp_path / "fx"
    key = Net.cache_key("GET", "https://x", {"q": "a"}, None)
    (fx / key[:2]).mkdir(parents=True)
    (fx / key[:2] / f"{key}.json").write_text(json.dumps({"status": 200, "json": {"ok": 1}, "stored": 0}), "utf-8")
    net = Net(cache_root=tmp_path / "c", offline=True, fixtures=fx)
    e = net.request("GET", "https://x", params={"q": "a"})
    assert e["json"] == {"ok": 1} and e["cached"] is True


def test_config_never_shows_keys(monkeypatch):
    from geosint import config

    monkeypatch.setenv("OPENAI_API_KEY", "sk-verysecret")
    cfg = config.load()
    assert cfg.key("openai") == "sk-verysecret"
    assert "verysecret" not in repr(cfg)
    assert cfg.masked("openai") == "set (13 chars)"


def test_every_clue_type_has_a_colour_and_a_name():
    from geosint import strings as S
    from geosint.clues.prompt import KINDS
    from geosint.report import annotate

    assert set(KINDS) <= set(annotate.KIND_COLORS) and set(KINDS) <= set(S.CLUE_KIND)
    assert len(set(annotate.KIND_COLORS.values())) == len(annotate.KIND_COLORS)  # one colour per type
    assert annotate.tag_text("#e2e8f0") == annotate.TAG_DARK and annotate.tag_text("#3b82f6") == annotate.TAG_LIGHT


def test_counts_read_right_for_one_and_many():
    from geosint import strings as S

    assert S.clue_footer(1, 1) == "1 clue box · 1 face hidden"
    assert S.clue_footer(9, 0) == "9 clue boxes · 0 faces hidden"
    assert S.tally(6, 1, 1) == "6 matched · 1 not found · 1 conflict"
    assert S.tally(0, 0, 2) == "0 matched · 0 not found · 2 conflicts"


def test_verdicts_have_plain_labels_that_say_match_or_not():
    from geosint import models as M
    from geosint import strings as S

    assert S.verdict_label(M.FIXED) == "Street level" and S.verdict_label(M.NARROWED, "city") == "City level"
    assert S.verdict_label(M.NARROWED, "country") == "Country level"
    assert S.verdict_label(M.UNRESOLVED) == "Not located" and S.verdict_label(M.PLACE_NOT_FOUND).startswith("Not located")
    codes = [M.FIXED, M.NARROWED, M.UNRESOLVED, M.PLACE_NOT_FOUND, M.SYNTHETIC_DECLARED, M.LIKELY_SYNTHETIC, M.EDITED,
             M.NO_SYNTHETIC_SIGNALS, M.UNDETERMINED, M.CONSISTENT, M.INCONSISTENT, M.UNVERIFIABLE, M.TIME_BOUND,
             M.TIME_CONSISTENT, M.TIME_INCONSISTENT]
    assert all(S.verdict_label(c) != c and S.verdict_means(c) for c in codes)  # every verdict has a label and a meaning


def test_where_names_place_country_and_coordinates():
    from geosint import signals
    from geosint import strings as S
    from geosint.models import Candidate, Result

    r = Result(input=None, verdict="NARROWED", level="city", place="<place>, <city>", city="<city>", country="AA",
               country_name="<country>", lat=1.5, lon=2.5, radius_m=200)
    assert signals.where(r) == [(S.F_PLACE, "<place>"), (S.F_CITY, "<city>"), (S.F_COUNTRY, "<country> (AA)"),
                                (S.F_COORDS, "1.500000, 2.500000  ±200 m")]
    r = Result(input=None, verdict="NARROWED", level="country", country="AA", country_name="<country>")
    assert signals.where(r) == [(S.F_COUNTRY, "<country> (AA)"), (S.F_COORDS, S.COUNTRY_ONLY)]
    r = Result(input=None, verdict="UNRESOLVED")
    r.candidates = [Candidate(name="<place>", lat=1.0, lon=2.0)]
    assert [k for k, _ in signals.where(r)] == [S.F_CLOSEST, S.F_COORDS] and S.NOT_CONFIRMED in signals.where(r)[0][1]

