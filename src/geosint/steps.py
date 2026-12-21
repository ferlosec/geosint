"""The steps of one analysis, as the analysing screen shows them. One list for web console and terminal.

The engine reports (step, state, detail) as it works. Several engine steps share one row here.
A row is waiting, running, done, skipped, timed out or failed.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from geosint import strings as S

WAITING, RUNNING, DONE, SKIPPED, TIMED_OUT, FAILED = "waiting", "running", "done", "skipped", "timed out", "failed"
MARK = {WAITING: "·", RUNNING: "…", DONE: "✓", SKIPPED: "–", TIMED_OUT: "–", FAILED: "✗"}
# engine state -> row state
STATE = {"run": RUNNING, "done": DONE, "skip": SKIPPED, "timeout": TIMED_OUT, "error": FAILED}
# row -> the engine steps it stands for, in the order of the screen
ROWS = (
    ("read", ("read",)),
    ("file", ("provenance",)),
    ("faces", ("faces",)),
    ("models", ("models",)),
    ("first", ("first",)),
    ("clues", ("clues",)),
    ("text", ("ocr",)),
    ("known", ("landmark", "candidates", "geoclip", "knowledge base")),
    ("map", ("search", "overpass", "overture")),
    ("photo", ("visual", "references", "reverse")),
    ("weather", ("nature", "skyline", "skyline scan", "sun", "weather")),
    ("summary", ("summary",)),
)
OF = {e: key for key, engines in ROWS for e in engines}
PER_PROVIDER = {"models", "first", "clues"}  # rows that show one answer per AI model
WATCHDOG_S = 30.0  # a row running this long says which service it waits on


@dataclass
class Row:
    key: str
    label: str
    state: str = WAITING
    detail: str = ""
    seconds: float | None = None  # time spent running so far, over all its runs
    started: float | None = None  # start of the current run
    active: set[str] = field(default_factory=set)  # sub-steps running now
    ok: int = 0  # sub-steps that ended well
    parts: dict[str, str] = field(default_factory=dict)  # per provider, for rows that run one call each
    bad: dict[str, str] = field(default_factory=dict)  # sub-steps that failed or timed out

    def elapsed(self, now: float | None = None) -> float | None:
        if self.state == RUNNING and self.started is not None:
            return (self.seconds or 0.0) + (now or time.monotonic()) - self.started
        return self.seconds

    def line(self, now: float | None = None) -> str:
        """The detail as shown: after WATCHDOG_S of running it names what the row waits on."""
        t = self.elapsed(now)
        waited = (now or time.monotonic()) - self.started if self.started is not None else 0.0
        if self.state == RUNNING and t is not None and waited >= WATCHDOG_S:
            return S.WAITING_ON.format(service=S.STEP_SERVICE.get(self.key, self.label))
        return self.detail


class Board:
    def __init__(self) -> None:
        self.rows = {key: Row(key, S.STEP[key]) for key, _ in ROWS}

    def update(self, engine: str, state: str, detail: str = "") -> Row | None:
        """Take one engine report. Returns the row it changed, or None for a step that has no row.

        The engine names a sub-step as "<step>:<part>": the provider for model calls, the rank of
        the place for checks. Parts of one row may run at the same time.
        """
        name, _, part = engine.partition(":")
        row = self.rows.get(OF.get(name, ""))
        new = STATE.get(state)
        if row is None or new is None:
            return None
        now = time.monotonic()
        if new == RUNNING:
            if not row.active:
                row.started = now
            row.active.add(engine)
            row.state = RUNNING
            if not (part and row.key in PER_PROVIDER and row.detail):
                row.detail = detail
            return row
        row.active.discard(engine)
        row.ok += new == DONE
        if not row.active and row.started is not None:
            row.seconds = (row.seconds or 0.0) + now - row.started
            row.started = None
        if part and row.key in PER_PROVIDER:
            row.parts[part] = detail
            row.detail = " · ".join(f"{k}: {v}" for k, v in row.parts.items())
        elif detail and new in (DONE, SKIPPED) or not row.detail:
            row.detail = detail
        if new in (FAILED, TIMED_OUT):
            row.bad[part or name] = new
            if not part or row.key not in PER_PROVIDER:
                row.detail = detail or row.detail
        if row.active:  # another part of this row is still at work
            return row
        if new in (FAILED, TIMED_OUT):
            # one provider or one place failing does not fail the row while another answered
            row.state = DONE if self._answered(row) else new
        elif new == SKIPPED and row.state in (DONE, FAILED, TIMED_OUT):
            pass  # a later part that was not needed does not undo the row
        else:
            row.state = FAILED if row.bad and not self._answered(row) and row.key in PER_PROVIDER else new
        return row

    @staticmethod
    def _answered(row: Row) -> bool:
        """Did any part of the row end well? Provider rows know their parts; other rows count ends."""
        if row.key in PER_PROVIDER:
            return any(k not in row.bad for k in row.parts)
        return row.ok > 0

    def finish(self) -> None:
        """The analysis is over: nothing is left running or waiting."""
        now = time.monotonic()
        for row in self.rows.values():
            if row.state == RUNNING:
                if row.started is not None:
                    row.seconds = (row.seconds or 0.0) + now - row.started
                row.started, row.state = None, DONE
                row.active.clear()
            elif row.state == WAITING:
                row.state, row.detail = SKIPPED, row.detail or S.STEP_NOT_RUN

    def percent(self) -> int:
        """How far the analysis is, 0 to 100: a step that ended counts in full, a running one half."""
        rows = list(self.rows.values())
        done = sum(1.0 if r.state in (DONE, SKIPPED, TIMED_OUT, FAILED) else 0.5 if r.state == RUNNING else 0.0 for r in rows)
        return round(100 * done / len(rows))

    def __iter__(self):
        return iter(self.rows.values())


def clock(seconds: float | None) -> str:
    if seconds is None:
        return ""
    return f"{seconds:.1f} s" if seconds < 60 else f"{int(seconds // 60)} min {int(seconds % 60)} s"
