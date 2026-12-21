import io
import math
import random

from PIL import Image

from geosint.geo import haversine
from geosint.models import Evidence
from geosint.verify import camera as K
from geosint.verify import overpass


def _scene(seed, head, fov=65.0, n=4, noise=0.004):
    rnd = random.Random(seed)
    cam = (46.0507 + rnd.uniform(-0.004, 0.004), 14.5013 + rnd.uniform(-0.004, 0.004))
    sights = []
    for b in sorted(rnd.uniform(-fov / 2.5, fov / 2.5) for _ in range(n)):
        d = rnd.uniform(80, 400)
        lat, lon = K._back(cam[0], cam[1], d * math.sin(math.radians(head + b)), d * math.cos(math.radians(head + b)))
        x = 0.5 + math.tan(math.radians(b)) / (2 * math.tan(math.radians(fov / 2)))
        sights.append(K.Sight(lat, lon, x + rnd.gauss(0, noise), 0.02, f"p{len(sights)}"))
    return cam, sights


def test_resection_with_focal_length():
    for seed in range(5):
        head = seed * 70.0
        cam, sights = _scene(seed, head)
        f = K.solve(sights, 46.05, 14.50, 1500, focal_fov=65.0)
        assert f is not None
        assert haversine(f.lat, f.lon, *cam) <= max(40, f.radius_m)
        assert abs((f.heading - head + 180) % 360 - 180) < 4


def test_resection_without_focal_length_widens_radius():
    cam, sights = _scene(2, 100.0)
    known = K.solve(sights, 46.05, 14.50, 1500, focal_fov=65.0)
    unknown = K.solve(sights, 46.05, 14.50, 1500)
    assert known and unknown and unknown.radius_m >= known.radius_m
    assert haversine(unknown.lat, unknown.lon, *cam) <= unknown.radius_m


def test_two_lines_need_a_heading():
    cam, sights = _scene(7, 250.0, n=2)
    assert K.solve(sights, 46.05, 14.50, 1500, focal_fov=65.0) is None
    f = K.solve(sights, 46.05, 14.50, 1500, focal_fov=65.0, heading=250.0)
    assert f is not None and f.with_heading


def test_inconsistent_lines_give_no_fix():
    cam, sights = _scene(3, 10.0)
    sights[0].x, sights[-1].x = sights[-1].x, sights[0].x  # left and right swapped: no position explains it
    assert K.solve(sights, 46.05, 14.50, 1500, focal_fov=65.0) is None


def test_wedge_points_along_heading():
    w = K.wedge(46.0, 14.0, 90.0, 60.0, 1000)
    mid = w[len(w) // 2]
    assert mid[1] > 14.0 and abs(mid[0] - 46.0) < 1e-6


def test_sparse_map():
    assert overpass.sparse(50, 500)
    assert not overpass.sparse(5000, 500)


def test_evidence_image(monkeypatch):
    from test_new_engines import _result

    from geosint.report import evidence, maps

    r = _result()
    r.evidence.append(Evidence("sight lines to 3 named features", "geometry", "camera", "MATCH", [1], "camera",
                               detail={"lat": 1.0, "lon": 2.0, "radius_m": 20, "heading": 45.0, "fov": 60.0, "lines": 3,
                                       "points": ["a", "b", "c"], "rms_deg": 0.5}))
    r.evidence.append(Evidence("ridge line on the horizon", "AWS Terrain Tiles", "scan fit 1", "INFO", [], "skyline scan",
                               detail={"r": 0.9, "heading": 10.0, "overlay": [[0.0, 0.4], [1.0, 0.45]], "rank_in_scan": 1, "lat": 1.0, "lon": 2.0}))
    monkeypatch.setattr(maps, "render", lambda *a, **k: None)
    monkeypatch.setattr("geosint.report.annotate.annotated", lambda r, **k: Image.new("RGB", (400, 300)))
    im = Image.open(io.BytesIO(evidence.render(r)))
    assert im.height == evidence.HEIGHT + evidence.PAD * 2 + evidence.CAPTION and im.width > 400


def test_camera_fix_in_every_output(tmp_path):
    from test_new_engines import _result

    from geosint import answer, signals, views
    from geosint.report import explain, exports, html

    r = _result()
    Image.new("RGB", (64, 48)).save(tmp_path / "p.jpg")
    r.input.path = str(tmp_path / "p.jpg")
    r.verdict, r.level = "NARROWED", "street"
    r.evidence.append(Evidence("sight lines to 3 named features", "geometry", "camera at 1.00000, 2.00000 ±20 m, facing 205°",
                               "MATCH", [1], "camera",
                               detail={"lat": 1.0, "lon": 2.0, "radius_m": 20, "heading": 205.0, "fov": 60.0, "lines": 3,
                                       "points": ["a", "b", "c"], "rms_deg": 0.5}))
    assert views.camera(r)["heading"] == 205.0
    assert "facing 205° SW" in answer.of(r).chips
    signals.rows(r)
    assert "facing 205°" in html.render(r, offline=True)
    exports.to_json(r), exports.to_geojson(r), exports.to_kml(r), explain.summary(r)


def _lamps(seed, n_lines, n_other, spread):
    rnd = random.Random(seed)
    cam, head, fov = (46.0507, 14.5013), 75.0, 65.0
    sights = []
    for b in [-26.0 + 52.0 * k / (n_lines - 1) for k in range(n_lines)]:
        d = rnd.uniform(60, 250)
        lat, lon = K._back(cam[0], cam[1], d * math.sin(math.radians(head + b)), d * math.cos(math.radians(head + b)))
        alts = [(lat, lon)] + [K._back(cam[0], cam[1], rnd.uniform(-spread, spread), rnd.uniform(-spread, spread)) for _ in range(n_other)]
        rnd.shuffle(alts)
        x = 0.5 + math.tan(math.radians(b)) / (2 * math.tan(math.radians(fov / 2)))
        sights.append(K.Sight(alts[0][0], alts[0][1], x, 0.01, "lamp", alts=alts))
    return cam, head, fov, sights


def test_generic_features_choose_their_instance():
    """Lines to lamps: the map holds other lamps too; the camera stands where each line meets one of them."""
    cam, head, fov, sights = _lamps(11, 5, 2, 900)
    f = K.solve(sights, 46.0507, 14.5013, 800, focal_fov=fov)
    assert f is not None and haversine(f.lat, f.lon, *cam) <= max(60, f.radius_m)
    assert abs((f.heading - head + 180) % 360 - 180) < 4


def test_dense_generic_features_give_no_fix_rather_than_a_wrong_one():
    cam, head, fov, sights = _lamps(11, 4, 12, 900)  # so many lamps that other points fit as well
    f = K.solve(sights, 46.0507, 14.5013, 800, focal_fov=fov)
    assert f is None or haversine(f.lat, f.lon, *cam) <= f.radius_m


def test_generic_lines_alone_need_more():
    s = [K.Sight(0, 0, 0.3, 0.01, alts=[(0, 0), (0.001, 0)]) for _ in range(3)]
    assert not K.enough(s, None) and K.enough(s + [K.Sight(0, 0, 0.6, 0.01, alts=[(0, 0), (0, 0.001)])], None)


def test_ruler_distance_from_a_door():
    from geosint.models import Clue
    from geosint.verify import geometry

    # a door 2.03 m tall filling 10 % of a 1000 px tall frame at 60° horizontal field of view
    ms = geometry.measures([Clue("building", "front door", bbox=[0.48, 0.45, 0.52, 0.55])], 1500, 1000, 60.0)
    v = geometry.vfov(60.0, 1500, 1000)
    want = 2.03 / math.tan(math.radians(geometry._angle(0.45, 0.55, v)))
    assert abs(ms[0].dist_m - want) < 0.01 and "assumed" in ms[0].assumed and "Door" in ms[0].assumed


def test_spacing_ruler_needs_two_of_a_kind():
    from geosint.models import Clue
    from geosint.verify import geometry

    one = geometry.measures([Clue("infrastructure", "street lamp", bbox=[0.2, 0.2, 0.25, 0.6])], 1000, 750, 60.0)
    assert one[0].dist_m is None
    two = geometry.measures([Clue("infrastructure", "street lamp", bbox=[0.2, 0.2, 0.25, 0.6]),
                             Clue("infrastructure", "street lamp", bbox=[0.6, 0.2, 0.65, 0.6])], 1000, 750, 60.0)
    assert two[0].dist_m and two[0].dist_m == two[1].dist_m


def test_horizon_roll_and_pitch():
    import numpy as np

    from geosint.verify import geometry

    rows = 100 + np.arange(480) * math.tan(math.radians(2.0))  # skyline tilted 2° and above the centre
    hz = geometry.horizon(rows, 360, 60.0, 480)
    assert abs(hz["roll"] - 2.0) < 0.05 and hz["pitch"] < 0 and "eye level" in hz["assumed"]
