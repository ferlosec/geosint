"""The step list of the analysing screen."""

from geosint import steps
from geosint import strings as S


def test_every_row_has_a_label_and_starts_waiting():
    b = steps.Board()
    assert [r.label for r in b] == [S.STEP[k] for k, _ in steps.ROWS]
    assert all(r.state == steps.WAITING for r in b)


def test_run_then_done_times_the_row():
    b = steps.Board()
    b.update("provenance", "run", "<detail>")
    row = b.update("provenance", "done", "<answer>")
    assert row.state == steps.DONE and row.detail == "<answer>" and row.seconds is not None


def test_rows_for_ai_models_show_one_answer_per_provider():
    b = steps.Board()
    b.update("first:<a>", "run", "<model>")
    b.update("first:<b>", "run", "<model>")
    row = b.update("first:<a>", "done", "<place> 60%")
    assert row.state == steps.RUNNING  # the other provider is still at work
    row = b.update("first:<b>", "error", "<error>")
    assert row.state == steps.DONE  # one provider failing does not fail the row
    assert row.detail == "<a>: <place> 60% · <b>: <error>"


def test_a_row_fails_when_every_provider_failed():
    b = steps.Board()
    b.update("first:<a>", "run")
    assert b.update("first:<a>", "error", "<error>").state == steps.FAILED


def test_places_checked_at_the_same_time_share_one_row():
    b = steps.Board()
    b.update("overpass:1", "run")
    b.update("overpass:2", "run")
    assert b.update("overpass:1", "done", "1 matched").state == steps.RUNNING
    row = b.update("overpass:2", "timeout", "<service> did not answer")
    assert row.state == steps.DONE and not row.active  # one place answered


def test_a_timeout_alone_marks_the_row():
    b = steps.Board()
    b.update("summary", "run")
    row = b.update("summary", "timeout", "<why>")
    assert row.state == steps.TIMED_OUT and steps.MARK[row.state] == "–"


def test_finish_leaves_nothing_waiting_or_running():
    b = steps.Board()
    b.update("faces", "run")
    b.finish()
    assert {r.state for r in b} == {steps.DONE, steps.SKIPPED}
    assert b.rows["faces"].state == steps.DONE and b.rows["summary"].detail == S.STEP_NOT_RUN


def test_a_long_run_says_what_it_waits_on():
    b = steps.Board()
    row = b.update("overpass:1", "run", "<detail>")
    assert row.line(now=row.started + 1) == "<detail>"
    assert row.line(now=row.started + steps.WATCHDOG_S + 1) == S.WAITING_ON.format(service=S.STEP_SERVICE["map"])


def test_steps_with_no_row_are_ignored():
    assert steps.Board().update("<unknown>", "run") is None


def test_clock():
    assert steps.clock(None) == "" and steps.clock(2.04) == "2.0 s" and steps.clock(125) == "2 min 5 s"


def test_percent_fills_as_steps_end():
    b = steps.Board()
    assert b.percent() == 0
    b.update("provenance", "run")
    half = b.percent()
    b.update("provenance", "done")
    assert 0 < half < b.percent() < 100
    b.finish()
    assert b.percent() == 100

