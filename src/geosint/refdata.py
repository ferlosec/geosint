"""Reference data loader. A copy refreshed by --update in the user data dir wins over the bundled one."""

from __future__ import annotations

import json
import sys
from functools import cache
from pathlib import Path
from typing import Any

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

from geosint import config

BUNDLED = Path(__file__).parent / "data"


def user_dir() -> Path:
    return config.data_home() / "data"


def path(name: str) -> Path:
    p = user_dir() / name
    return p if p.is_file() else BUNDLED / name


@cache
def load(name: str) -> Any:
    p = path(name)
    if p.suffix == ".toml":
        with p.open("rb") as fh:
            return tomllib.load(fh)
    return json.loads(p.read_text("utf-8"))


def data_date() -> str:
    """Oldest 'updated' date across reference files: what the banner shows."""
    dates = []
    for name in ("generators.toml", "kb_meta.json"):
        try:
            d = load(name)
            meta = d.get("meta", d)
            if meta.get("updated"):
                dates.append(str(meta["updated"]))
        except (OSError, ValueError):
            continue
    return min(dates) if dates else "unknown"


def clear() -> None:
    load.cache_clear()
