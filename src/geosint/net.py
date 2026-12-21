"""HTTP with a disk cache, per-host rate limits and a request log.

Every response is cached under ~/.cache/geosint/http for 30 days and every request is
logged, so a run can be repeated from cache with --offline. Secrets in headers or
query strings are never written to the cache key, the log or the cache file.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx

from geosint import config

# minimum seconds between requests per host (public service usage policies)
RATE = {
    "nominatim.openstreetmap.org": 1.0,
    "photon.komoot.io": 1.0,
    "commons.wikimedia.org": 0.5,
    "overpass-api.de": 1.0,
    "overpass.openstreetmap.fr": 1.0,
    "archive-api.open-meteo.com": 0.2,
    "api.open-meteo.com": 0.2,
    "tile.openstreetmap.org": 0.1,
    "www.wikidata.org": 0.5,
    "query.wikidata.org": 1.0,
    "upload.wikimedia.org": 0.2,
    "api.panoramax.xyz": 0.2,
    "api.kartaview.org": 0.2,
}

CONNECT_S = 5.0  # seconds to open a connection
READ_S = 30.0  # seconds to wait for data; model providers and slow archives pass their own
RETRIES = 2  # after a timeout, 429 or 5xx only
RETRY_STATUS = {429, 500, 502, 503, 504}
BACKOFF_S = 1.0  # doubled per retry, plus jitter
MAX_WAIT_S = 20.0  # longest pause a Retry-After header can ask for
MAX_FILE_BYTES = 8 * 1024 * 1024  # reference photos are thumbnails; anything larger is not downloaded

# live requests to one host at the same time (public service usage policies); other hosts: no cap here
AT_ONCE = {
    "overpass-api.de": 2,
    "overpass.openstreetmap.fr": 2,
    "overpass.kumi.systems": 2,
    "nominatim.openstreetmap.org": 1,
    "photon.komoot.io": 1,
    "commons.wikimedia.org": 4,
    "upload.wikimedia.org": 4,
    "graph.mapillary.com": 4,
    "api.panoramax.xyz": 4,
    "api.kartaview.org": 4,
}

SECRET_PARAMS = {"key", "api_key", "apikey", "token", "access_token"}


def _backoff(attempt: int, retry_after: str | None) -> float:
    """Seconds before the next try: the server's Retry-After when it gives one, else doubling with jitter."""
    import random

    try:
        if retry_after is not None:
            return max(0.0, min(MAX_WAIT_S, float(retry_after)))
    except ValueError:
        pass
    return BACKOFF_S * (2 ** attempt) + random.uniform(0, 0.5)


class _Retry(Exception):
    """A status worth another try (429, 5xx), with the server's Retry-After."""

    def __init__(self, after):
        super().__init__(after)
        self.after = after


def _retrying(fn, retries: int = RETRIES):
    """fn() again after a timeout, a dropped connection, 429 or 5xx: at most `retries` more times, with backoff."""
    for attempt in range(retries + 1):
        try:
            return fn()
        except _Retry as exc:
            if attempt == retries:
                raise httpx.HTTPError(f"server busy after {retries + 1} tries") from exc
            time.sleep(_backoff(attempt, exc.after))
        except (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError):
            if attempt == retries:
                raise
            time.sleep(_backoff(attempt, None))
    raise AssertionError("unreachable")


class OfflineMiss(RuntimeError):
    """Raised when --offline is set and the response is not cached."""


@dataclass
class Net:
    cache_root: Path = field(default_factory=lambda: config.cache_dir() / "http")
    cache_days: int = 30
    offline: bool = False
    fixtures: Path | None = None  # read-only recorded responses (tests)
    log: list[dict[str, Any]] = field(default_factory=list)
    tokens: dict[str, list[int]] = field(default_factory=dict)  # provider -> [input, output] for live model calls
    limits: dict[str, dict[str, str]] = field(default_factory=dict)  # host -> its rate-limit headers from the last response
    timeout: float = READ_S
    overpass: list[str] = field(default_factory=list)  # Overpass endpoints from the config; empty: the built-in list

    def __post_init__(self) -> None:
        self._last: dict[str, float] = {}
        self._lock = threading.Lock()
        self._host_locks: dict[str, threading.Lock] = {}
        self._slots: dict[str, threading.BoundedSemaphore] = {}
        self._client: httpx.Client | None = None

    # -- cache -------------------------------------------------------------
    @staticmethod
    def cache_key(method: str, url: str, params: dict | None, body: Any) -> str:
        clean = {k: v for k, v in (params or {}).items() if k.lower() not in SECRET_PARAMS}
        raw = json.dumps([method.upper(), url, clean, body], sort_keys=True, default=str)
        return hashlib.sha256(raw.encode()).hexdigest()

    def _path(self, root: Path, key: str) -> Path:
        return root / key[:2] / f"{key}.json"

    def _read(self, key: str) -> tuple[dict | None, bool]:
        if self.fixtures:
            p = self._path(self.fixtures, key)
            if p.is_file():
                return json.loads(p.read_text("utf-8")), True
        p = self._path(self.cache_root, key)
        if p.is_file():
            entry = json.loads(p.read_text("utf-8"))
            age_days = (time.time() - entry.get("stored", 0)) / 86400
            if age_days <= self.cache_days or self.offline:
                return entry, True
        return None, False

    def _write(self, key: str, entry: dict) -> None:
        p = self._path(self.cache_root, key)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(entry), "utf-8")

    def cached_call(self, engine: str, what: str, parts: list, fn):
        """A result that is not a plain HTTP request (a duckdb query on remote parquet, a COG read),
        cached like a response. what: shown in the request log. fn() must return JSON-able data."""
        key = self.cache_key("CALL", what, {"parts": parts}, None)
        hit, _ = self._read(key)
        if hit is not None:
            self._log(engine, "QUERY", what, key, 200, cached=True)
            return hit["data"]
        if self.offline:
            self._log(engine, "QUERY", what, key, None, cached=False, note="offline miss")
            raise OfflineMiss(what)
        data = fn()
        self._write(key, {"stored": time.time(), "data": data})
        self._log(engine, "QUERY", what, key, 200, cached=False)
        return data

    # -- requests ----------------------------------------------------------
    def _wait(self, host: str) -> None:
        """Keep the minimum gap between requests to one host. Other hosts are not held up."""
        gap = RATE.get(host, 0.0)
        if not gap:
            return
        with self._lock:
            lock = self._host_locks.setdefault(host, threading.Lock())
        with lock:
            now = time.monotonic()
            wait = self._last.get(host, 0.0) + gap - now
            if wait > 0:
                time.sleep(wait)
            self._last[host] = time.monotonic()

    def _slot(self, host: str):
        """A place in the line for this host: at most AT_ONCE[host] live requests at the same time."""
        n = AT_ONCE.get(host)
        if not n:
            return contextlib.nullcontext()
        with self._lock:
            return self._slots.setdefault(host, threading.BoundedSemaphore(n))

    def client(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client(
                headers={"User-Agent": config.USER_AGENT},
                timeout=httpx.Timeout(self.timeout, connect=CONNECT_S),
                follow_redirects=True,
            )
        return self._client

    def request(
        self,
        method: str,
        url: str,
        *,
        params: dict | None = None,
        json_body: Any = None,
        data: dict | None = None,
        headers: dict | None = None,
        engine: str = "",
        cacheable: bool = True,
        key_url: str = "",
        valid: Callable[[dict], bool] | None = None,
        timeout: float | None = None,
        retries: int = RETRIES,
    ) -> dict[str, Any]:
        """Return {"status", "json" or "text", "cached"}. Raises on network errors.

        key_url: cache under this URL instead of `url` (mirrors of one service share a cache).
        valid: a response failing this test is returned with status None and is not cached.
        timeout: seconds for this request instead of the client default.
        """
        body = json_body if json_body is not None else data
        key = self.cache_key(method, key_url or url, params, body)
        entry, hit = (self._read(key) if cacheable else (None, False))
        shown = url + ("?" + urlencode(_scrub(params)) if params else "")
        if entry is None:
            if self.offline:
                self._log(engine, method, shown, key, None, cached=False, note="offline miss")
                raise OfflineMiss(shown)
            host = httpx.URL(url).host
            resp = None
            for attempt in range(retries + 1):
                try:
                    with self._slot(host):
                        self._wait(host)
                        resp = self.client().request(
                            method, url, params=params, json=json_body, data=data, headers=headers,
                            **({"timeout": httpx.Timeout(timeout, connect=CONNECT_S)} if timeout else {}),
                        )
                except (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError) as exc:
                    if attempt == retries:
                        self._log(engine, method, shown, key, None, cached=False, note=type(exc).__name__)
                        raise
                    time.sleep(_backoff(attempt, None))
                    continue
                except httpx.HTTPError as exc:
                    self._log(engine, method, shown, key, None, cached=False, note=type(exc).__name__)
                    raise
                rl = {k.lower(): v for k, v in resp.headers.items() if "ratelimit" in k.lower()}
                if rl:
                    self.limits[host] = rl
                if resp.status_code in RETRY_STATUS and attempt < retries:
                    time.sleep(_backoff(attempt, resp.headers.get("retry-after")))
                    continue
                break
            entry = {
                "url": shown,
                "status": resp.status_code,
                "stored": time.time(),
                "fetched_at": _now(),
                "content_type": resp.headers.get("content-type", ""),
            }
            if "json" in entry["content_type"]:
                try:
                    entry["json"] = resp.json()
                except ValueError:
                    entry["text"] = resp.text
            else:
                entry["text"] = resp.text
            if valid is not None and resp.status_code == 200 and not valid(entry):
                entry["status"] = None
                entry["error"] = "invalid response body"
            if cacheable and entry["status"] == 200:
                self._write(key, entry)
        self._log(engine, method, shown, key, entry.get("status"), cached=hit)
        entry = dict(entry)
        entry["cached"] = hit
        return entry

    def get_bytes(self, url: str, engine: str = "", max_bytes: int | None = None) -> tuple[bytes, dict]:
        """Raw download, not cached (inputs are hashed and stored by the caller). max_bytes: stop and raise above it."""
        if self.offline:
            raise OfflineMiss(url)
        def once() -> tuple[bytes, dict]:
            self._wait(httpx.URL(url).host)
            with self.client().stream("GET", url) as resp:
                if resp.status_code in RETRY_STATUS:
                    raise _Retry(resp.headers.get("retry-after"))
                resp.raise_for_status()
                chunks, n = [], 0
                for chunk in resp.iter_bytes():
                    n += len(chunk)
                    if max_bytes is not None and n > max_bytes:
                        self._log(engine, "GET", url, "", resp.status_code, cached=False, note="too large")
                        raise ValueError(f"file larger than {max_bytes // (1024 * 1024)} MB, not downloaded")
                    chunks.append(chunk)
                return b"".join(chunks), {"status": resp.status_code, "content_type": resp.headers.get("content-type", ""), "url": str(resp.url)}

        data, meta = _retrying(once)
        self._log(engine, "GET", url, "", meta["status"], cached=False)
        return data, meta

    def cached_bytes(self, url: str, engine: str = "") -> tuple[bytes, bool]:
        """A downloaded file (reference photo, tile), kept in the cache like any response."""
        key = self.cache_key("GET", url, None, None)
        for root in ([self.fixtures] if self.fixtures else []) + [self.cache_root]:
            p = root / "bytes" / key[:2] / key
            if p.is_file() and (root is self.fixtures or self.offline or (time.time() - p.stat().st_mtime) / 86400 <= self.cache_days):
                self._log(engine, "GET", url, key, 200, cached=True)
                return p.read_bytes(), True
        data, _ = self.get_bytes(url, engine, max_bytes=MAX_FILE_BYTES)
        p = self.cache_root / "bytes" / key[:2] / key
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return data, False

    def range_bytes(self, url: str, start: int, end: int, engine: str = "") -> tuple[bytes, bool]:
        """Bytes start..end (inclusive) of a large file (cloud-optimised GeoTIFF), cached like any response.

        Returns b"" when the file does not exist (404: no tile there, for example open sea).
        """
        key = self.cache_key("GET", url, {"range": f"{start}-{end}"}, None)
        for root in ([self.fixtures] if self.fixtures else []) + [self.cache_root]:
            p = root / "bytes" / key[:2] / key
            if p.is_file():
                self._log(engine, "GET", url, key, 200, cached=True)
                return p.read_bytes(), True
        if self.offline:
            raise OfflineMiss(url)
        def once():
            self._wait(httpx.URL(url).host)
            r = self.client().get(url, headers={"Range": f"bytes={start}-{end}"})
            if r.status_code in RETRY_STATUS:
                raise _Retry(r.headers.get("retry-after"))
            return r

        resp = _retrying(once)
        self._log(engine, "GET", url + f" [{start}-{end}]", key, resp.status_code, cached=False)
        if resp.status_code in (403, 404):
            data = b""
        else:
            resp.raise_for_status()
            data = resp.content
        p = self.cache_root / "bytes" / key[:2] / key
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return data, False

    def export(self, dest: Path) -> int:
        """Copy every cached response and file this session's log used into `dest` (a folder of recorded responses)."""
        import shutil

        n = 0
        for e in self.log:
            key = e.get("cache_key")
            if not key:
                continue
            for root in [r for r in (self.fixtures, self.cache_root) if r]:
                for src, rel in ((self._path(root, key), Path(key[:2]) / f"{key}.json"), (root / "bytes" / key[:2] / key, Path("bytes") / key[:2] / key)):
                    out = dest / rel
                    if src.is_file() and not out.is_file():
                        out.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(src, out)
                        n += 1
        return n

    def _log(self, engine, method, url, key, status, cached, note="") -> None:
        self.log.append(
            {
                "time": _now(),
                "engine": engine,
                "method": method,
                "url": url,
                "status": status,
                "cache_key": key,
                "cached": cached,
                **({"note": note} if note else {}),
            }
        )

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None


def _scrub(params: dict | None) -> dict:
    return {
        k: ("***" if k.lower() in SECRET_PARAMS else v) for k, v in (params or {}).items()
    }


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()
