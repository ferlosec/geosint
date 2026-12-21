"""Skyline match on synthetic data: a horizon profile, and a photo skyline cut from it."""

import math

import numpy as np
from PIL import Image

from geosint.verify import skyline


def _profile(seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)  # a ridge line: a random walk, closed around the circle
    steps = rng.normal(0, 0.4, int(360 / skyline.STEP_DEG))
    walk = np.cumsum(steps - steps.mean())
    return 2 + np.convolve(np.pad(walk, 2, mode="wrap"), np.ones(5) / 5, mode="valid")


def _cut(prof: np.ndarray, heading: float, fov: float, n: int = 480, height: int = 360, tilt: float = 3.0) -> np.ndarray:
    f = (n / 2) / math.tan(math.radians(fov / 2))
    cols = np.arange(n) - (n - 1) / 2
    az = (heading + np.degrees(np.arctan(cols / f))) % 360
    elev = np.interp(az, np.arange(0, 360, skyline.STEP_DEG), prof, period=360) - tilt
    return height / 2 - f * np.tan(np.radians(elev))


def test_the_right_heading_is_found():
    prof = _profile(3)
    rows = _cut(prof, heading=123.0, fov=55.0)
    fit = skyline.match(rows, 360, prof, (55.0,))
    assert fit.strong and abs((fit.heading - 123.0 + 180) % 360 - 180) <= 1.0


def test_another_place_is_not_a_match():
    rows = _cut(_profile(3), heading=123.0, fov=55.0)
    assert not skyline.match(rows, 360, _profile(11), skyline.FOVS).strong


def test_flat_photo_has_no_skyline():
    img = Image.new("RGB", (640, 480), (200, 200, 230))
    img.paste((60, 70, 60), (0, 240, 640, 480))  # a straight horizon
    assert skyline.photo_skyline(img) is None


def test_focal_length_gives_one_field_of_view():
    (fov,) = skyline.fovs_from(36 / 2)  # 18 mm on 35 mm film: 90 degrees across
    assert abs(fov - 90) < 0.01
    assert skyline.fovs_from(None) == skyline.FOVS


def test_rolled_camera_is_fitted():
    prof = _profile(7)
    rows = _cut(prof, heading=200.0, fov=55.0)
    cols = np.arange(rows.size) - (rows.size - 1) / 2
    rolled = rows + cols * math.tan(math.radians(1.0))  # the camera turned 1 degree
    assert not skyline.match(rolled, 360, prof, (55.0,), (0.0,)).strong
    fit = skyline.match(rolled, 360, prof, (55.0,))
    assert fit.strong and fit.roll == 1.0 and abs((fit.heading - 200.0 + 180) % 360 - 180) <= 1.0


def test_position_search_finds_the_shifted_camera():
    rng = np.random.default_rng(5)
    grid = np.zeros((400, 400))
    for _ in range(40):  # hills
        x, y, h, w = rng.uniform(0, 400), rng.uniform(0, 400), rng.uniform(300, 1500), rng.uniform(5, 25)
        yy, xx = np.mgrid[0:400, 0:400]
        grid += h * np.exp(-((xx - x) ** 2 + (yy - y) ** 2) / (2 * w**2))
    m = 76.0
    true_x, true_y = 200 + 1000 / m, 200 - 500 / m  # 1000 m east, 500 m north of the place
    rows = _cut(skyline.horizon(grid, m, true_x, true_y), heading=40.0, fov=60.0)
    fit = skyline.match(rows, 360, skyline.horizon(grid, m, 200, 200), (60.0,))
    best = skyline.locate(rows, 360, grid, m, 200, 200, fit, 2000.0)
    assert best is not None
    de, dn, r, spread = best
    assert math.hypot(de - 1000, dn - 500) <= max(spread, 600)


def test_overlay_lies_on_the_photo_skyline_at_the_true_fit():
    prof = _profile(3)
    rows = _cut(prof, heading=123.0, fov=55.0)
    ov = skyline.overlay(rows, 360, prof, 123.0, 55.0, 0.0, n=48)
    cols = np.linspace(0, rows.size - 1, 48)
    want = np.interp(cols, np.arange(rows.size), rows) / 360
    assert max(abs(y - w) for (_, y), w in zip(ov, want, strict=True)) < 0.01


def test_fits_are_listed_strongest_first():
    from geosint import views
    from geosint.models import Evidence, InputInfo, Result

    r = Result(input=InputInfo(path="x.jpg", sha256="0" * 64, size=1, media_type="image"))
    line = [[0.0, 0.5], [1.0, 0.4]]
    r.evidence = [Evidence("ridge", "t", "c", "INFO", [], "skyline scan", detail={"r": 0.8, "heading": 10, "overlay": line, "rank_in_scan": 2}),
                  Evidence("ridge", "t", "c", "MATCH", [1], "skyline", detail={"r": 0.95, "heading": 20, "overlay": line})]
    fits = views.skyline_fits(r)
    assert [f["label"] for f in fits] == ["place 1", "scan 2"] and "compare" in views.available(r)
