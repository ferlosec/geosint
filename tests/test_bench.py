"""Benchmark: metadata removal, quotas, scores, calibration table, smoke comparison. Synthetic data only."""

import io

import pytest
from PIL import Image

from geosint.bench import dataset, metrics, runner


def _jpeg(with_meta: bool = True) -> bytes:
    im = Image.new("RGB", (64, 48), (120, 130, 140))
    ex = Image.Exif()
    if with_meta:
        ex[0x0132] = "2000:01:02 03:04:05"
        ex[0x010E] = "a caption"
        ex[0x010F] = "maker"
        ex[dataset.GPS_IFD] = {1: "N", 2: (1.0, 2.0, 3.0), 3: "E", 4: (4.0, 5.0, 6.0)}
        sub = ex.get_ifd(dataset.EXIF_IFD)
        sub[0x9003] = "2000:01:02 03:04:05"
    buf = io.BytesIO()
    im.save(buf, "JPEG", exif=ex.tobytes(), comment=b"a comment")
    return buf.getvalue()


def test_strip_removes_position_time_and_captions_keeps_pixels():
    raw = _jpeg()
    before = Image.open(io.BytesIO(raw))
    assert dataset.GPS_IFD in before.getexif()
    out = dataset.strip(raw)
    left = dataset.check_strip(out)
    assert left == {"gps": False, "dates": False, "xmp": False}
    after = Image.open(io.BytesIO(out))
    ex = after.getexif()
    assert ex.get(0x010F) == "maker" and 0x010E not in ex and 0x0132 not in ex
    assert b"a comment" not in out
    assert before.tobytes() == after.tobytes()  # the scan data is copied, not re-encoded
    assert dataset.strip(out) == out


def test_strip_rejects_other_formats():
    with pytest.raises(ValueError):
        dataset.strip(b"\x89PNG\r\n\x1a\n")


def test_quotas_follow_the_configured_shares_and_sum_to_size():
    shares = dataset.settings()["sample"]["areas"]
    for size in (7, 20, 200):
        q = dataset.quotas(size)
        assert sum(q.values()) == size and set(q) == set(shares)
        assert all(abs(q[k] - size * shares[k]) < 1 for k in shares)


def test_manifest_round_trip(tmp_path):
    it = dataset.Item(id="b0001", file="File:<name>.jpg", page="https://<host>/page", thumb="https://<host>/t.jpg",
                      original="https://<host>/o.jpg", lat=1.5, lon=-2.5, country="XX", continent="<continent>", area="urban",
                      built_up=0.5, licence="<licence>", author="<author>", sha256="0" * 64)
    p = tmp_path / "m.csv"
    dataset.write([it], p, {"size": 1})
    assert dataset.read(p) == [it] and it.name == "b0001.jpg"
    assert p.with_suffix(".meta.json").is_file()


def _rows(errors):
    return [{"error_km": e, "runtime_s": 1.0, "tokens": {"p": [10, 5]}} for e in errors]


def test_scores_count_no_point_as_a_miss():
    m = metrics.summarize(_rows([0.5, 10, 100, None]), prices={"p": (1.0, 2.0)})
    assert m["images"] == 4 and m["answered"] == 3 and m["abstention"] == 0.25
    assert m["within"]["1"] == 0.25 and m["within"]["25"] == 0.5 and m["within"]["200"] == 0.75
    assert m["within_answered"]["25"] == pytest.approx(2 / 3)
    assert m["median_km"] == 10
    assert m["cost_usd"] == pytest.approx(10 / 1e6 * 1.0 + 5 / 1e6 * 2.0)
    assert metrics.summarize(_rows([1.0]), prices={})["cost_usd"] is None  # no price for the provider: no cost claimed


def test_ece_and_reliability_table():
    perfect = [(0.05, False)] * 19 + [(0.05, True)] + [(0.95, True)] * 19 + [(0.95, False)]
    e, table = metrics.ece(perfect, 10)
    assert e == pytest.approx(0.0, abs=1e-9)
    assert [b["n"] for b in table if b["n"]] == [20, 20]
    e, _ = metrics.ece([(0.9, False)] * 10, 10)
    assert e == pytest.approx(0.9)
    assert metrics.ece([], 10) == (None, [])
    assert metrics.ece([(1.0, True)], 10)[1][-1]["n"] == 1  # 100% lands in the last bin


def test_level_pairs_use_country_and_distance():
    km = dataset.settings()["metrics"]["level_km"]
    rows = [{"levels": {"country": 80, "city": 60, "street": 10}, "place_error_km": km["city"] - 1, "place_country": "XX", "truth_country": "XX"},
            {"levels": {"country": 40}, "place_error_km": 900.0, "place_country": "YY", "truth_country": "XX"},
            {"levels": {}, "place_error_km": None, "truth_country": "XX"}]
    assert metrics.level_pairs(rows, "country") == [(0.8, True), (0.4, False)]
    assert metrics.level_pairs(rows, "city") == [(0.6, True)]
    assert metrics.level_pairs(rows, "street") == [(0.1, km["city"] - 1 <= km["street"])]


def test_smoke_check_fails_only_on_a_drop_beyond_the_limit():
    limit = dataset.settings()["smoke"]["max_drop_points"]
    base = {"scores": {"geosint": {"within": {"25": 0.50, "1": None}}}}
    ok = {"geosint": {"within": {"25": 0.50 - limit / 100, "1": 0.0}}}
    worse = {"geosint": {"within": {"25": 0.50 - (limit + 1) / 100, "1": 0.0}}}
    assert runner.smoke_check(ok, base, limit) == []
    assert len(runner.smoke_check(worse, base, limit)) == 1
    assert runner.smoke_check({}, base, limit) == ["geosint: no result"]


def test_report_tables(tmp_path):
    import json

    rows = [{"id": "b0001", "system": "geosint", "error_km": 2.0, "place_error_km": 2.0, "place_country": "XX", "truth_country": "XX",
             "levels": {"country": 90, "city": 70, "street": 20}, "runtime_s": 3.0, "tokens": {}, "area": "urban", "continent": "<continent>",
             "text": True},
            {"id": "b0002", "system": "geosint", "error_km": None, "place_error_km": 400.0, "place_country": "YY", "truth_country": "XX",
             "levels": {"country": 30, "city": 10, "street": 0}, "runtime_s": 5.0, "tokens": {}, "area": "landscape", "continent": "<continent>",
             "text": False}]
    (tmp_path / "geosint.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", "utf-8")
    scores, text = runner.report(tmp_path)
    assert scores["geosint"]["abstention"] == 0.5 and scores["geosint"]["within"]["25"] == 0.5
    assert "| geosint | 2 |" in text and "## Calibration of the level percentages" in text
    assert "| urban | 1 | 100.0 | 0.0 |" in text and "| landscape | 1 | 0.0 | 100.0 |" in text
    assert (tmp_path / "metrics.json").is_file() and (tmp_path / "report.md").is_file()
