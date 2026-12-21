from geosint.clues import fuse, providers
from geosint.clues.providers import ProviderOutput


def out(provider, clues, cands=None, sun=None):
    return ProviderOutput(provider, "m", data={"clues": clues, "candidates": cands or [], "sun": sun or {}})


def test_people_dropped_and_bbox_clamped():
    f = fuse.fuse([out("a", [
        {"kind": "landmark", "label": "woman in red coat", "confidence": 0.9},
        {"kind": "landmark", "label": "church tower", "confidence": 0.8, "bbox": [-0.1, 0.2, 1.4, 0.9], "osm": ["church", "not_a_key"]},
    ])])
    assert f.dropped_people == 1
    assert len(f.clues) == 1
    c = f.clues[0]
    assert c.bbox == [0.0, 0.2, 1.0, 0.9]
    assert c.osm == ["church"]


def test_merge_across_providers():
    f = fuse.fuse([
        out("gemini", [{"kind": "text", "label": "sign", "value": "LEKARNA", "confidence": 0.7, "language": "sl"}]),
        out("openai", [{"kind": "text", "label": "pharmacy sign", "value": "Lekarna", "confidence": 0.9}]),
    ])
    assert len(f.clues) == 1
    assert f.clues[0].providers == ["gemini", "openai"]
    assert f.clues[0].confidence == 0.9


def test_candidates_capped_and_coords_validated():
    cands = [{"name": f"P{i}", "lat": 999, "lon": 1, "confidence": 0.5} for i in range(8)]
    f = fuse.fuse([out("a", [], cands)])
    assert len(f.guesses) == 5
    assert all(g.lat is None for g in f.guesses)


def test_sun_median_vote():
    f = fuse.fuse([
        out("a", [], sun={"shadows_visible": True, "sun_elevation_deg": 30, "elevation_uncertainty_deg": 10}),
        out("b", [], sun={"shadows_visible": True, "sun_elevation_deg": 40, "elevation_uncertainty_deg": 10}),
        out("c", [], sun={"shadows_visible": True, "sun_elevation_deg": 34, "elevation_uncertainty_deg": 10}),
    ])
    assert f.sun["sun_elevation_deg"] == 34
    assert f.sun["votes"] == 3


def test_errors_recorded():
    f = fuse.fuse([ProviderOutput("openai", "m", error="HTTP 401")])
    assert f.errors == {"openai": "HTTP 401"}
    assert f.providers == []


def test_parse_json_fenced():
    assert providers.parse_json('noise ```json\n{"clues": []}\n``` tail') == {"clues": []}
