"""Named-place checks: name matching on the distinctive part, type families, photo comparison guards."""

import numpy as np
from PIL import Image

from geosint import refdata, text
from geosint.verify import landmark

GENERIC = {"tower", "turm", "church", "kirche"}


def test_names_match_on_the_distinctive_part():
    assert text.similar("Alpha Tower", "ALPHA-TURM", GENERIC) == 1.0
    assert text.similar("Alphatower", "Alpha Tower", GENERIC) == 1.0
    assert text.similar("Älpha Tower", "Alpha", GENERIC) == 1.0  # accents ignored
    assert text.similar("Alpha Tower", "Beta Tower", GENERIC) < landmark.NAME_MATCH
    assert text.similar("Tower", "Alpha Tower", GENERIC) == 0.0  # a type word alone names nothing


def test_type_families_are_complete_and_cited():
    d = refdata.load("type_families.toml")
    assert d["meta"]["source"] and d["meta"]["url"]
    for fam in d["family"].values():
        assert fam["label"] and fam["wikidata"] and fam["osm"] and fam["kinds"]
        assert all(q.startswith("Q") for q in fam["wikidata"])


def test_families_follow_the_clue_kinds():
    assert "water" in landmark.families_for({"water"})
    assert "water" not in landmark.families_for({"text"})
    some = next(iter(refdata.load("type_families.toml")["family"].values()))
    assert landmark.osm_family(some["osm"][0]) in refdata.load("type_families.toml")["family"]
    assert landmark.osm_family("nonexistent=tag") == ""


def _texture(seed, size=(640, 480)):
    rng = np.random.default_rng(seed)
    small = rng.integers(0, 255, (size[1] // 8, size[0] // 8), dtype=np.uint8)
    return Image.fromarray(small).resize(size, Image.NEAREST).convert("RGB")


def test_keypoints_match_the_same_scene_not_another():
    a = _texture(1)
    shifted = a.crop((30, 20, 640, 480)).resize((640, 480))
    assert landmark.keypoint_inliers(a, shifted) >= landmark.STRONG_INLIERS
    assert landmark.keypoint_inliers(a, _texture(2)) < landmark.WEAK_INLIERS


def test_strips_never_match():
    a = _texture(3)
    strip = a.crop((0, 200, 640, 260))
    assert landmark.keypoint_inliers(a, strip) == 0
