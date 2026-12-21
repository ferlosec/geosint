"""Match metadata fields against data/generators.toml."""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass

from geosint import refdata


@dataclass
class GeneratorHit:
    id: str
    field: str
    generator: str
    tool: str
    vendor: str
    model: str = ""
    model_hash: str = ""
    loras: tuple[str, ...] = ()
    source: str = ""
    excerpt: str = ""

    @property
    def name(self) -> str:
        """Vendor, family and checkpoint when the file names them; otherwise the generator."""
        fam = family(self.model) if self.model else None
        if fam:
            return f"{fam['vendor']} {fam['family']} ({self.model})"
        if self.model:
            return f"{self.vendor} {self.model}" if self.vendor and self.vendor.split()[0].lower() not in self.model.lower() and "checkpoint" not in self.vendor else self.model
        return self.generator

    @property
    def vendor_name(self) -> str:
        fam = family(self.model) if self.model else None
        return fam["vendor"] if fam else self.vendor


def family(model: str) -> dict | None:
    for fam in refdata.load("generators.toml").get("model_family", []):
        if re.search(fam["regex"], model, re.IGNORECASE):
            return fam
    return None


def _first_group(rx: str, text: str) -> str:
    m = re.search(rx, text, re.IGNORECASE)
    if not m:
        return ""
    groups = [g for g in m.groups() if g] if m.groups() else [m.group(0)]
    return (groups[0] if groups else m.group(0)).strip()


def match(fields: dict[str, str]) -> list[GeneratorHit]:
    sigs = refdata.load("generators.toml")
    hits: list[GeneratorHit] = []
    seen: set[str] = set()
    for pat in sigs.get("pattern", []):
        globs = pat["field"].split("|")
        for fname, text in fields.items():
            if not any(fnmatch.fnmatchcase(fname, g) for g in globs):
                continue
            if not re.search(pat["regex"], text, re.IGNORECASE | re.MULTILINE):
                continue
            if pat["id"] in seen:
                continue
            seen.add(pat["id"])
            loras: tuple[str, ...] = ()
            if pat.get("lora"):
                loras = tuple(dict.fromkeys(m for m in re.findall(pat["lora"], text) if m))
            hits.append(
                GeneratorHit(
                    id=pat["id"],
                    field=fname,
                    generator=pat["generator"],
                    tool=pat.get("tool", ""),
                    vendor=pat.get("vendor", ""),
                    model=_first_group(pat["model"], text) if pat.get("model") else "",
                    model_hash=_first_group(pat["hash"], text) if pat.get("hash") else "",
                    loras=loras,
                    source=pat.get("source", ""),
                    excerpt=text[:160],
                )
            )
    return hits


def digital_source_types() -> dict[str, dict]:
    return {d["term"]: d for d in refdata.load("generators.toml").get("digital_source_type", [])}


def dst_term(value: str) -> str:
    """'http://cv.iptc.org/newscodes/digitalsourcetype/trainedAlgorithmicMedia' -> term."""
    return value.rstrip("/").rsplit("/", 1)[-1]


def editor_hit(text: str) -> str:
    for ed in refdata.load("generators.toml").get("editor", []):
        m = re.search(ed["regex"], text, re.IGNORECASE)
        if m:
            return m.group(0)
    return ""


def software_program(software: str, make: str = "", model: str = "") -> str:
    """The program named in EXIF Software when it is not the camera's own firmware, else ""."""
    fw = refdata.load("generators.toml").get("firmware", {})
    skip = {w.lower() for w in fw.get("words", [])}
    skip |= {w.lower() for w in re.findall(r"[^\W\d_]+", f"{make} {model}")}
    words = [w for w in re.findall(r"(?<![\w])[^\W\d_]{4,}(?![\w])", software or "") if w.lower() not in skip]
    return " ".join(words) if words else ""


def watermarks() -> list[dict]:
    return refdata.load("generators.toml").get("watermark", [])
