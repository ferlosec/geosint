"""Authenticity verdict from what the file declares about itself.

Declared (certain): C2PA, IPTC/XMP DigitalSourceType, generator PNG chunks, generator strings,
decodable watermarks. Edit traces: editor software, C2PA edit actions, XMP history,
thumbnail that no longer matches the image. Absence of signals is never called authentic.
"""

from __future__ import annotations

import re
from pathlib import Path

import imagehash
from PIL import Image

from geosint import refdata
from geosint.models import (
    DETECTED,
    EDITED,
    INFO,
    MATCH,
    NO_SYNTHETIC_SIGNALS,
    NONE,
    SKIP,
    SYNTHETIC_DECLARED,
    UNDETERMINED,
    Authenticity,
    Evidence,
)
from geosint.provenance import c2pa_read, generators, jpeg, metadata, timeline, watermark

EDIT_ACTIONS = {
    "c2pa.edited", "c2pa.color_adjustments", "c2pa.cropped", "c2pa.filtered", "c2pa.drawing",
    "c2pa.resized", "c2pa.transcoded", "c2pa.repackaged", "c2pa.placed", "c2pa.removed",
}
THUMB_MAX_DISTANCE = 12  # pHash bits; above this the EXIF thumbnail shows a different picture


def assess(path: Path, md: metadata.Metadata, img: Image.Image | None, name: str = "") -> Authenticity:
    a = Authenticity()
    ev: list[Evidence] = []
    fields = md.text_fields()

    # C2PA
    c2 = c2pa_read.read(path)
    if c2.present:
        fields["C2PA:generator"] = c2.generator
        signed = "signed" if c2.signed else "unsigned"
        ev.append(Evidence(
            clue=f"C2PA manifest, {signed}" + (f" by {c2.issuer}" if c2.issuer else ""),
            source="c2pa", check=f"validation {c2.validation or 'unknown'}",
            result=MATCH if c2.validation in ("valid", "trusted") else INFO, engine="provenance",
            detail={"generator": c2.generator, "actions": c2.actions, "digital_source_types": c2.digital_source_types, "issuer": c2.issuer, "signed_at": c2.signed_at},
        ))
    elif c2.error:
        ev.append(Evidence("C2PA read error", "c2pa", c2.error, INFO, engine="provenance"))

    declared: list[tuple[str, str, str, str]] = []  # generator, vendor, method, source

    # DigitalSourceType from C2PA actions and XMP
    dst_terms = {generators.dst_term(v) for v in c2.digital_source_types}
    for k in ("Iptc4xmpExt:DigitalSourceType", "Iptc4xmpExt:DigitalSourceFileType"):
        for v in md.xmp.get(k, []):
            dst_terms.add(generators.dst_term(v))
    vocab = generators.digital_source_types()
    for term in sorted(dst_terms):
        entry = vocab.get(term)
        if entry and entry["declared"]:
            where = "C2PA" if term in {generators.dst_term(v) for v in c2.digital_source_types} else "IPTC/XMP"
            declared.append(("", "", f"{where} DigitalSourceType {term}", entry["source"]))
            ev.append(Evidence(f"DigitalSourceType {term}", where.lower(), entry["meaning"], DETECTED, engine="provenance", detail={"term": term}))
        elif entry:
            ev.append(Evidence(f"DigitalSourceType {term}", "iptc/xmp", entry["meaning"], INFO, engine="provenance"))

    # generator signatures
    hits = generators.match(fields)
    for h in hits:
        method = {
            "PNG": "PNG " + h.field.split(":", 1)[1] + " chunk",
            "C2PA": "C2PA",
        }.get(h.field.split(":", 1)[0], h.field)
        if h.tool and h.field.startswith("PNG"):
            method += f", {h.tool}"
        declared.append((h.name, h.vendor_name, method, h.source))
        extra = []
        if h.model_hash:
            extra.append(f"hash {h.model_hash}")
        if h.loras:
            extra.append("LoRA " + ", ".join(h.loras))
        ev.append(Evidence(
            clue=f"{h.tool}: {h.model or h.generator}" + (f" ({'; '.join(extra)})" if extra else ""),
            source=h.field, check=f"generator signature {h.id}", result=DETECTED, engine="provenance",
            detail={"model": h.model, "hash": h.model_hash, "loras": list(h.loras), "tool": h.tool, "vendor": h.vendor, "source": h.source},
        ))

    # watermarks
    wm_hits = []
    if img is not None:
        wm_hits = watermark.check(img)
        for w in wm_hits:
            declared.append((w.generator, w.vendor, f"DWT-DCT watermark {w.id}", w.source))
            ev.append(Evidence(f"invisible watermark {w.id}", "dwtDct decoder", f"{w.bits}-bit payload, {w.agreement:.0%} bits agree", DETECTED, engine="provenance"))
        ev.append(Evidence("SynthID and proprietary marks", "not checked", "no offline decoder exists", SKIP, engine="provenance"))

    # edit traces
    edits: list[str] = []
    for k in ("EXIF:Software", "XMP:xmp:CreatorTool", "XMP:stEvt:softwareAgent", "IPTC:OriginatingProgram"):
        if k in fields:
            e = generators.editor_hit(fields[k])
            if not e and k == "EXIF:Software":
                e = generators.software_program(fields[k], str(md.exif.get("Make", "")), str(md.exif.get("Model", "")))
            if e:
                edits.append(f"{k.split(':')[-1]} {e}")
    for act in c2.actions:
        if act in EDIT_ACTIONS:
            edits.append(f"C2PA action {act}")
    if md.xmp.get("stEvt:action"):
        acts = [x for x in md.xmp["stEvt:action"] if x not in ("created",)]
        if acts:
            edits.append("XMP history: " + ", ".join(dict.fromkeys(acts)))
    thumb = metadata.thumbnail_image(md)
    thumb_dist = None
    if thumb is not None and img is not None:
        dist = thumb_dist = imagehash.phash(thumb) - imagehash.phash(img.convert("RGB"))
        if dist > THUMB_MAX_DISTANCE:
            edits.append(f"EXIF thumbnail differs from image (pHash distance {dist})")
            ev.append(Evidence("EXIF thumbnail vs image", "exif", f"pHash distance {dist}, different picture", DETECTED, engine="provenance"))
    for e in edits:
        if not e.startswith("EXIF thumbnail"):
            ev.append(Evidence(e, "metadata", "edit trace", DETECTED, engine="provenance"))

    # privacy-relevant serials
    for k in md.serials:
        ev.append(Evidence(f"{k} present", "exif/xmp", "identifying serial, redacted from exports", INFO, engine="provenance"))

    a.checks = _checks(c2, dst_terms, vocab, hits, img, wm_hits, edits, md, thumb_dist, len(fields))
    enc, traces = _encoder_checks(path, md, name or path.name, fields, img)
    a.checks += enc
    edits += traces["edits"]
    tl = timeline.collect(md, name or path.name)
    best = tl.best
    a.camera = md.camera
    a.captured = best.text() if best else ""
    a.captured_source = best.field if best else ""
    a.signals = ev

    if declared:
        gen = next((d for d in declared if d[0]), declared[0])
        a.verdict = SYNTHETIC_DECLARED
        a.generator = gen[0] or (c2.generator if c2.present else "") or "generator not named"
        a.vendor = gen[1]
        methods = list(dict.fromkeys(d[2] for d in declared))
        if c2.present and c2.signed and any("C2PA" in m for m in methods):
            methods = ["C2PA, signed" if m.startswith("C2PA") else m for m in methods]
        a.method = "; ".join(dict.fromkeys(methods))
        if edits:
            a.also.append(EDITED)
    elif edits:
        a.verdict = EDITED
        a.method = "; ".join(edits)
    elif md.camera and best is not None:
        a.verdict = NO_SYNTHETIC_SIGNALS
        a.method = "camera data present, no AI label, no sign of editing"
    else:
        a.verdict = UNDETERMINED
        facts = ["no camera data in the file" if not md.camera else "camera named but no capture time"]
        facts += traces["facts"]
        facts.append("no AI label found")
        a.method = "; ".join(facts)
        a.note = "Messengers and social platforms remove camera data, so this alone says nothing about the image."
    return a


def _checks(c2, dst_terms, vocab, hits, img, wm_hits, edits, md, thumb_dist, n_fields) -> list[Evidence]:
    """One row per detector that ran: DETECTED, NONE or SKIP."""
    rows: list[Evidence] = []

    def row(name: str, source: str, result: str, detail: str) -> None:
        rows.append(Evidence(name, source, detail, result, engine="authenticity"))

    if c2.present:
        row("C2PA manifest", "c2pa-python", DETECTED, f"{'signed' if c2.signed else 'unsigned'}{' by ' + c2.issuer if c2.issuer else ''}, validation {c2.validation or 'unknown'}")
    else:
        row("C2PA manifest", "c2pa-python", NONE, c2.error or "no manifest")
    declared_terms = sorted(t for t in dst_terms if (vocab.get(t) or {}).get("declared"))
    row("IPTC DigitalSourceType", "C2PA, XMP", DETECTED if declared_terms else NONE, ", ".join(declared_terms) or "no AI source type")
    row("Generator signatures", f"{n_fields} metadata fields", DETECTED if hits else NONE,
        "; ".join(dict.fromkeys(f"{h.tool or h.name} ({h.field})" for h in hits)) or "no known generator in PNG chunks, EXIF, XMP, IPTC")
    if img is None or min(img.size) < watermark.MIN_SIDE:
        row("DWT-DCT watermark", "dwtDct decoder", SKIP, f"image smaller than {watermark.MIN_SIDE} px")
    else:
        row("DWT-DCT watermark", "dwtDct decoder", DETECTED if wm_hits else NONE, ", ".join(w.id for w in wm_hits) or "no known payload (SD 1.x, SDXL)")
    row("SynthID and proprietary marks", "none available", SKIP, "no offline decoder exists")
    editor = [e for e in edits if not e.startswith(("C2PA action", "XMP history", "EXIF thumbnail"))]
    row("Editor software", "EXIF, XMP, IPTC", DETECTED if editor else NONE, "; ".join(editor) or "no editor named")
    c2_edits = [e for e in edits if e.startswith("C2PA action")]
    if c2.present:
        row("C2PA edit actions", "c2pa-python", DETECTED if c2_edits else NONE, "; ".join(c2_edits) or "none")
    xmp_hist = [e for e in edits if e.startswith("XMP history")]
    row("XMP edit history", "XMP", DETECTED if xmp_hist else NONE, "; ".join(xmp_hist) or "no history events")
    if thumb_dist is None:
        row("EXIF thumbnail vs image", "EXIF", SKIP, "no embedded thumbnail")
    else:
        row("EXIF thumbnail vs image", "EXIF", DETECTED if thumb_dist > THUMB_MAX_DISTANCE else NONE,
            f"pHash distance {thumb_dist}" + (", different picture" if thumb_dist > THUMB_MAX_DISTANCE else ", same picture"))
    cam = " ".join(x for x in (md.camera, md.captured) if x)
    row("Camera metadata", "EXIF", INFO, cam or "absent")
    return rows


def platform_traces(name: str, fields: dict[str, str]) -> list[dict]:
    hits = []
    for t in refdata.load("platforms.toml").get("trace", []):
        value = name if t["field"] == "filename" else fields.get(t["field"], "")
        if value and re.search(t["pattern"], value):
            hits.append({"id": t["id"], "platform": t["platform"], "field": t["field"], "source": t["source"]})
    return hits


def _encoder_checks(path: Path, md: metadata.Metadata, name: str, fields: dict[str, str], img) -> tuple[list[Evidence], dict]:
    """Encoder, block-grid and platform rows, plus edit traces and plain facts for the verdict."""
    rows: list[Evidence] = []
    traces: dict = {"edits": [], "facts": []}
    jt = jpeg.read(path)
    if jt.is_jpeg:
        detail = f"{jt.encoder}, {jt.subsampling or 'subsampling unknown'}{', progressive' if jt.progressive else ''}"
        if jt.ijg_quality is not None and md.camera:
            rows.append(Evidence("JPEG re-saved after capture", "quantization tables", detail + "; camera data kept but the tables are generic libjpeg, not camera firmware", DETECTED, engine="authenticity"))
            traces["edits"].append(f"re-saved by software after capture (JPEG quality {jt.ijg_quality})")
        else:
            rows.append(Evidence("JPEG encoder", "quantization tables", detail, INFO, engine="authenticity"))
            q = jt.ijg_quality or jt.estimated_quality
            if q:
                traces["facts"].append(f"last saved as JPEG quality {q}" + (" by general software" if jt.ijg_quality else ""))
    g = jpeg.grid(img) if img is not None else None
    if g is not None and (g.phase_x or g.phase_y):
        dx, dy = g.shift
        rows.append(Evidence("Crop after JPEG compression", "8x8 block grid", f"older block grid shifted by {dx} px across, {dy} px down (strength {g.strength}): cropped, then saved again", DETECTED, engine="authenticity"))
        traces["edits"].append(f"cropped after JPEG compression (grid shifted {dx},{dy} px)")
    elif g is not None and not jt.is_jpeg:
        rows.append(Evidence("JPEG history", "8x8 block grid", f"JPEG block grid in a {md.format or 'non-JPEG'} file (strength {g.strength}): converted from a JPEG", DETECTED, engine="authenticity"))
        traces["facts"].append(f"converted from a JPEG to {md.format or 'another format'}")
    else:
        rows.append(Evidence("Crop after JPEG compression", "8x8 block grid", "no shifted block grid (a heavy re-save can hide one)" if g is None else f"block grid aligned with the edges (strength {g.strength})", NONE, engine="authenticity"))
    hits = platform_traces(name, fields)
    rows.append(Evidence("Platform traces", "file name, IPTC", "; ".join(f"{h['platform']} ({h['field']})" for h in hits) or "no known platform naming or marker", DETECTED if hits else NONE, engine="authenticity"))
    if hits:
        traces["facts"].append("passed through " + ", ".join(dict.fromkeys(h["platform"] for h in hits)))
    return rows, traces
