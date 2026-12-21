import cases
import numpy as np
from PIL import Image

from geosint import faces
from geosint import strings as S
from geosint.report import forensics as F


def _street():
    return Image.open(cases.FILES / "street.jpg").convert("RGB")


def test_copy_move_finds_a_cloned_patch_and_not_a_plain_photo():
    img = _street()
    assert F.copy_move(img)[1]["groups"] == []
    a = np.asarray(img).copy()
    a[100:300, 900:1100] = a[500:700, 300:500]
    _, st = F.copy_move(Image.fromarray(a))
    top = st["groups"][0]
    assert top["pairs"] >= 50 and abs(top["shift_px"][0]) == 600 and abs(abs(top["shift_px"][1]) - 400) <= 6


def test_noise_marks_a_part_with_other_grain():
    img = _street()
    b = np.asarray(img).astype(float).copy()
    b[200:600, 200:800] += np.random.default_rng(0).normal(0, 6, (400, 600, 3))
    out, st = F.noise(Image.fromarray(np.clip(b, 0, 255).astype(np.uint8)))
    assert st["noisier"] > F.noise(img)[1]["noisier"]
    red = np.asarray(out).astype(int)
    inside = (red[220:580, 220:780, 0] - red[220:580, 220:780, 2]).mean()
    outside = (red[700:1100, 900:1500, 0] - red[700:1100, 900:1500, 2]).mean()
    assert inside > outside + 20


def test_every_check_blurs_faces_and_gives_no_verdict():
    img = _street()
    boxes = faces.detect(img)
    assert boxes
    raw = np.asarray(img.convert("L"), float)
    for view in (F.ela(img, boxes), F.noise(img, boxes)[0], F.copy_move(img, boxes)[0]):
        v = np.asarray(view.convert("L").resize(img.size), float)
        for x0, y0, x1, y1 in boxes:
            assert v[y0:y1, x0:x1].std() < raw[y0:y1, x0:x1].std() + 1
    for _, st in (F.noise(img, boxes), F.copy_move(img, boxes)):
        assert not {"verdict", "result", "edited", "manipulated"} & set(st)
    for _title, what in S.PIXEL_CHECKS.values():
        assert "What it shows" in what and "cannot show" in what
