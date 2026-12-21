"""Configuration. Keys come from the environment or ~/.config/geosint/config.toml.

Key values are never printed, logged or written to a report.
"""

from __future__ import annotations

import contextlib
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

from platformdirs import user_cache_dir, user_config_dir, user_data_dir

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

from geosint import __version__

REPO_URL = "https://github.com/ferlosec/geosint"
USER_AGENT = f"geosint/{__version__} (+{REPO_URL})"

# env var names of the keys that are not model providers; model provider keys are in data/providers.toml
OTHER_KEY_ENV = {
    "mapillary": ("MAPILLARY_TOKEN",),
    "tineye": ("TINEYE_API_KEY",),
}


def _provider_file() -> list[dict]:
    from geosint import refdata

    return refdata.load("providers.toml")["provider"]


def key_env() -> dict[str, tuple[str, ...]]:
    """Provider or service -> env var names; the first one set wins."""
    out = {p["id"]: tuple(p.get("env") or ()) for p in _provider_file() if p.get("env")}
    out.update(OTHER_KEY_ENV)
    return out


def provider_ids() -> list[str]:
    return [p["id"] for p in _provider_file()]


def config_dir() -> Path:
    return Path(os.environ.get("GEOSINT_CONFIG_DIR") or user_config_dir("geosint", appauthor=False))


def cache_dir() -> Path:
    return Path(os.environ.get("GEOSINT_CACHE_DIR") or user_cache_dir("geosint", appauthor=False))


def data_home() -> Path:
    return Path(os.environ.get("GEOSINT_DATA_DIR") or user_data_dir("geosint", appauthor=False))


@dataclass
class Config:
    keys: dict[str, str] = field(default_factory=dict, repr=False)
    models: dict[str, str] = field(default_factory=dict)  # provider -> model set by the analyst; unset: chosen by test
    ollama_url: str = "http://localhost:11434"
    ollama_pinned: bool = False  # OLLAMA_HOST or ollama_url set: only that address is tried
    sensitive: bool = False  # only providers whose terms say inputs are not used for training, and local models
    cache_days: int = 30
    offline: bool = False
    providers: list[str] | None = None  # None: every configured provider
    tiles: bool = False  # investigate mode: also read the image as 2x2 crops so small details are not missed
    geoclip: bool = True  # GeoCLIP in the first read and as possible places; geoclip = false in the config turns it off
    ocr: bool = True  # read text with the local reader (RapidOCR)
    overpass: list[str] = field(default_factory=list)  # Overpass endpoints to try, in order; empty: the built-in list
    vision: bool = True  # optional image models (open_clip photo comparison, GeoCLIP) when installed
    exclude_files: frozenset[str] = frozenset()  # Commons file titles never used as reference photos (the benchmark image)

    def __repr__(self) -> str:  # never show key values
        return (
            f"Config(keys={sorted(self.keys)}, models={self.models}, offline={self.offline}, "
            f"providers={self.providers}, sensitive={self.sensitive})"
        )

    def key(self, provider: str) -> str | None:
        return self.keys.get(provider)

    def masked(self, provider: str) -> str:
        k = self.keys.get(provider)
        if not k:
            return "not set"
        return f"set ({len(k)} chars)"


def load(path: Path | None = None) -> Config:
    cfg = Config()
    path = path or config_dir() / "config.toml"
    data: dict = {}
    if path.is_file():
        with path.open("rb") as fh:
            data = tomllib.load(fh)
    for name, value in (data.get("keys") or {}).items():
        if isinstance(value, str) and value:
            cfg.keys[name.lower()] = value
    for name, envs in key_env().items():
        for env in envs:
            if os.environ.get(env):
                cfg.keys[name] = os.environ[env]
                break
    cfg.models.update({k: v for k, v in (data.get("models") or {}).items() if isinstance(v, str)})
    for prov in provider_ids():
        env = os.environ.get(f"GEOSINT_{prov.upper()}_MODEL")
        if env:
            cfg.models[prov] = env
    cfg.ollama_pinned = bool(os.environ.get("OLLAMA_HOST") or data.get("ollama_url"))
    cfg.ollama_url = os.environ.get("OLLAMA_HOST", data.get("ollama_url", cfg.ollama_url))
    if not cfg.ollama_url.startswith("http"):
        cfg.ollama_url = "http://" + cfg.ollama_url
    cfg.cache_days = int(data.get("cache_days", cfg.cache_days))
    cfg.tiles = bool(data.get("tiles", cfg.tiles))
    cfg.geoclip = bool(data.get("geoclip", cfg.geoclip))
    cfg.ocr = bool(data.get("ocr", cfg.ocr))
    cfg.sensitive = bool(data.get("sensitive", cfg.sensitive)) or os.environ.get("GEOSINT_SENSITIVE", "") not in ("", "0")
    urls = data.get("overpass") or []
    cfg.overpass = [u for u in urls if isinstance(u, str) and u.startswith(("https://", "http://"))] if isinstance(urls, list) else []
    return cfg


def _toml_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    return '"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"'


def save_key(provider: str, key: str, path: Path | None = None) -> Path:
    """Write one key into config.toml, keeping every other setting. File mode 0600 where supported."""
    path = path or config_dir() / "config.toml"
    data: dict = {}
    if path.is_file():
        with path.open("rb") as fh:
            data = tomllib.load(fh)
    data.setdefault("keys", {})[provider] = key
    lines: list[str] = []
    for k, v in data.items():
        if not isinstance(v, dict):
            lines.append(f"{k} = {_toml_value(v)}")
    for k, v in data.items():
        if isinstance(v, dict):
            lines.append(f"\n[{k}]")
            lines += [f"{kk} = {_toml_value(vv)}" for kk, vv in v.items()]
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text("\n".join(lines).lstrip() + "\n", "utf-8")
    with contextlib.suppress(OSError):
        os.chmod(tmp, 0o600)
    tmp.replace(path)
    return path
