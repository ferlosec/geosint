"""EXIF, XMP and IPTC reading with Pillow and defusedxml."""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from defusedxml import ElementTree as DET
from PIL import ExifTags, Image, IptcImagePlugin

NS = {
    "http://ns.adobe.com/xap/1.0/": "xmp",
    "http://ns.adobe.com/xap/1.0/mm/": "xmpMM",
    "http://ns.adobe.com/xap/1.0/sType/ResourceEvent#": "stEvt",
    "http://ns.adobe.com/photoshop/1.0/": "photoshop",
    "http://purl.org/dc/elements/1.1/": "dc",
    "http://iptc.org/std/Iptc4xmpExt/2008-02-29/": "Iptc4xmpExt",
    "http://iptc.org/std/Iptc4xmpCore/1.0/xmlns/": "Iptc4xmpCore",
    "http://ns.adobe.com/tiff/1.0/": "tiff",
    "http://ns.adobe.com/exif/1.0/": "exif",
    "http://ns.adobe.com/exif/1.0/aux/": "aux",
    "http://ns.adobe.com/lightroom/1.0/": "lr",
    "http://ns.adobe.com/camera-raw-settings/1.0/": "crs",
    "http://ns.google.com/photos/1.0/camera/": "GCamera",
    "http://www.w3.org/1999/02/22-rdf-syntax-ns#": "rdf",
}

SERIAL_TAGS = (
    "BodySerialNumber",
    "LensSerialNumber",
    "CameraSerialNumber",
    "SerialNumber",
    "InternalSerialNumber",
    "CameraOwnerName",
    "aux:SerialNumber",
    "aux:LensSerialNumber",
    "exif:BodySerialNumber",
)


@dataclass
class Metadata:
    exif: dict[str, Any] = field(default_factory=dict)
    gps: dict[str, Any] = field(default_factory=dict)
    xmp: dict[str, list[str]] = field(default_factory=dict)
    iptc: dict[str, str] = field(default_factory=dict)
    png: dict[str, str] = field(default_factory=dict)
    thumbnail: bytes | None = None
    format: str = ""
    size: tuple[int, int] = (0, 0)
    lat: float | None = None
    lon: float | None = None
    gps_direction: float | None = None
    serials: dict[str, str] = field(default_factory=dict)

    @property
    def camera(self) -> str:
        make = str(self.exif.get("Make", "")).strip()
        model = str(self.exif.get("Model", "")).strip()
        if make and model.lower().startswith(make.lower().split()[0]):
            return model
        return " ".join(p for p in (make, model) if p)

    @property
    def captured(self) -> str:
        v = self.exif.get("DateTimeOriginal") or self.exif.get("DateTimeDigitized") or ""
        return str(v).strip()

    @property
    def offset(self) -> str:
        return str(self.exif.get("OffsetTimeOriginal") or self.exif.get("OffsetTime") or "").strip()

    def text_fields(self) -> dict[str, str]:
        """Every textual field, for generator string matching."""
        out: dict[str, str] = {}
        for k in ("Software", "Make", "Model", "Artist", "ImageDescription", "UserComment", "Copyright", "HostComputer"):
            if self.exif.get(k):
                out[f"EXIF:{k}"] = _s(self.exif[k])
        for k, vals in self.xmp.items():
            out[f"XMP:{k}"] = " | ".join(vals)
        for k, v in self.iptc.items():
            out[f"IPTC:{k}"] = v
        for k, v in self.png.items():
            out[f"PNG:{k}"] = v
        return out

    def summary(self) -> dict[str, Any]:
        keep = (
            "Make", "Model", "LensModel", "Software", "DateTimeOriginal", "OffsetTimeOriginal",
            "FocalLength", "FocalLengthIn35mmFilm", "ExposureTime", "FNumber", "ISOSpeedRatings",
        )
        out = {k: _s(self.exif[k]) for k in keep if k in self.exif}
        if self.lat is not None:
            out["GPS"] = f"{self.lat:.6f}, {self.lon:.6f}"
        if self.gps_direction is not None:
            out["GPSImgDirection"] = f"{self.gps_direction:.0f}"
        for k in ("xmp:CreatorTool", "Iptc4xmpExt:DigitalSourceType", "photoshop:Credit"):
            if k in self.xmp:
                out[k] = self.xmp[k][0]
        for k in self.serials:
            out[k] = "present (redacted)"
        return out


def _s(v: Any) -> str:
    if isinstance(v, bytes):
        v = v.replace(b"\x00", b"").decode("utf-8", "replace")
        if v.startswith(("ASCII", "UNICODE")):
            v = v[8:] if v.startswith("ASCII") else v[7:]
    return str(v).strip()


def _ratio(v: Any) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        num, den = v
        return float(num) / float(den)


def _dms(vals: Any, ref: str) -> float:
    d, m, s = (_ratio(x) for x in vals)
    out = d + m / 60 + s / 3600
    return -out if ref in ("S", "W") else out


def read(path: Path) -> Metadata:
    md = Metadata()
    with Image.open(path) as im:
        md.format = im.format or ""
        md.size = im.size
        _read_exif(im, md)
        _read_xmp(im, md)
        _read_iptc(im, md)
        if md.format == "PNG":
            for k, v in im.info.items():
                if isinstance(v, (str, bytes)) and k not in ("icc_profile", "exif", "xmp", "XML:com.adobe.xmp"):
                    md.png[str(k)] = _s(v)
    for k in SERIAL_TAGS:
        v = md.exif.get(k) or (md.xmp.get(k) or [None])[0]
        if v:
            md.serials[k] = _s(v)
    return md


def _read_exif(im: Image.Image, md: Metadata) -> None:
    try:
        exif = im.getexif()
    except Exception:  # noqa: BLE001
        return
    if not exif:
        return
    for tag, val in exif.items():
        md.exif[ExifTags.TAGS.get(tag, str(tag))] = val
    try:
        for tag, val in exif.get_ifd(ExifTags.IFD.Exif).items():
            md.exif[ExifTags.TAGS.get(tag, str(tag))] = val
    except Exception:  # noqa: BLE001
        pass
    try:
        gps = {ExifTags.GPSTAGS.get(t, str(t)): v for t, v in exif.get_ifd(ExifTags.IFD.GPSInfo).items()}
    except Exception:  # noqa: BLE001
        gps = {}
    md.gps = {k: (_s(v) if isinstance(v, bytes) else v) for k, v in gps.items()}
    try:
        if "GPSLatitude" in gps and "GPSLongitude" in gps:
            md.lat = _dms(gps["GPSLatitude"], _s(gps.get("GPSLatitudeRef", "N")))
            md.lon = _dms(gps["GPSLongitude"], _s(gps.get("GPSLongitudeRef", "E")))
            if md.lat == 0 and md.lon == 0:
                md.lat = md.lon = None
        if "GPSImgDirection" in gps:
            md.gps_direction = _ratio(gps["GPSImgDirection"])
    except Exception:  # noqa: BLE001 - malformed GPS is ignored
        md.lat = md.lon = None
    md.thumbnail = _thumbnail(im, exif)


def _thumbnail(im: Image.Image, exif: Image.Exif) -> bytes | None:
    raw = im.info.get("exif")
    if not raw:
        return None
    try:
        ifd1 = exif.get_ifd(ExifTags.IFD.IFD1)
    except Exception:  # noqa: BLE001
        return None
    off, length = ifd1.get(0x0201), ifd1.get(0x0202)
    if not off or not length:
        return None
    base = 6 if raw[:6] == b"Exif\x00\x00" else 0
    blob = raw[base + off : base + off + length]
    return blob if blob[:2] == b"\xff\xd8" else None


def _read_xmp(im: Image.Image, md: Metadata) -> None:
    raw = im.info.get("xmp") or im.info.get("XML:com.adobe.xmp")
    if not raw:
        return
    if isinstance(raw, str):
        raw = raw.encode("utf-8")
    start = raw.find(b"<x:xmpmeta")
    if start < 0:
        start = raw.find(b"<rdf:RDF")
    end = raw.rfind(b"</x:xmpmeta>")
    blob = raw[start : end + len("</x:xmpmeta>")] if start >= 0 and end > 0 else raw
    try:
        root = DET.fromstring(blob)
    except Exception:  # noqa: BLE001
        return
    md.xmp = parse_xmp_tree(root)


def _qname(tag: str) -> str:
    if tag.startswith("{"):
        uri, local = tag[1:].split("}", 1)
        return f"{NS.get(uri, uri)}:{local}"
    return tag


def parse_xmp_tree(root: Any) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}

    def add(k: str, v: str) -> None:
        v = (v or "").strip()
        if v and not k.startswith("rdf:"):
            out.setdefault(k, []).append(v)

    for el in root.iter():
        name = _qname(el.tag)
        for ak, av in el.attrib.items():
            add(_qname(ak), av)
        if el.text and el.text.strip():
            if name == "rdf:li":
                continue
            add(name, el.text)
        # collect list values (rdf:Seq / rdf:Bag / rdf:Alt) under the property name
        for container in el:
            if _qname(container.tag) in ("rdf:Seq", "rdf:Bag", "rdf:Alt"):
                for li in container:
                    if li.text and li.text.strip():
                        add(name, li.text)
    return out


def _read_iptc(im: Image.Image, md: Metadata) -> None:
    try:
        info = IptcImagePlugin.getiptcinfo(im)
    except Exception:  # noqa: BLE001
        info = None
    if not info:
        return
    names = {(2, 80): "By-line", (2, 110): "Credit", (2, 115): "Source", (2, 120): "Caption", (2, 65): "OriginatingProgram", (2, 116): "CopyrightNotice", (2, 40): "SpecialInstructions", (2, 55): "DateCreated", (2, 60): "TimeCreated"}
    for key, name in names.items():
        v = info.get(key)
        if v:
            if isinstance(v, list):
                v = b" | ".join(v)
            md.iptc[name] = _s(v)


def thumbnail_image(md: Metadata) -> Image.Image | None:
    if not md.thumbnail:
        return None
    try:
        return Image.open(io.BytesIO(md.thumbnail)).convert("RGB")
    except Exception:  # noqa: BLE001
        return None
