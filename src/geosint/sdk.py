"""Python SDK.

    from geosint import Geosint
    g = Geosint(providers=["gemini", "ollama"])
    r = g.locate("img.jpg", context="...", guess="...")
    r.verdict, r.radius_m, r.candidates, r.evidence, r.authenticity, r.time
"""

from __future__ import annotations

from pathlib import Path

from geosint import config
from geosint.engine import Engine, Options, Progress
from geosint.inputs import resolve
from geosint.models import Authenticity, ClaimResult, Result, TimeResult
from geosint.net import Net


class Geosint:
    def __init__(
        self,
        providers: list[str] | None = None,
        offline: bool = False,
        config_path: str | Path | None = None,
        progress: Progress | None = None,
        fixtures: str | Path | None = None,
        sensitive: bool = False,
    ):
        self.config = config.load(Path(config_path) if config_path else None)
        self.config.offline = offline
        self.config.sensitive = self.config.sensitive or sensitive
        if providers:
            unknown = set(providers) - set(config.provider_ids())
            if unknown:
                raise ValueError(f"unknown providers: {', '.join(sorted(unknown))}")
        self.providers = providers
        self.net = Net(offline=offline, cache_days=self.config.cache_days, fixtures=Path(fixtures) if fixtures else None)
        self.progress = progress

    def _run(self, image: str | Path, opts: Options) -> Result:
        res = resolve(str(image), self.net)
        self.net.log.clear()
        eng = Engine(self.config, self.net, self.progress, self.providers)
        return eng.run(res.path, res.info, opts)

    def locate(self, image: str | Path, context: str = "", guess: str = "", clue_fixtures: list[str | Path] | None = None) -> Result:
        """Where was it taken. Returns a Result with verdict FIXED, NARROWED, UNRESOLVED or PLACE NOT FOUND."""
        return self._run(image, Options(context=context, guess=guess, fixtures=[Path(p) for p in clue_fixtures or []]))

    def check_claim(self, image: str | Path, place: str, date: str = "", context: str = "", clue_fixtures: list[str | Path] | None = None) -> ClaimResult:
        """Is the claimed place and date consistent with the image. CONSISTENT, INCONSISTENT or UNVERIFIABLE."""
        r = self.check_claim_full(image, place, date, context, clue_fixtures)
        assert r.claim is not None
        return r.claim

    def check_claim_full(self, image, place: str, date: str = "", context: str = "", clue_fixtures=None) -> Result:
        opts = Options(context=context, claim_place=place, claim_date=date, mode="claim", fixtures=[Path(p) for p in clue_fixtures or []])
        return self._run(image, opts)

    def is_real(self, image: str | Path) -> Authenticity:
        """What the file declares about its origin, and edit traces. Never returns "authentic"."""
        return self._run(image, Options(mode="real")).authenticity

    def time_check(self, image: str | Path, context: str = "", clue_fixtures=None) -> TimeResult:
        """When: sun elevation from shadows solved against the capture date at the best location."""
        return self.locate(image, context=context, clue_fixtures=clue_fixtures).time

    def close(self) -> None:
        self.net.close()

    def __enter__(self) -> Geosint:
        return self

    def __exit__(self, *exc) -> None:
        self.close()
