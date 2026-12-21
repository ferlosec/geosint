from pathlib import Path

from PIL import Image

from geosint import config, inputs, text
from geosint.config import tomllib
from geosint.geo import links
from geosint.models import DETECTED, NONE, Candidate, Clue, Evidence, InputInfo, Result
from geosint.provenance import authenticity, jpeg, metadata
from geosint.report import explain, sundiagram
from geosint.verify import overpass, weather


def test_text_fold_and_regex():
    assert text.fold("TelekomSlovenije") == text.fold("Telekom Slovenije") == text.fold("TELEKOM  slovenije") == "telekomslovenije"
    assert text.words("a.Bcdef") == ["a", "Bcdef"]
    assert text.name_regex("Telekom Slovenije") == "Telekom[ .'’-]?Slovenije"
    assert text.clean(" a\tb\u0000c ") == "a b c"


def test_name_feature_uses_tolerant_regex():
    fs = overpass.features_for([Clue("text", "sign", value="TelekomSlovenije", attrs={"brand": "TelekomSlovenije"})])
    sel = fs[0].selectors[0]
    assert "Telekom[ .'’-]?Slovenije" in sel and fs[0].specificity == 1.0
    assert overpass._matches(sel, {"name": "Telekom Slovenije"}, "node")
    assert overpass._matches(sel, {"name": "TELEKOM-SLOVENIJE"}, "node")


def test_every_feature_has_specificity():
    d = tomllib.loads((Path(__file__).parents[1] / "src/geosint/data/osm_features.toml").read_text("utf-8"))
    assert set(d["specificity"]) == set(d["features"])
    assert d["specificity"]["cathedral"] > d["specificity"]["cafe"]


def test_jpeg_ijg_quality(tmp_path):
    p = tmp_path / "q.jpg"
    Image.new("RGB", (64, 64), (90, 120, 150)).save(p, "JPEG", quality=73)
    t = jpeg.read(p)
    assert t.is_jpeg and t.ijg_quality == 73 and t.subsampling == "4:2:0"
    assert jpeg.read(tmp_path / "missing.jpg").is_jpeg is False


def test_jpeg_custom_tables(tmp_path):
    p = tmp_path / "c.jpg"
    custom = [list(range(1, 65)), [9] * 64]
    Image.new("RGB", (64, 64)).save(p, "JPEG", qtables=custom)
    t = jpeg.read(p)
    assert t.ijg_quality is None and t.estimated_quality is not None
    assert t.encoder.startswith("custom tables")


def test_reencoded_camera_jpeg_flagged(tmp_path):
    exif = Image.Exif()
    exif[0x010F], exif[0x0110] = "Canon", "EOS R6"
    p = tmp_path / "IMG-20240314-WA0007.jpg"
    Image.new("RGB", (320, 240), (100, 110, 120)).save(p, "JPEG", quality=80, exif=exif.tobytes())
    md = metadata.read(p)
    a = authenticity.assess(p, md, Image.open(p).convert("RGB"))
    rows = {e.clue: e for e in a.checks}
    assert rows["JPEG re-saved after capture"].result == DETECTED
    assert a.verdict == "EDITED" and "re-saved" in a.method
    assert rows["Platform traces"].result == DETECTED and "WhatsApp" in rows["Platform traces"].check
    assert rows["C2PA manifest"].result == NONE


def test_platform_iptc_marker():
    hits = authenticity.platform_traces("x.jpg", {"IPTC:SpecialInstructions": "FBMD01000a8e0300"})
    assert [h["platform"] for h in hits] == ["Facebook"]


def test_weather_labels_from_data():
    assert weather.sky_label(10) == "clear" and weather.sky_label(76) == "mostly cloudy" and weather.sky_label(100) == "overcast"
    assert weather.describe(13, 0.0, 0, 30) == "clear (cloud 13%), dry (0.0 mm), 30°C"
    assert "snow on ground 2 cm" in weather.describe(100, 0.1, 0.02, 1)


def test_links():
    ln = links(1.05, 2.5, 270)
    assert ln["google_maps"] == "https://www.google.com/maps?q=1.050000,2.500000"
    assert "heading=270" in ln["street_view"] and ln["openstreetmap"].endswith("mlat=1.050000&mlon=2.500000&zoom=17")
    assert "earth.google.com" in ln["google_earth_3d"]


def test_search_links_never_carry_the_image():
    d = inputs.search_links("https://example.org/a b.jpg")  # the service would see the unblurred faces
    assert d == inputs.search_links("") and all("example.org" not in u for u in d.values())
    assert d["Google Lens"] == "https://lens.google.com/"


def test_save_key_keeps_settings(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text('cache_days = 7\n\n[models]\nopenai = "x"\n', "utf-8")
    config.save_key("gemini", 'k"ey', p)
    d = tomllib.loads(p.read_text("utf-8"))
    assert d == {"cache_days": 7, "models": {"openai": "x"}, "keys": {"gemini": 'k"ey'}}


def _result():
    r = Result(input=InputInfo(path="/x/p.jpg", sha256="0" * 64, size=1, media_type="image"), version="0.1.0")
    r.verdict, r.radius_m, r.place, r.lat, r.lon = "NARROWED", 210, "<place>", 1.0, 2.0
    c = Candidate("<square>, <district>, AA", 1.0, 2.0, "AA", score=0.82, radius_m=300, providers=["<provider>"])
    c.checks = {"overpass": "1/2", "sun": "MATCH"}
    r.candidates = [c]
    r.evidence = [
        Evidence("<feature>", "overpass", "<name> at 70 m", "MATCH", [1], "overpass", detail={"near": "<name> at 70 m"}),
        Evidence("<shop>", "overpass", "not on the map within 300 m", "NOT FOUND", [1], "overpass"),
        Evidence("shadows, sun est. 55°±12°", "solar", "sun 170° 55° at <time>", "MATCH", [1], "sun"),
    ]
    r.authenticity.camera, r.authenticity.captured = "<make> <model>", "2000:01:02 03:04:05"
    r.metadata = {"Make": "<make>", "BodySerialNumber": "present (redacted)"}
    return r


def test_explanation_from_evidence():
    r = _result()
    t = explain.candidate(r, 1)
    assert "1 of 2 map features found within 300 m: <name> at 70 m; not on the map: <shop>." in t
    assert "Sun position agrees with the shadows" in t


def test_share_safe_summary_has_no_exif():
    s = explain.summary(_result())
    from geosint import answer

    assert s.splitlines()[1].startswith(f"Location: {answer.of(_result()).title}") and "1.00000, 2.00000" in s
    for leak in ("<make>", "2000:01:02", "Serial", "/x/p.jpg"):
        assert leak not in s


def test_sun_diagram():
    r = _result()
    r.time.date, r.time.utc_offset, r.time.estimate_deg, r.time.tolerance_deg = "2018-08-22", "+02:00", 55, 12
    r.time.sun_azimuth, r.time.sun_elevation = 170, 55
    svg = sundiagram.svg(r)
    assert svg.startswith("<svg") and "<script" not in svg and "#f43f5e" in svg and "polyline" in svg
    r.time.date = ""
    assert sundiagram.svg(r) == ""


def test_language_and_script_names_normalised():
    from geosint.clues import fuse

    assert fuse.language_code("Czech") == fuse.language_code("čeština") == fuse.language_code("cs-CZ") == "cs"
    assert fuse.language_code("") == "" and fuse.language_code("klingon gibberish") == ""
    assert fuse.script_code("latin") == "Latn" and fuse.script_code("Cyrl") == "Cyrl"


def test_descriptions_are_not_searched_as_names():
    labels = [
        Clue("text", "inscription on the statue", value="MILUJTE SE", attrs={"name": "inscription on the statue"}),
        Clue("landmark", "gothic church towers", attrs={"name": "church towers"}),
        Clue("landmark", "gothic church with twin spires", attrs={"name": "Church of Our Lady before Týn"}),
    ]
    keys = [f.key for f in overpass.features_for(labels)]
    assert keys == ["name:churchofourladybeforetýn"]


def test_ollama_retries_without_json_grammar(monkeypatch):
    from geosint.clues import providers

    calls = []

    class FakeNet:
        def request(self, method, url, json_body=None, **kw):
            calls.append("format" in json_body)
            if len(calls) == 1:
                return {"status": 500, "json": {"error": "grammar stack"}, "cached": False}
            return {"status": 200, "json": {"message": {"content": "{}"}}, "cached": False}

    cfg = config.load()
    from geosint.clues import catalog

    providers._ollama(catalog.get("ollama"), "m", "AA==", "image/jpeg", "x", cfg, FakeNet(), True)
    assert calls == [True, False]


def test_landmark_names_match_across_languages_and_inflection():
    stems = overpass.name_stems("Statue of Jan Hus")
    assert stems == ["jan", "hus"]
    assert overpass.name_match(stems, {"name": "Pomník mistra Jana Husa", "historic": "memorial"})
    assert overpass.name_match(stems, {"name": "Pomník", "name:en": "Jan Hus Memorial"})
    assert not overpass.name_match(stems, {"name": "Pomník Jana Palacha"})
    fs = overpass.features_for([Clue("landmark", "bronze statue group", attrs={"name": "Statue of Jan Hus"})])
    assert fs[0].tokens == ["jan", "hus"] and '[~"^(name|' in fs[0].selectors[0]


def test_name_a_candidate_was_geocoded_from_is_not_evidence():
    from geosint.engine import _same_name

    ft = overpass.features_for([Clue("building", "decorated square", attrs={"name": "Grote Markt"})])[0]
    assert _same_name(ft, "Grote Markt, Belgium")
    assert not _same_name(ft, "Provinciaal Hof, Bruges")


def _cand(name, lat, lon, strength, overpass_="2/2"):
    return Candidate(name=name, lat=lat, lon=lon, strength=strength, checks={"overpass": overpass_}, providers=["p1"])


def _verdict(cands):
    from geosint.engine import Engine

    eng = Engine.__new__(Engine)
    eng._heading = None
    r = Result(input=InputInfo(path="x.jpg", sha256="0" * 64, size=1, media_type="image"))
    eng._verdict(r, cands, True, [])
    return r


def test_equally_supported_candidates_block_narrowed():
    r = _verdict([_cand("<place a>", 0.0, 0.0, 1.0), _cand("<place b>", 0.5, 0.5, 1.0)])
    assert r.verdict == "UNRESOLVED" and any("equally well" in n for n in r.notes)
    r = _verdict([_cand("<place b>", 0.5, 0.5, 2.0), _cand("<place a>", 0.0, 0.0, 0.5, "1/2")])
    assert r.verdict == "NARROWED"


def test_countries_and_seas_are_not_candidates():
    from geosint.verify import geocode

    def place(**kw):
        return geocode._place({"lat": "0", "lon": "0", "display_name": "x", **kw}, False)

    from geosint.engine import BROAD_TYPES

    def broad(p):
        return p.rank <= 4 or bool({p.addresstype, p.kind.split("=")[-1]} & BROAD_TYPES)

    assert broad(place(category="boundary", type="administrative", addresstype="country", place_rank=4))
    assert broad(place(category="place", type="sea", addresstype="sea", place_rank=2))
    assert not broad(place(category="boundary", type="administrative", addresstype="province", place_rank=7))  # a city filed as a province
    assert not broad(place(category="place", type="square", addresstype="square", place_rank=26))


def test_generic_words_are_not_names():
    clues = [
        Clue("landmark", "sign", attrs={"name": "SPIAGGIA BEACH"}),
        Clue("text", "pharmacy sign", value="LEKARNA", attrs={"name": "Lekarna"}),
        Clue("text", "shop sign", value="a.Bcdef", attrs={"brand": "a.Bcdef"}),
    ]
    assert [f.label for f in overpass.features_for(clues)] == ['"a.Bcdef"']
