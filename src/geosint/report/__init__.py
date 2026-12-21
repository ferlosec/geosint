"""Export a Result by file extension."""

from __future__ import annotations

from pathlib import Path

from geosint.models import Result

FORMATS = {".html": "html", ".json": "json", ".geojson": "geojson", ".kml": "kml", ".zip": "pack", ".png": "evidence"}


def fmt_for(path: Path) -> str:
    name = path.name.lower()
    for ext, fmt in FORMATS.items():
        if name.endswith(ext):
            return fmt
    raise ValueError(f"unknown export format: {path.name} (use {', '.join(FORMATS)})")


def write(r: Result, path: Path, offline: bool = False, extra_tiles: Path | None = None) -> Path:
    from geosint.report import exports, html

    fmt = fmt_for(path)
    if fmt == "evidence":
        from geosint.report import evidence

        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(evidence.render(r, offline=offline, extra_tiles=extra_tiles))
        return path
    if fmt == "pack":
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(pack(r, offline=offline))
        return path
    if fmt == "html":
        text = html.render(r, offline=offline, extra_tiles=extra_tiles)
    elif fmt == "json":
        text = exports.to_json(r)
    elif fmt == "geojson":
        text = exports.to_geojson(r)
    else:
        text = exports.to_kml(r)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, "utf-8")
    return path


def write_all(r: Result, out_dir: Path, stem: str = "report", offline: bool = False, extra_tiles: Path | None = None) -> list[Path]:
    names = {"html": f"{stem}.html", "json": "result.json", "geojson": f"{stem}.geojson", "kml": f"{stem}.kml"}
    return [write(r, out_dir / n, offline, extra_tiles) for n in names.values()]


def pack(r: Result, case: dict | None = None, offline: bool = False) -> bytes:
    """Handover pack: report, JSON, GeoJSON, KML, the photo with faces hidden and clue boxes, the evidence image, the plain summary,
    the case notes, and a SHA-256 list of every file. Never the original photo: it may show faces."""
    import hashlib
    import io
    import json
    import zipfile

    from geosint.report import annotate, evidence, explain, exports, html

    stem = Path(r.input.name).stem if r.input.name else r.input.sha256[:12]
    buf = io.BytesIO()
    img = io.BytesIO()
    annotate.annotated(r).convert("RGB").save(img, "JPEG", quality=90)
    files = {
        f"{stem}.html": html.render(r, offline=offline).encode(),
        "result.json": exports.to_json(r).encode(),
        f"{stem}.geojson": exports.to_geojson(r).encode(),
        f"{stem}.kml": exports.to_kml(r).encode(),
        f"{stem}-boxes.jpg": img.getvalue(),
        f"{stem}-evidence.png": evidence.render(r, offline=offline),
        "summary.txt": (explain.summary(r) + "\n").encode(),
    }
    if case:
        files["case.json"] = json.dumps(case, indent=2, ensure_ascii=False).encode()
    sums = "".join(f"{hashlib.sha256(b).hexdigest()}  {n}\n" for n, b in files.items())
    sums += f"{r.input.sha256}  {r.input.name or 'input'} (the original photo, not included)\n"
    files["SHA256SUMS"] = sums.encode()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for n, b in files.items():
            z.writestr(f"{stem}-geosint/{n}", b)
    return buf.getvalue()
