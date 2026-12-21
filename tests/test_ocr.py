"""The local text reader: joining, removing double reads, and how its phrases enter the clue list.

The reader itself is optional and not run here; its output is given as boxes.
"""

from PIL import Image

from geosint import config
from geosint.clues import fuse, ocr
from geosint.engine import Engine, Options
from geosint.models import Clue, Result
from geosint.net import Net


def F(text, x0, y0, x1, y1, score=0.9):
    return ocr.Found(text, [x0, y0, x1, y1], score)


def test_normalise():
    assert ocr.normalise("  <Ab>   cd . ") == "<Ab> cd"
    assert ocr.normalise("ＡＢ１") == "AB1"  # full-width forms become plain ones


def test_words_on_one_line_join_in_reading_order():
    out = ocr.join([F("<two>", 0.30, 0.50, 0.40, 0.55), F("<one>", 0.18, 0.50, 0.28, 0.55), F("<far>", 0.80, 0.50, 0.90, 0.55)])
    assert sorted(f.text for f in out) == ["<far>", "<one> <two>"]
    joined = next(f for f in out if " " in f.text)
    assert joined.box == [0.18, 0.50, 0.40, 0.55]


def test_lines_below_each_other_stay_apart():
    out = ocr.join([F("<one>", 0.1, 0.10, 0.2, 0.15), F("<two>", 0.1, 0.17, 0.2, 0.22)])
    assert len(out) == 2


def test_the_same_text_read_twice_is_kept_once():
    out = ocr.dedupe([F("<name>", 0.10, 0.10, 0.30, 0.15, 0.8), F("<name>", 0.11, 0.10, 0.30, 0.15, 0.95)])
    assert len(out) == 1 and out[0].score == 0.95


def test_a_phrase_replaces_its_own_words():
    out = ocr.dedupe([F("<one>", 0.10, 0.10, 0.20, 0.15, 0.97), F("<two>", 0.22, 0.10, 0.30, 0.15, 0.96),
                      F("<one> <two>", 0.10, 0.10, 0.30, 0.15, 0.9)])
    assert [f.text for f in out] == ["<one> <two>"]


def test_a_longer_read_that_disagrees_is_dropped():
    out = ocr.dedupe([F("<one>", 0.10, 0.10, 0.20, 0.15, 0.97), F("<other> <words>", 0.10, 0.10, 0.30, 0.15, 0.7)])
    assert [f.text for f in out] == ["<one>"]


def test_read_filters_weak_and_empty_reads(monkeypatch):
    monkeypatch.setattr(ocr, "_read", lambda img: [F("<Name>", 0.1, 0.1, 0.3, 0.2, 0.9), F("<weak>", 0.5, 0.5, 0.6, 0.6, ocr.MIN_SCORE - 0.1),
                                                   F("-", 0.7, 0.7, 0.8, 0.8, 0.9)])
    out = ocr.read(Image.new("RGB", (200, 100)), [])
    assert [f.text for f in out] == ["<Name>"]


def test_a_read_cut_at_the_inner_edge_of_a_quarter_is_dropped(monkeypatch):
    calls = []

    def fake(img):
        calls.append(img.size)
        return [] if len(calls) == 1 else [F("<cut>", 0.90, 0.1, 1.0, 0.2), F("<whole>", 0.1, 0.1, 0.3, 0.2)]

    monkeypatch.setattr(ocr, "_read", fake)
    out = ocr.read(Image.new("RGB", (200, 100)), [(0.0, 0.0, 0.6, 0.6)])
    assert [f.text for f in out] == ["<whole>"] and out[0].box == [0.06, 0.06, 0.18, 0.12]


def engine(monkeypatch, found, on=True):
    monkeypatch.setattr(ocr, "available", lambda: on)
    monkeypatch.setattr(ocr, "read", lambda img, tiles: found)
    seen = []
    eng = Engine(config.Config(), Net(offline=True), lambda *a: seen.append(a))
    return eng, seen


def test_reader_text_becomes_a_clue_with_its_box(monkeypatch):
    eng, seen = engine(monkeypatch, [F("<Abc Def>", 0.1, 0.1, 0.3, 0.2)])
    f = fuse.Fused()
    eng._text(Image.new("RGB", (100, 100)), f, Result(input=None), Options())
    assert [(c.kind, c.value, c.bbox, c.providers) for c in f.clues] == [("text", "<Abc Def>", [0.1, 0.1, 0.3, 0.2], ["ocr"])]
    assert seen[-1][:2] == ("ocr", "done")


def test_text_the_model_also_read_is_not_listed_twice(monkeypatch):
    eng, _ = engine(monkeypatch, [F("<Abc Def>", 0.1, 0.1, 0.3, 0.2)])
    f = fuse.Fused()
    f.clues = [Clue(kind="text", label="sign", value="<abc def>", providers=["<model>"])]
    eng._text(Image.new("RGB", (100, 100)), f, Result(input=None), Options())
    assert len(f.clues) == 1 and f.clues[0].bbox == [0.1, 0.1, 0.3, 0.2]  # the model gave no box: the reader's is used
    assert f.clues[0].providers == ["<model>", "ocr"]


def test_without_the_reader_the_step_is_skipped(monkeypatch):
    eng, seen = engine(monkeypatch, [], on=False)
    f = fuse.Fused()
    eng._text(Image.new("RGB", (100, 100)), f, Result(input=None), Options())
    assert f.clues == [] and seen[-1][:2] == ("ocr", "skip")


def test_a_replay_of_recorded_answers_does_not_run_the_reader(monkeypatch, tmp_path):
    eng, seen = engine(monkeypatch, [F("<Abc Def>", 0.1, 0.1, 0.3, 0.2)])
    f = fuse.Fused()
    eng._text(Image.new("RGB", (100, 100)), f, Result(input=None), Options(fixtures=[tmp_path]))
    assert f.clues == [] and seen == []
