"""End to end on the recorded cases (tests/cases): recorded responses only, no network."""

import html as html_mod
import json

import cases
import pytest

from geosint import config, report
from geosint.models import INCONSISTENT, MATCH, NARROWED, PLACE_NOT_FOUND, SYNTHETIC_DECLARED
from geosint.net import Net


@pytest.fixture
def run():
    cfg = config.load()
    cfg.offline = True
    net = Net(offline=True, fixtures=cases.CACHE / "http")

    def _run(name):
        case = next(c for c in cases.CASES if c.name == name)
        return cases.run_case(case, net, cfg)

    return _run


def test_street_narrowed_with_evidence(run):
    r = run("street")
    assert r.verdict == NARROWED
    assert r.radius_m and r.radius_m < 500
    assert r.candidates[0].country == "SI"
    # ground truth: GPS removed from the test file, 46.051063, 14.507452
    from geosint.geo import haversine

    assert haversine(r.lat, r.lon, 46.051063, 14.507452) < r.radius_m
    passes = [e for e in r.evidence if e.engine == "overpass" and e.result == "MATCH" and 1 in e.candidates]
    assert len(passes) >= 2
    assert any(e.engine == "candidates" and "HR" in e.check for e in r.evidence)  # filtered by knowledge base
    # EXIF 12:41: sun 55° against shadows 55°±12°; the window is detail, not the verdict
    assert r.time.verdict == "TIME-CONSISTENT" and r.time.capture_local == "12:41"
    assert any(e.engine == "time" and e.result == "MATCH" for e in r.evidence)
    assert any(e.clue == '"Telekom Slovenije"' for e in r.evidence)  # "TelekomSlovenije" as read
    assert all(q["cached"] or q.get("note") == "offline miss" for q in r.requests)


def test_gps_with_only_common_features_stays_at_country(run):
    r = run("skyline")
    # only common features agree with the EXIF GPS: a claim, not confirmed at city level
    assert r.verdict == NARROWED and r.level == "country" and r.lat is None
    assert r.levels["country"]["passed"] and not r.levels["city"]["passed"]
    assert r.candidates[0].from_gps and r.candidates[0].checks["gps"] == "claim"
    assert any("does not confirm it" in n for n in r.notes)
    assert not any("unverified" in (e.check + e.clue) for e in r.evidence)


def test_false_claim_inconsistent(run):
    r = run("claim")
    assert r.claim.verdict == INCONSISTENT
    assert any("days apart" in x for x in r.claim.reasons)
    # a model's shadow estimate may confirm a claimed time, never contradict it
    assert not any("sun" in x for x in r.claim.reasons)


def test_synthetic_declared(run):
    r = run("synthetic")
    assert r.authenticity.verdict == SYNTHETIC_DECLARED
    assert "Stable Diffusion XL" in r.authenticity.generator
    # declared AI with map checks that pass: not PLACE NOT FOUND, said plainly
    passing = any(v == MATCH or ("/" in str(v) and not str(v).startswith("0/")) for c in r.candidates for v in c.checks.values())
    if passing:
        assert r.verdict != PLACE_NOT_FOUND and any("made by AI" in n for n in r.notes)
    else:
        assert r.verdict == PLACE_NOT_FOUND and r.lat is None
    assert all(q["cached"] or q.get("note") == "offline miss" for q in r.requests)


def test_exports(run, tmp_path):
    r = run("street")
    paths = report.write_all(r, tmp_path, offline=True, extra_tiles=cases.CACHE / "tiles")
    html = (tmp_path / "report.html").read_text("utf-8")
    assert "<script" not in html.lower()
    from geosint import answer

    assert html_mod.escape(answer.of(r).title) in html and "OpenStreetMap contributors" in html
    assert "data:image/png;base64" in html  # map rendered from bundled tiles
    data = json.loads((tmp_path / "result.json").read_text("utf-8"))
    assert "face_boxes" not in data and data["faces"] == r.faces
    assert "/" not in data["input"]["path"]
    gj = json.loads((tmp_path / "report.geojson").read_text("utf-8"))
    assert gj["type"] == "FeatureCollection" and gj["features"][0]["geometry"]["type"] == "Point"
    assert gj["properties"]["level"] == r.level and set(gj["properties"]["levels"]) == {"country", "city", "street"}
    assert gj["features"][0]["properties"]["links"]["openstreetmap"].startswith("https://www.openstreetmap.org/")
    import xml.dom.minidom

    xml.dom.minidom.parse(str(tmp_path / "report.kml"))
    assert len(paths) == 4


def test_cli_real(tmp_path, capsys, fix):
    from geosint import cli

    with pytest.raises(SystemExit):
        cli.main(["--demo"])  # no demo mode
    capsys.readouterr()
    assert cli.main([str(fix / "c2pa_ai.jpg"), "--real", "--offline"]) == 0
    assert "OpenAI gpt-image-1" in capsys.readouterr().out
    assert cli.main([str(fix / "sd_params.png"), "--real", "--offline", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["authenticity"]["verdict"] == SYNTHETIC_DECLARED


def test_sdk(fix):
    from geosint import Geosint

    with Geosint(offline=True) as g:
        a = g.is_real(fix / "comfyui.png")
        assert a.verdict == SYNTHETIC_DECLARED
    with Geosint(offline=True, fixtures=cases.CACHE / "http") as g:
        r = g.locate(cases.FILES / "street.jpg", clue_fixtures=[cases.FIXTURES / "street.json"])
        assert r.verdict == NARROWED
    with pytest.raises(ValueError):
        Geosint(providers=["nope"])
