"""Web pages given as input: find the images on them.

A page URL is not an image. The page is parsed for og:image, twitter:image, <img>, <picture> and
lazy-load sources; every candidate is fetched once to read its real format and dimensions. Icons,
logos, trackers and duplicates (same bytes) are dropped. There is no size limit.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urljoin, urlparse

from PIL import Image

MAX_IMAGES = 40  # fetched per page
SKIP = re.compile(r"(^|[^a-z])(icon|favicon|logo|sprite|avatar|emoji|badge|pixel|spacer|blank|placeholder|tracking)([^a-z]|$)", re.I)
LAZY = ("src", "data-src", "data-original", "data-lazy-src", "data-url", "data-hi-res-src", "data-full-src")


@dataclass
class PageImage:
    url: str
    via: str  # og:image, twitter:image, img
    data: bytes = b""
    width: int = 0
    height: int = 0
    format: str = ""
    sha256: str = ""

    @property
    def name(self) -> str:
        return unquote(Path(urlparse(self.url).path).name) or "image"

    @property
    def size(self) -> int:
        return len(self.data)


@dataclass
class Page:
    url: str
    title: str = ""
    images: list[PageImage] = field(default_factory=list)


class WebPage(Exception):
    """The URL returned an HTML page, not an image."""

    def __init__(self, page: Page):
        super().__init__("That's a web page, not an image.")
        self.page = page


class NotImage(Exception):
    def __init__(self, content_type: str):
        super().__init__(f"Not an image (content-type: {content_type or 'none'})")
        self.content_type = content_type


def is_html(data: bytes, content_type: str) -> bool:
    if "html" in (content_type or "").lower():
        return True
    head = data[:512].lstrip().lower()
    return head.startswith((b"<!doctype html", b"<html", b"<head", b"<body"))


def image_format(data: bytes) -> tuple[str, int, int]:
    """Format and dimensions from the bytes, or ('', 0, 0) when Pillow cannot read them."""
    try:
        with Image.open(io.BytesIO(data)) as im:
            return im.format or "", im.size[0], im.size[1]
    except Exception:  # noqa: BLE001
        return "", 0, 0


def _largest_srcset(srcset: str) -> str:
    best, best_w = "", -1.0
    for part in srcset.split(","):
        bits = part.strip().split()
        if not bits:
            continue
        w = 0.0
        if len(bits) > 1:
            m = re.match(r"([\d.]+)([wx])", bits[1])
            if m:
                w = float(m.group(1)) * (1000 if m.group(2) == "x" else 1)
        if w > best_w:
            best, best_w = bits[0], w
    return best


class _Parser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.found: list[tuple[str, str, str]] = []  # url, via, alt/class text
        self.title = ""
        self._in_title = False
        self.base = ""

    def handle_starttag(self, tag: str, attrs_list) -> None:
        a = {k.lower(): (v or "") for k, v in attrs_list}
        if tag == "base" and a.get("href"):
            self.base = a["href"]
        elif tag == "title":
            self._in_title = True
        elif tag == "meta":
            key = (a.get("property") or a.get("name") or "").lower()
            if key in ("og:image", "og:image:url", "og:image:secure_url", "twitter:image", "twitter:image:src") and a.get("content"):
                self.found.append((a["content"], "twitter:image" if key.startswith("twitter") else "og:image", ""))
        elif tag == "link" and a.get("rel", "").lower() == "image_src" and a.get("href"):
            self.found.append((a["href"], "og:image", ""))
        elif tag in ("img", "source"):
            attr_text = " ".join((a.get("alt", ""), a.get("class", ""), a.get("id", "")))
            src = _largest_srcset(a.get("srcset") or a.get("data-srcset") or "")
            if not src:
                src = next((a[k] for k in LAZY if a.get(k)), "")
            if src:
                self.found.append((src, "img", attr_text))

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._in_title and len(self.title) < 200:
            self.title += data.strip()


def extract(html: str, page_url: str) -> tuple[str, list[PageImage]]:
    """Title and image URLs on the page, resolved, filtered and de-duplicated by URL. Not yet fetched."""
    p = _Parser()
    with contextlib.suppress(Exception):  # broken markup: keep what was parsed
        p.feed(html)
    base = urljoin(page_url, p.base) if p.base else page_url
    out: list[PageImage] = []
    seen: set[str] = set()
    for raw, via, attr_text in p.found:
        raw = raw.strip()
        if not raw or raw.startswith(("data:", "blob:", "javascript:")):
            continue
        url = urljoin(base, raw)
        if urlparse(url).scheme not in ("http", "https"):
            continue
        path = urlparse(url).path.lower()
        if path.endswith((".svg", ".ico", ".gif")) or SKIP.search(path) or (via == "img" and SKIP.search(attr_text)):
            continue
        if url in seen:
            continue
        seen.add(url)
        out.append(PageImage(url, via))
    # meta images first: they are the page's own choice of lead image
    out.sort(key=lambda im: im.via == "img")
    return p.title, out[:MAX_IMAGES]


def fetch(page: Page, get) -> Page:
    """Fetch every image once: real format and size, drop small and duplicate files.

    `get(url)` returns (bytes, content_type) and raises on failure.
    """
    kept: list[PageImage] = []
    hashes: set[str] = set()
    for im in page.images:
        try:
            data, ctype = get(im.url)
        except Exception:  # noqa: BLE001 - a broken image on the page is skipped
            continue
        if is_html(data, ctype):
            continue
        fmt, w, h = image_format(data)
        if not fmt:
            continue
        digest = hashlib.sha256(data).hexdigest()
        if digest in hashes:
            continue
        hashes.add(digest)
        im.data, im.format, im.width, im.height, im.sha256 = data, fmt, w, h, digest
        kept.append(im)
    page.images = kept
    return page


def thumbnail(im: PageImage, px: int = 240) -> Image.Image:
    """A small copy with faces blurred, for pick lists in the web console."""
    from geosint import faces

    img = Image.open(io.BytesIO(im.data)).convert("RGB")
    img.thumbnail((px * 2, px * 2))
    img = faces.blur(img, faces.detect(img))
    img.thumbnail((px, px))
    return img
