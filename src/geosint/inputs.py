"""Input resolution: local paths, directories and URLs.

URLs are downloaded into the case folder, hashed, and recorded with source URL and fetch time.
"""

from __future__ import annotations

import hashlib
import mimetypes
import os
import re
import shutil
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import imagehash
from PIL import Image

from geosint import config
from geosint.models import InputInfo
from geosint.net import Net

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".heic", ".bmp", ".gif"}
MAX_DOWNLOAD = 200 * 1024 * 1024


def clean_arg(raw: str) -> str:
    """Strip quotes and whitespace; convert Windows paths when running under WSL."""
    s = raw.strip().strip("\"'").strip()
    if is_url(s):
        return s
    return wsl_path(s)


def is_wsl() -> bool:
    if os.environ.get("WSL_DISTRO_NAME"):
        return True
    try:
        return "microsoft" in Path("/proc/version").read_text().lower()
    except OSError:
        return False


def wsl_path(s: str, force: bool | None = None) -> str:
    """C:\\Users\\x\\a.jpg -> /mnt/c/Users/x/a.jpg under WSL."""
    m = re.match(r"^([A-Za-z]):[\\/](.*)$", s)
    if not m or not (is_wsl() if force is None else force):
        return s
    rest = m.group(2).replace("\\", "/")
    return f"/mnt/{m.group(1).lower()}/{rest}"


def is_url(s: str) -> bool:
    return urlparse(s).scheme in ("http", "https")


def default_case_dir() -> Path:
    return config.data_home() / "cases" / "inbox"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def media_type(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in IMAGE_EXT:
        return "image"
    guess = mimetypes.guess_type(path.name)[0] or ""
    if guess.startswith("video/"):
        return "video"
    return "unknown"


@dataclass
class Resolved:
    path: Path
    info: InputInfo


def describe(path: Path, source_url: str = "", fetched_at: str = "", name: str = "") -> InputInfo:
    info = InputInfo(
        name=name or path.name,
        path=str(path),
        sha256=sha256_file(path),
        size=path.stat().st_size,
        media_type=media_type(path),
        source_url=source_url,
        fetched_at=fetched_at,
    )
    if info.media_type == "image":
        try:
            with Image.open(path) as im:
                info.width, info.height = im.size
                info.format = im.format or ""
                rgb = im.convert("RGB")
                info.phash = str(imagehash.phash(rgb))
                info.dhash = str(imagehash.dhash(rgb))
        except Exception:  # noqa: BLE001 - unreadable image is reported, not fatal
            info.media_type = "unknown"
    return info


def download(url: str, net: Net, case_dir: Path | None = None) -> Resolved:
    """Fetch an image URL into the case folder. A web page raises WebPage with the images found on it;
    anything else that is not an image raises NotImage. Neither is written to disk."""
    from geosint import pages

    case_dir = case_dir or default_case_dir()
    purge_pages(case_dir)
    data, meta = net.get_bytes(url, engine="input")
    if len(data) > MAX_DOWNLOAD:
        raise ValueError(f"download larger than {MAX_DOWNLOAD // (1024 * 1024)} MB")
    ctype = (meta.get("content_type") or "").split(";")[0].strip()
    if pages.is_html(data, ctype):
        page_url = meta.get("url") or url
        title, found = pages.extract(data.decode(_charset(meta.get("content_type", "")), "replace"), page_url)
        page = pages.fetch(pages.Page(page_url, title, found), lambda u: _get(net, u))
        raise pages.WebPage(page)
    fmt, _, _ = pages.image_format(data)
    if not fmt:
        raise pages.NotImage(ctype)
    return save(data, url, case_dir, name=Path(urlparse(url).path).name or "download")


def save(data: bytes, url: str, case_dir: Path | None = None, name: str = "", source_page: str = "") -> Resolved:
    """Store image bytes by hash, record image URL and source page in the case log."""
    from geosint import pages

    case_dir = case_dir or default_case_dir()
    fmt, _, _ = pages.image_format(data)
    digest = hashlib.sha256(data).hexdigest()
    ext = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp", "TIFF": ".tif", "GIF": ".gif", "BMP": ".bmp", "MPO": ".jpg"}.get(fmt, "")
    ext = ext or Path(name).suffix.lower() or ".img"
    dest = case_dir / "files" / f"{digest[:16]}{ext}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    fetched = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    info = describe(dest, source_url=url, fetched_at=fetched, name=name or dest.name)
    info.source_page = source_page
    _record(case_dir, info)
    return Resolved(dest, info)


def _get(net: Net, url: str) -> tuple[bytes, str]:
    data, meta = net.get_bytes(url, engine="input")
    if len(data) > MAX_DOWNLOAD:
        raise ValueError("too large")
    return data, meta.get("content_type", "")


def _charset(content_type: str) -> str:
    m = re.search(r"charset=([\w-]+)", content_type or "", re.I)
    try:
        return __import__("codecs").lookup(m.group(1)).name if m else "utf-8"
    except LookupError:
        return "utf-8"


def purge_pages(case_dir: Path) -> None:
    """Remove web pages an earlier version stored as inputs, and their case log entries."""
    files = case_dir / "files"
    gone = [p for p in files.glob("*.htm*")] if files.is_dir() else []
    for p in gone:
        p.unlink(missing_ok=True)
    log = case_dir / "sources.jsonl"
    if gone and log.is_file():
        import json

        names = {p.name for p in gone}

        def stored(line: str) -> str:
            try:
                return Path(str(json.loads(line).get("path", ""))).name
            except (ValueError, AttributeError):
                return ""

        keep = [ln for ln in log.read_text("utf-8").splitlines() if ln.strip() and stored(ln) not in names]
        log.write_text("\n".join(keep) + ("\n" if keep else ""), "utf-8")


def _record(case_dir: Path, info: InputInfo) -> None:
    import json
    from dataclasses import asdict

    log = case_dir / "sources.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(asdict(info)) + "\n")


def resolve(arg: str, net: Net, case_dir: Path | None = None) -> Resolved:
    s = clean_arg(arg)
    if is_url(s):
        return download(s, net, case_dir)
    p = Path(s).expanduser()
    if not p.is_file():
        raise FileNotFoundError(s)
    return Resolved(p, describe(p))


def expand_dir(directory: Path) -> list[Path]:
    return sorted(
        p for p in directory.rglob("*") if p.is_file() and p.suffix.lower() in IMAGE_EXT
    )


def copy_into(path: Path, dest_dir: Path) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / path.name
    shutil.copy2(path, dest)
    return dest


def search_links(source_url: str = "") -> dict[str, str]:
    """Reverse image search upload pages. Never the image URL: the service would see the faces.
    The analyst uploads the face-blurred copy."""
    return {
        "Google Lens": "https://lens.google.com/",
        "Bing": "https://www.bing.com/visualsearch",
        "Yandex": "https://yandex.com/images/",
        "TinEye": "https://tineye.com/",
    }
