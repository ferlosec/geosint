"""Cases: every analysis saved with an ID, the time, the file hash, notes and a log of what the analyst changed.

Stored under the data folder, one directory per case: case.json (the analyst's work), result.json (the
analysis, face boxes included so that every image shown later is still blurred) and thumb.jpg (faces blurred).
Nothing here leaves the machine.
"""

from __future__ import annotations

import contextlib
import json
import secrets
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from geosint import answer, config
from geosint.models import Result

THUMB_SIDE = 240


def root() -> Path:
    return config.data_home() / "cases" / "saved"


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


@dataclass
class Case:
    id: str
    created: str
    sha256: str
    name: str
    title: str = ""  # the answer, as the answer card says it
    level: str = ""
    notes: str = ""
    clue_notes: dict[str, str] = field(default_factory=dict)  # clue ID -> note
    pinned: list[int] = field(default_factory=list)  # possible places the analyst pinned (rank)
    rejected: list[int] = field(default_factory=list)  # possible places the analyst rejected (rank)
    removed_clues: list[str] = field(default_factory=list)
    added_clues: list[dict] = field(default_factory=list)  # {"id", "what", "note"}
    log: list[dict] = field(default_factory=list)  # {"time", "what"}

    @property
    def dir(self) -> Path:
        return root() / self.id

    def record(self, what: str) -> None:
        """Every change the analyst makes, with the time, kept in the case."""
        self.log.append({"time": _now(), "what": what})
        self.save()

    def save(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.dir / "case.json.tmp"
        tmp.write_text(json.dumps(asdict(self), indent=1, ensure_ascii=False), "utf-8")
        tmp.replace(self.dir / "case.json")

    def result(self) -> Result | None:
        try:
            return Result.from_dict(json.loads((self.dir / "result.json").read_text("utf-8")))
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def thumb(self) -> Path | None:
        p = self.dir / "thumb.jpg"
        return p if p.exists() else None


def find(sha256: str) -> Case | None:
    """The newest case of this photo, if it was analysed before."""
    return next((c for c in all_cases() if c.sha256 == sha256), None) if sha256 else None


def new(r: Result) -> Case:
    """Save a finished analysis as a case. The same photo again updates its case: one case per photo."""
    from geosint.report import annotate

    old = find(r.input.sha256)
    if old is not None:
        update_result(old, r)
        return old
    a = answer.of(r)
    c = Case(id=datetime.now().strftime("%Y%m%d-") + secrets.token_hex(3), created=_now(), sha256=r.input.sha256,
             name=r.input.name or Path(r.input.path).name, title=a.title, level=a.level_label)
    c.dir.mkdir(parents=True, exist_ok=True)
    (c.dir / "result.json").write_text(json.dumps(r.to_dict(), ensure_ascii=False, default=str), "utf-8")
    with contextlib.suppress(OSError):
        annotate.safe_image(r, THUMB_SIDE).save(c.dir / "thumb.jpg", quality=80)  # faces blurred
    c.log.append({"time": c.created, "what": f"analysed {c.name}: {a.title}" + (f" ({a.level_label})" if a.level_label else "")})
    c.save()
    return c


def update_result(c: Case, r: Result) -> None:
    """A rerun replaces the analysis in the case; the analyst's notes and log stay."""
    a = answer.of(r)
    (c.dir / "result.json").write_text(json.dumps(r.to_dict(), ensure_ascii=False, default=str), "utf-8")
    c.title, c.level = a.title, a.level_label
    c.record(f"analysed again: {a.title}" + (f" ({a.level_label})" if a.level_label else ""))


def load(case_id: str) -> Case | None:
    try:
        d = json.loads((root() / case_id / "case.json").read_text("utf-8"))
    except (OSError, ValueError):
        return None
    names = set(Case.__dataclass_fields__)
    return Case(**{k: v for k, v in d.items() if k in names})


def all_cases(limit: int = 200) -> list[Case]:
    """Saved cases, newest first."""
    if not root().exists():
        return []
    out = [c for c in (load(p.name) for p in root().iterdir() if p.is_dir()) if c is not None]
    seen: set[str] = set()
    kept = []
    for c in sorted(out, key=lambda c: c.log[-1]["time"] if c.log else c.created, reverse=True):
        if c.sha256 and c.sha256 in seen:
            continue  # cases saved twice for one photo before one case per photo: the newest stands
        seen.add(c.sha256)
        kept.append(c)
    return kept[:limit]
