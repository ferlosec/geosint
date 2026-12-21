"""Face detection is for blurring only. The tests draw their own images; no photo of a person is stored."""

import numpy as np
from PIL import Image

from geosint import faces


def test_flat_and_noise_images_have_no_faces():
    rng = np.random.default_rng(0)
    assert faces.detect(Image.new("RGB", (640, 480), (128, 128, 128))) == []
    assert faces.detect(Image.fromarray(rng.integers(0, 255, (480, 640, 3), dtype=np.uint8))) == []


def test_a_count_too_high_to_be_people_is_read_again_stricter(monkeypatch):
    calls = []

    def fake(img, score, min_side, tiles):
        calls.append((score, min_side, tiles))
        n = faces.MAX_FACES + 1 if len(calls) == 1 else 2
        return [[i, 0, i + 5, 5] for i in range(n)]

    monkeypatch.setattr(faces, "_detect", fake)
    out = faces.detect(Image.new("RGB", (100, 100)))
    assert len(out) == 2  # the stricter answer is kept
    assert calls == [(faces.SCORE, faces.MIN_SIDE, True), (faces.STRICT_SCORE, faces.STRICT_MIN_SIDE, False)]


def test_a_normal_count_is_kept_as_it_is(monkeypatch):
    calls = []
    monkeypatch.setattr(faces, "_detect", lambda *a, **k: calls.append(1) or [[0, 0, 9, 9]])
    assert faces.detect(Image.new("RGB", (100, 100))) == [[0, 0, 9, 9]] and len(calls) == 1


def test_too_many():
    assert not faces.too_many(faces.MAX_FACES) and faces.too_many(faces.MAX_FACES + 1)


def test_blur_changes_only_the_boxed_area():
    rng = np.random.default_rng(1)
    img = Image.fromarray(rng.integers(0, 255, (200, 200, 3), dtype=np.uint8))
    out = np.asarray(faces.blur(img, [[80, 80, 120, 120]]))
    src = np.asarray(img)
    assert (out[:40, :40] == src[:40, :40]).all() and (out[90:110, 90:110] != src[90:110, 90:110]).any()
