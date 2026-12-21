"""File dates and their cross-checks; JPEG block grid. Synthetic files only."""

import io
from datetime import timedelta

import numpy as np
from PIL import ExifTags, Image

from geosint.models import CONFLICT, MATCH
from geosint.provenance import jpeg, metadata, timeline


def _file(tmp_path, name="x.jpg", original=None, modified=None, offset=None, gps=None):
    exif = Image.Exif()
    if modified:
        exif[0x0132] = modified
    ifd = exif.get_ifd(ExifTags.IFD.Exif)
    if original:
        ifd[0x9003] = original
    if offset:
        ifd[0x9011] = offset
    if gps:
        g = exif.get_ifd(ExifTags.IFD.GPSInfo)
        g[29], g[7] = gps[0], gps[1]
    p = tmp_path / name
    Image.new("RGB", (64, 48)).save(p, "JPEG", exif=exif.tobytes())
    return metadata.read(p)


def test_every_date_is_read_and_the_best_is_the_capture_time(tmp_path):
    md = _file(tmp_path, original="2024:05:01 10:00:00", modified="2024:05:02 09:00:00", offset="+03:00")
    tl = timeline.collect(md, "x.jpg")
    assert [s.kind for s in tl.stamps] == [timeline.TAKEN, timeline.MODIFIED]
    assert tl.best.kind == timeline.TAKEN and tl.offset == timedelta(hours=3)
    assert not tl.disagree


def test_saved_before_taken_and_future_dates_fail(tmp_path):
    md = _file(tmp_path, original="2024:05:02 10:00:00", modified="2024:05:01 10:00:00")
    assert any(c.result == CONFLICT and "before it was taken" in c.check for c in timeline.collect(md).checks)
    md = _file(tmp_path, original="2999:01:01 10:00:00")
    assert any(c.result == CONFLICT and "future" in c.check for c in timeline.collect(md).checks)


def test_gps_clock_gives_the_time_zone_and_checks_the_stated_one(tmp_path):
    gps = ("2024:05:01", (7.0, 30.0, 0.0))
    tl = timeline.collect(_file(tmp_path, original="2024:05:01 09:30:00", gps=gps))
    assert tl.gps_offset == timedelta(hours=2)
    good = timeline.collect(_file(tmp_path, original="2024:05:01 09:30:00", offset="+02:00", gps=gps))
    assert [c.result for c in good.checks] == [MATCH]
    bad = timeline.collect(_file(tmp_path, original="2024:05:01 09:30:00", offset="-05:00", gps=gps))
    assert [c.result for c in bad.checks] == [CONFLICT]


def test_capture_time_from_file_name_when_metadata_is_gone(tmp_path):
    md = _file(tmp_path)
    tl = timeline.collect(md, "IMG_20230102_030405.jpg")
    assert tl.best.kind == timeline.NAMED and tl.best.text() == "2023-01-02 03:04"
    assert timeline.collect(md, "photo.jpg").best is None


def _textured(seed=1):
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[0:480, 0:640]
    base = (128 + 60 * np.sin(x / 37.0) * np.cos(y / 53.0) + rng.normal(0, 8, (480, 640))).clip(0, 255).astype(np.uint8)
    return Image.fromarray(np.stack([base, np.roll(base, 5, 1), np.roll(base, 9, 0)], -1))


def _jpeg(im, q):
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=q)
    buf.seek(0)
    return Image.open(buf).convert("RGB")


def test_block_grid_finds_compression_and_crops():
    raw = _textured()
    assert jpeg.grid(raw) is None  # never compressed: no grid
    once = _jpeg(raw, 75)
    g = jpeg.grid(once)
    assert g is not None and (g.phase_x, g.phase_y) == (0, 0)
    cropped = jpeg.grid(once.crop((3, 5, once.width, once.height)))
    assert cropped is not None and cropped.shift == (3, 5)
