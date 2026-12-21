"""Page URLs, Ollama model fallback, terrain, street level, panel helpers, CLI options."""

import io
import json

import httpx
import numpy as np
import pytest
from PIL import Image

from geosint import cli, config, inputs, pages, streetlevel, terrain
from geosint.clues import providers
from geosint.engine import Engine, Options
from geosint.models import (
    CANT_CHECK,
    CONFLICT,
    MATCH,
    NOT_FOUND,
    Candidate,
    Clue,
    Evidence,
    InputInfo,
    Result,
)
from geosint.verify import overpass


def _jpeg(w: int, h: int, color=(120, 140, 160)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, "JPEG")
    return buf.getvalue()


PAGE = """<!doctype html><html><head><title>Old Town</title>
<meta property="og:image" content="/img/lead.jpg">
<meta name="twitter:image" content="https://cdn.example.org/img/lead.jpg">
<link rel="icon" href="/favicon.ico"></head><body>
<img src="/static/logo.png" alt="site logo">
<img src="thumbs/small.jpg" width="120" height="80">
<img data-src="/img/square.jpg" class="lazy">
<img srcset="/img/w400.jpg 400w, /img/w1600.jpg 1600w">
<img src="/img/copy.jpg">
<img src="data:image/png;base64,AAAA">
</body></html>"""


class FakeNet:
    offline = False

    def __init__(self, routes):
        self.routes = routes
        self.log = []

    def get_bytes(self, url, engine=""):
        if url not in self.routes:
            raise httpx.HTTPError(f"404 {url}")
        body, ctype = self.routes[url]
        return body, {"status": 200, "content_type": ctype, "url": url}


def test_page_url_lists_images_and_stores_nothing(tmp_path):
    lead, square, big = _jpeg(1200, 800), _jpeg(900, 900, (10, 20, 30)), _jpeg(1600, 900, (200, 10, 10))
    net = FakeNet({
        "https://news.example.org/story": (PAGE.encode(), "text/html; charset=utf-8"),
        "https://news.example.org/img/lead.jpg": (lead, "image/jpeg"),
        "https://cdn.example.org/img/lead.jpg": (lead, "image/jpeg"),  # same bytes: dropped as duplicate
        "https://news.example.org/img/square.jpg": (square, "image/jpeg"),
        "https://news.example.org/img/w1600.jpg": (big, "image/jpeg"),
        "https://news.example.org/thumbs/small.jpg": (_jpeg(120, 80, (90, 90, 90)), "image/jpeg"),
        "https://news.example.org/img/copy.jpg": (_jpeg(200, 150), "image/jpeg"),  # small images are kept
    })
    with pytest.raises(pages.WebPage) as exc:
        inputs.download("https://news.example.org/story", net, tmp_path)
    assert str(exc.value) == "That's a web page, not an image."
    page = exc.value.page
    assert page.title == "Old Town"
    assert [im.url.rsplit("/", 1)[1] for im in page.images] == ["lead.jpg", "small.jpg", "square.jpg", "w1600.jpg", "copy.jpg"]
    assert (page.images[0].format, page.images[0].width, page.images[0].height) == ("JPEG", 1200, 800)
    assert not (tmp_path / "files").exists() or not list((tmp_path / "files").iterdir())
    # picking one records image URL and page URL
    res = inputs.save(page.images[2].data, page.images[2].url, tmp_path, name=page.images[2].name, source_page=page.url)
    assert res.info.format == "JPEG" and (res.info.width, res.info.height) == (900, 900)
    log = json.loads((tmp_path / "sources.jsonl").read_text().splitlines()[-1])
    assert log["source_url"].endswith("/img/square.jpg") and log["source_page"] == "https://news.example.org/story"


def test_non_image_response_is_refused(tmp_path):
    net = FakeNet({"https://api.example.org/x": (b'{"a": 1}', "application/json")})
    with pytest.raises(pages.NotImage, match=r"Not an image \(content-type: application/json\)"):
        inputs.download("https://api.example.org/x", net, tmp_path)
    assert not (tmp_path / "files").exists()


def test_stored_html_pages_are_purged(tmp_path):
    files = tmp_path / "files"
    files.mkdir()
    page = files / "aaaa.html"
    page.write_text("<html></html>")
    keep = files / "bbbb.jpg"
    keep.write_bytes(_jpeg(400, 400))
    (tmp_path / "sources.jsonl").write_text(json.dumps({"path": str(page)}) + "\n" + json.dumps({"path": str(keep)}) + "\n")
    inputs.purge_pages(tmp_path)
    assert not page.exists() and keep.exists()
    assert "aaaa" not in (tmp_path / "sources.jsonl").read_text()


class FakeOllama:
    def __init__(self, tags, caps):
        self.tags, self.caps = tags, caps

    def get(self, url, timeout=0):
        return httpx.Response(200, json={"models": [{"name": n} for n in self.tags]}, request=httpx.Request("GET", url))

    def post(self, url, json=None, timeout=0):
        return httpx.Response(200, json={"capabilities": self.caps.get(json["model"], ["completion"])}, request=httpx.Request("POST", url))


def test_ollama_lists_only_models_the_server_says_read_images(monkeypatch):
    fake = FakeOllama(["<text-model>", "<vision-model>"], {"<vision-model>": ["completion", "vision"]})
    monkeypatch.setattr(httpx, "get", fake.get)
    monkeypatch.setattr(httpx, "post", fake.post)
    assert providers.ollama_vision(config.Config()) == ["<vision-model>"]


def test_no_vision_model_stops_before_clues(monkeypatch, tmp_path):
    fake = FakeOllama(["<text-model>"], {})
    monkeypatch.setattr(httpx, "get", fake.get)
    monkeypatch.setattr(httpx, "post", fake.post)
    monkeypatch.setattr(providers, "find_ollama", lambda cfg: "this machine")
    cfg = config.Config()
    assert providers.ollama_vision(cfg) == []
    img = tmp_path / "x.jpg"
    img.write_bytes(_jpeg(640, 480))
    called = []
    monkeypatch.setattr(providers, "run", lambda *a, **k: called.append(a))
    r = Engine(cfg, inputs.Net(offline=True), provider_names=["ollama"]).run(img, inputs.describe(img), Options())
    assert not called and r.verdict == "UNRESOLVED"
    assert any(n.startswith("No installed Ollama model reads images") for n in r.notes)
    assert r.notes[-1].startswith("Can't locate: no model of Ollama can read images")


def test_terrain_zoom_and_mesh():
    assert terrain.zoom_for(200) == 15 and terrain.zoom_for(2000) == 13 and terrain.zoom_for(50000) == 10
    t = terrain.Terrain(1.05, 2.5, 14, 1000.0, np.linspace(0, 90, 16).reshape(4, 4), b"", (1.06, 2.49))
    m = terrain.mesh(t, 0.1, exaggeration=1.0)
    assert len(m) == 4 and len(m[0]) == 4
    assert m[0][0][:2] == [-50.0, 50.0] and m[3][3][:2] == [50.0, -50.0]  # north-west to south-east
    assert m[0][0][2] == 0.0 and m[3][3][2] == pytest.approx(9.0)
    x, y = t.local(1.05, 2.5)
    assert (x, y) == (0.0, 0.0)
    assert t.height_at(1.05, 2.5) in t.heights


def test_terrain_decodes_terrarium(monkeypatch, tmp_path):
    monkeypatch.setenv("GEOSINT_CACHE_DIR", str(tmp_path))
    elev = Image.new("RGB", (256, 256), (128, 100, 0))  # 128*256 + 100 - 32768 = 100 m
    buf = io.BytesIO()
    elev.save(buf, "PNG")
    tiles = {}

    class Net:
        offline, cache_days = False, 30

        def get_bytes(self, url, engine=""):
            tiles[url] = True
            return (buf.getvalue() if "terrarium" in url else _jpeg(256, 256)), {}

    t = terrain.load(Net(), 1.05, 2.5, 300, grid=8)
    assert t.heights.shape == (8, 8) and np.allclose(t.heights, 100.0)
    assert len(tiles) == 18 and t.texture[:2] == b"\xff\xd8"
    t2 = terrain.load(Net(), 1.05, 2.5, 300, grid=8)  # second load reads the tile cache
    assert len(tiles) == 18 and np.allclose(t2.heights, 100.0)


def test_streetlevel_needs_token():
    assert streetlevel.nearest(None, config.Config(), 1.0, 2.5) is None


def test_streetlevel_picks_nearest_and_hides_token(monkeypatch):
    calls = []
    monkeypatch.setattr(streetlevel, "commons", lambda *a, **k: [])
    monkeypatch.setattr(streetlevel, "panoramax", lambda *a, **k: [])
    monkeypatch.setattr(streetlevel, "kartaview", lambda *a, **k: [])

    class Net:
        def request(self, method, url, params=None, engine=""):
            calls.append(params)
            return {"status": 200, "json": {"data": [
                {"id": "1", "thumb_1024_url": "https://t/1.jpg", "computed_geometry": {"coordinates": [2.5010, 1.0500]}},
                {"id": "2", "thumb_1024_url": "https://t/2.jpg", "computed_geometry": {"coordinates": [2.50005, 1.0500]}},
                {"id": "3", "computed_geometry": {"coordinates": [2.5, 1.05]}},  # no image
            ]}}

    cfg = config.Config()
    cfg.keys["mapillary"] = "MLY|secret"
    best = streetlevel.nearest(Net(), cfg, 1.05, 2.5)
    assert best["id"] == "Mapillary 2" and best["distance_m"] < 10 and best["source"] == "Mapillary"
    assert calls[0]["access_token"] == "MLY|secret"
    from geosint.net import _scrub

    assert _scrub(calls[0])["access_token"] == "***"


def _panel_result() -> Result:
    r = Result(input=InputInfo(path="x.jpg", sha256="0" * 64, size=1, media_type="image"), verdict="NARROWED")
    r.candidates = [Candidate(name="<place a>", lat=1.0, lon=2.0, radius_m=210, score=0.8, providers=["p1"], country="AA"),
                    Candidate(name="<place b>", lat=3.0, lon=4.0, radius_m=300, score=0.6, providers=["p2"])]
    r.evidence = [
        Evidence("<feature>", "overpass", "<name> at 70 m", MATCH, candidates=[1], engine="overpass",
                 detail={"clues": [2], "feature": "<type>", "lat": 1.0005, "lon": 2.0005, "name": "<name>", "distance_m": 70}),
        Evidence("<feature>", "overpass", "not on the map within 300 m", NOT_FOUND, candidates=[2], engine="overpass", detail={"clues": [2]}),
        # one text clue, two checks at one place: its type and its name
        Evidence("<shop>", "overpass", "not on the map within 210 m", NOT_FOUND, candidates=[1], engine="overpass", detail={"clues": [1], "feature": "<type>"}),
        Evidence("<shop>", "overpass", "not on the map within 210 m", NOT_FOUND, candidates=[1], engine="overpass", detail={"clues": [1], "feature": "name:<sign>"}),
        Evidence("shadows, sun", "solar", "sun 170° 55°", MATCH, candidates=[1], engine="sun"),
        Evidence("shadows fall", "solar", "sun azimuth 170°, expected 20°", CONFLICT, candidates=[2], engine="sun"),
        Evidence("resembles <landmark>", "Wikidata Q11", "<landmark>, a tower, mapped 3 m from its recorded position", MATCH, candidates=[1],
                 engine="landmark", detail={"lat": 1.001, "lon": 2.001, "name": "<landmark>", "distance_m": 0}),
        Evidence("<person words>", "p1", "model observation (hypothesis)", "INFO", engine="clues"),
    ]
    r.clues = [Clue("text", "<sign>"), Clue("building", "<feature>"), Clue("vegetation", "<plants>")]
    return r


def test_one_map_line_per_clue_and_place():
    """A clue that fits two mapped features of one place gets one line: the rarer feature, then the nearer."""
    from geosint import signals

    r = _panel_result()
    r.evidence = [
        Evidence("<feature>", "overpass", "<far> at 250 m", MATCH, candidates=[1], engine="overpass",
                 detail={"clues": [2], "feature": "<type a>", "specificity": 0.4, "lat": 1.002, "lon": 2.0, "name": "<far>", "distance_m": 250}),
        Evidence("<feature>", "overpass", "<near> at 70 m", MATCH, candidates=[1], engine="overpass",
                 detail={"clues": [2], "feature": "<type b>", "specificity": 0.4, "lat": 1.0005, "lon": 2.0, "name": "<near>", "distance_m": 70}),
        Evidence("<feature>", "overpass", "<rare> at 300 m", MATCH, candidates=[2], engine="overpass",
                 detail={"clues": [2], "feature": "<type c>", "specificity": 0.9, "lat": 3.003, "lon": 4.0, "name": "<rare>", "distance_m": 300}),
        Evidence("<feature>", "overpass", "<common> at 20 m", MATCH, candidates=[2], engine="overpass",
                 detail={"clues": [2], "feature": "<type a>", "specificity": 0.4, "lat": 3.0002, "lon": 4.0, "name": "<common>", "distance_m": 20}),
    ]
    row = next(x for x in signals.rows(r) if x["id"] == "C2")
    assert len(row["checks"]) == 4  # every check stays on the row
    assert [(p["name"], p["candidates"]) for p in row["points"]] == [("<near>", [1]), ("<rare>", [2])]
    assert signals.at(row, 1)["text"] == "<near> at 70 m"  # the row says what the line shows


def test_signals_one_row_per_id_everywhere():
    from geosint import signals

    rows = signals.rows(_panel_result())
    ids = [x["id"] for x in rows]
    assert len(ids) == len(set(ids))  # unique, never repeated
    by = {x["id"]: x for x in rows}
    # one outcome per clue per place: two checks of one clue merge, a missing map feature is NOT FOUND, never a conflict
    assert signals.outcome(by["C1"], 1) == NOT_FOUND and len(by["C1"]["checks"]) == 2 and list(by["C1"]["at"]) == [1]
    assert signals.outcome(by["C2"], 1) == MATCH and signals.outcome(by["C2"], 2) == NOT_FOUND
    assert by["C2"]["source"] == "OpenStreetMap" and by["C2"]["points"][0]["distance_m"] == 70
    assert all(p["result"] in (MATCH, CONFLICT) for x in rows for p in x["points"])  # not found is never drawn
    named = next(x for x in rows if x["kind"] == "landmark")
    assert named["id"] in ("C4", "C5") and named["clue"] == 0  # a signal from no clue gets the next free ID
    assert signals.outcome(by["C3"], 1) == CANT_CHECK and by["C3"]["at"]  # every clue has a row, even when it can't be checked
    assert signals.cant_check(rows, 1)[0] == 1
    assert signals.tally(rows, 1) == {"matched": 3, "not_found": 1, "conflicts": 0, "cant": 1}
    assert signals.tally(rows, 2)["conflicts"] == 1 and signals.tally(rows, 2)["not_found"] == 1
    order = [x["id"] for x in sorted(signals.checked(rows), key=signals.strength)]
    assert order[0] == named["id"] and order[-1] == "C1"  # a named place first, not found last
    # a contradiction outranks a match of the same clue; a name match outranks a type match
    ck = lambda res, feature="": {"result": res, "check": res, "source": "", "engine": "overpass", "detail": {"feature": feature}}  # noqa: E731
    assert signals.merge([ck(MATCH), ck(CONFLICT)])["result"] == CONFLICT
    assert signals.merge([ck(MATCH, "<type>"), ck(MATCH, "name:<sign>")])["check"]["detail"]["feature"] == "name:<sign>"
    assert signals.merge([ck(NOT_FOUND), ck(MATCH)])["result"] == MATCH


def test_panel_words_and_layout_helpers():
    from geosint import answer, signals, web

    r = _panel_result()
    r.place, r.city, r.country, r.country_name, r.level = "<place a>, <district>", "<city>", "AA", "<country>", "city"
    assert answer.title_of(r) == "<place a>, <city>, <country>"
    assert "#" not in answer.title_of(r) and "unverified" not in answer.title_of(r)
    tiles = {t[0]: t for t in web.tiles_for(r, 1, signals.rows(r))}
    assert tiles["checks"][2] == "3 matched" and tiles["checks"][4] == "1 not found · 0 conflicts"
    assert "FAIL" not in " ".join(map(str, tiles["checks"])) and "/" not in tiles["checks"][2]
    r2 = _panel_result()
    r2.evidence, r2.no_checks = [], "<reason>"
    t = {x[0]: x for x in web.tiles_for(r2, 1, [])}["checks"]
    assert t[2] == "None ran" and t[5] == "No checks ran: <reason>" and "0 of 0" not in " ".join(map(str, t))
    assert web.short_file("a" * 40 + ".jpeg") == "a" * 28 + "….jpeg"
    assert web.short("<a very long place name here>") == "<a very long place name…"
    html_ = web.summary_html(["<scene> [C2]."], {"C2": MATCH})
    assert "gsPick('C2')" in html_ and "&lt;scene&gt;" in html_


def test_features_carry_clue_ids():
    clues = [Clue("text", "sign", value="LEKARNA", osm=["pharmacy"]), Clue("landmark", "church", osm=["church", "pharmacy"]),
             Clue("text", "shop sign", attrs={"brand": "Abcdefghij"})]
    feats = {f.key: f.clues for f in overpass.features_for(clues)}
    assert feats["pharmacy"] == [1, 2] and feats["church"] == [2] and feats["name:abcdefghij"] == [3]


def test_cli_image_api_key_and_model(monkeypatch):
    seen = {}
    monkeypatch.setattr(cli.App, "run", lambda self, target, opts, pick="": seen.update(target=target, cfg=self.cfg) or None)
    assert cli.main(["--image", "photo.jpg", "--providers", "openai", "--api-key", "sk-test", "--model", "gpt-x"]) == 1
    assert seen["target"] == "photo.jpg"
    assert seen["cfg"].keys["openai"] == "sk-test" and seen["cfg"].models["openai"] == "gpt-x"
    with pytest.raises(SystemExit):
        cli.main(["a.jpg", "--image", "b.jpg"])
    opts = cli.build_parser()._option_string_actions
    assert "--guess" in opts and sorted(o for o in opts if o.startswith("--h")) == ["--help", "--host"]


def test_text_spacing():
    from geosint import text

    assert text.spaced("AbcdefGhijk") == "Abcdef Ghijk"
    kept = ("McAbcd's", "iAbcd", "AbcDef", "ABCDEF")  # short lower-case prefix or run before a capital, all capitals
    assert [text.spaced(x) for x in kept] == list(kept)


def test_generic_features_are_capped_and_never_enough_alone():
    F = overpass.Feature
    square, forest, bollard = F("square", "square", [], 0.2), F("forest", "forest", [], 0.1), F("bollard", "bollard", [], 0.1)
    cathedral = F("cathedral", "cathedral", [], 0.9)
    assert overpass.strength([square, forest, bollard]) == 0.0
    assert overpass.strength([cathedral, square, forest, bollard]) == 0.9 + overpass.GENERIC_CAP


def test_stated_capture_time_is_checked_not_windowed(tmp_path):
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent))
    import cases

    from geosint.net import Net

    fx = json.loads(cases.FIXTURES.joinpath("street.json").read_text("utf-8"))
    fx["output"]["sun"]["sun_elevation_deg"] = 15  # low sun: far from the sun at the recorded capture time
    path = tmp_path / "street.json"
    path.write_text(json.dumps(fx), "utf-8")
    cfg = config.load()
    cfg.offline = True
    net = Net(offline=True, fixtures=cases.CACHE / "http")
    case = next(c for c in cases.CASES if c.name == "street")
    r = Engine(cfg, net).run(case.path, inputs.describe(case.path), Options(fixtures=[path]))
    # a shadow estimate that disagrees with the sun is shown, but cannot fail the time
    assert r.time.verdict == "" and r.time.capture_local == "12:41" and "does not count" in r.time.check
    assert not any(e.engine in ("time", "sun") and e.result == CONFLICT for e in r.evidence)
