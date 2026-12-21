"""--update: refresh reference data into the user data directory. Bundled files stay untouched."""

from __future__ import annotations

import sys
from collections.abc import Callable

import httpx

from geosint import config, refdata
from geosint.kb import build

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

GENERATORS_URL = "https://raw.githubusercontent.com/ferlosec/geosint/main/src/geosint/data/generators.toml"


def run(log: Callable[[str], None] = print) -> list[str]:
    dest = refdata.user_dir()
    dest.mkdir(parents=True, exist_ok=True)
    done: list[str] = []
    log(f"  generators.toml      {GENERATORS_URL}")
    try:
        r = httpx.get(GENERATORS_URL, headers={"User-Agent": config.USER_AGENT}, timeout=30, follow_redirects=True)
        r.raise_for_status()
        data = tomllib.loads(r.text)
        if not data.get("pattern"):
            raise ValueError("no patterns in downloaded file")
        (dest / "generators.toml").write_text(r.text, "utf-8")
        done.append("generators.toml")
    except (httpx.HTTPError, ValueError) as exc:
        log(f"  generators.toml      kept bundled copy: {exc}")
    try:
        import babel  # noqa: F401

        cldr = True
    except ImportError:
        cldr = False
        log("  languages.json       kept bundled copy (babel not installed)")
    done += build.write_all(dest, include_cldr=cldr, log=log)
    refdata.clear()
    return done
