"""Automated reverse image search with the TinEye API. Only with TINEYE_API_KEY, which the analyst sets.

The face-blurred copy is sent, never the original. Endpoint, authentication and fields follow TinEye's
official client (github.com/TinEye/pytineye, MIT): POST /rest/search/ with the x-api-key header and the
image as the multipart field image_upload. The answer is cached per image hash.
"""

from __future__ import annotations

import io

from geosint.config import Config
from geosint.net import Net

API = "https://api.tineye.com/rest/search/"
LIMIT = 50


def search(net: Net, cfg: Config, img, sha256: str) -> list[dict]:
    """Copies of the image online: [{image_url, domain, score, backlinks: [{url, backlink, crawl_date}]}]."""
    key = cfg.key("tineye")
    if not key:
        return []
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=90)

    def call() -> list[dict]:
        import httpx

        from geosint.net import _retrying

        def once():
            r = net.client().post(API, headers={"x-api-key": key}, data={"limit": LIMIT, "offset": 0, "sort": "crawl_date", "order": "asc"},
                                  files={"image_upload": ("image.jpg", buf.getvalue(), "image/jpeg")}, timeout=httpx.Timeout(60, connect=5))
            return r

        r = _retrying(once)
        obj = r.json()
        if r.status_code != 200 or obj.get("code") != 200:
            raise RuntimeError(f"TinEye answered {obj.get('code', r.status_code)}: {'; '.join(map(str, obj.get('messages') or []))[:160]}")
        return [{"image_url": m.get("image_url", ""), "domain": m.get("domain", ""), "score": m.get("score"),
                 "backlinks": [{"url": b.get("url", ""), "backlink": b.get("backlink", ""), "crawl_date": b.get("crawl_date", "")}
                               for b in m.get("backlinks") or []]}
                for m in (obj.get("results") or {}).get("matches") or []]

    return net.cached_call("tineye", f"TinEye search {sha256[:12]}", [sha256], call)


def earliest(matches: list[dict]) -> tuple[str, str]:
    """(date, page) of the first time a copy was seen online, or ('', '')."""
    seen = [(b["crawl_date"], b["backlink"] or b["url"]) for m in matches for b in m["backlinks"] if b["crawl_date"]]
    return min(seen) if seen else ("", "")
