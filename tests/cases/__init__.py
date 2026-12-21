"""Recorded test cases: four public-domain / CC0 files, recorded service responses, hand-labelled clue sets.

Used by the test suite and scripts/screenshots.py; not shipped in the package. Sources and licences:
docs/test-cases.md. Every response comes from the recorded cache and is labelled cached.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).parent
FILES = HERE / "files"
FIXTURES = HERE / "fixtures"
CACHE = HERE / "cache"


@dataclass
class Case:
    name: str
    title: str
    file: str
    mode: str  # locate, claim, real
    claim_place: str = ""
    claim_date: str = ""

    @property
    def path(self) -> Path:
        return FILES / self.file

    @property
    def fixture(self) -> Path | None:
        p = FIXTURES / f"{self.name}.json"
        return p if p.is_file() else None


CASES = [
    Case("street", "Street scene", "street.jpg", "locate"),
    Case("skyline", "Rural skyline", "skyline.jpg", "locate"),
    Case("claim", "False claim", "claim.jpg", "claim", "Kyiv, UA", "2024-03-14T10:00"),
    Case("synthetic", "AI image with generator metadata", "synthetic.png", "locate"),
]


def run_case(case: Case, net, cfg, progress=None, on_clues=None):
    from geosint.engine import Engine, Options
    from geosint.inputs import describe

    opts = Options(
        mode=case.mode,
        claim_place=case.claim_place,
        claim_date=case.claim_date,
        fixtures=[case.fixture] if case.fixture else [],
    )
    net.log.clear()
    eng = Engine(cfg, net, progress)
    eng.on_clues = on_clues
    return eng.run(case.path, describe(case.path), opts)
