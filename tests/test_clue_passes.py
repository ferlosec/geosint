"""Clue passes: every category asked for, quarter crops mapped back, duplicates merged, landmark answers kept."""

from geosint.clues import fuse, prompt
from geosint.clues.providers import ProviderOutput


def clue(kind, label, bbox, **kw):
    return {"kind": kind, "label": label, "bbox": bbox, "confidence": 0.6, **kw}


def test_prompt_asks_for_every_category():
    text = prompt.build()
    for cat in prompt.CATEGORIES:
        assert f"- {cat}:" in text
    assert "none_visible" in text and "landmarks" in text
    assert "none_visible" in prompt.tile() and prompt.STRICT in prompt.strict()


def test_tile_box_maps_to_image_and_merges_with_full_pass():
    full = ProviderOutput("p", "m", {"clues": [clue("building", "tower", [0.55, 0.55, 0.95, 0.95])]})
    tile = ProviderOutput("p", "m", {"clues": [clue("building", "tall tower", [0.25, 0.25, 0.92, 0.92]),
                                               clue("road", "kerb", [0.1, 0.8, 0.3, 0.9])]},
                          tile=[0.4, 0.4, 1.0, 1.0], pass_name="tile")
    f = fuse.fuse([full, tile])
    assert f.providers == ["p"]
    kinds = sorted(c.kind for c in f.clues)
    assert kinds == ["building", "road"]  # overlapping boxes of one kind are one object
    kerb = next(c for c in f.clues if c.kind == "road")
    assert kerb.bbox == [0.46, 0.88, 0.58, 0.94]


def test_text_clues_merge_only_on_equal_text():
    a = ProviderOutput("p", "m", {"clues": [clue("text", "sign", [0, 0, 0.5, 0.5], value="ABC")]})
    b = ProviderOutput("p", "m", {"clues": [clue("text", "sign", [0, 0, 0.5, 0.5], value="XYZ")]}, tile=[0, 0, 1, 1], pass_name="tile")
    assert len(fuse.fuse([a, b]).clues) == 2


def test_missing_categories_and_none_visible():
    out = ProviderOutput("p", "m", {"clues": [clue("text", "sign", None, value="ABC")],
                                    "none_visible": ["water", "not-a-category"]})
    f = fuse.fuse([out])
    assert f.none_visible == {"water"}
    assert "water" not in f.missing() and "text" not in f.missing() and "terrain" in f.missing()


def test_landmark_answers_are_kept_as_hypotheses_without_people():
    out = ProviderOutput("p", "m", {"clues": [], "landmarks": [
        {"name": "<place>", "reason": "tower shape", "confidence": 0.4},
        {"name": "<place>", "reason": "again", "confidence": 0.2},
        {"name": "a woman", "reason": "x"},
    ]})
    f = fuse.fuse([out])
    assert [(g.name, g.lat) for g in f.landmarks] == [("<place>", None)]


def test_tile_errors_do_not_mark_the_provider_failed():
    ok = ProviderOutput("p", "m", {"clues": [clue("sky", "clear sky", None)]})
    bad = ProviderOutput("p", "m", error="timeout", tile=[0, 0, 0.6, 0.6], pass_name="tile")
    f = fuse.fuse([ok, bad])
    assert not f.errors and f.log == ["p tile pass failed: timeout"]
