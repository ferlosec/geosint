"""Web console on the recorded test cases, for scripts/screenshots.py. Not part of the tool.

    python scripts/recorded_web.py PORT

Map, geocoder, weather and Commons responses come from tests/cases/cache; clue sets from
tests/cases/fixtures, matched by file name. The provider chip reads "demo data".
"""

import os
import sys
import time
from functools import partial
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

import cases  # noqa: E402

from geosint import config, engine, web  # noqa: E402
from geosint.net import Net  # noqa: E402

web.Net = partial(Net, fixtures=cases.CACHE / "http")
_run = engine.Engine.run


def _recorded(self, path, info, opts):
    case = next((c for c in cases.CASES if c.file == (info.name or Path(path).name)), None)
    if case is not None and case.fixture:
        opts.fixtures = [case.fixture]
    pace = float(os.environ.get("GEOSINT_SHOT_PACE") or 0)
    if pace and self.progress:  # screenshots only: a recorded run is too quick to catch while it runs
        report = self.progress

        def slow(*a, **k):
            report(*a, **k)
            time.sleep(pace)

        self.progress = slow
    return _run(self, path, info, opts)


engine.Engine.run = _recorded

if __name__ in {"__main__", "__mp_main__"}:
    cfg = config.load()
    cfg.keys.clear()
    cfg.offline = True
    web.main(port=int(sys.argv[1]), cfg=cfg, provider_names=["demo data"])
