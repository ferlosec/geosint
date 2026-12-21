import io

from PIL import Image

from geosint.models import EDITED, NO_SYNTHETIC_SIGNALS, SYNTHETIC_DECLARED, UNDETERMINED
from geosint.provenance import authenticity, c2pa_read, generators, metadata


def assess(path):
    md = metadata.read(path)
    with Image.open(path) as im:
        img = im.convert("RGB")
    return authenticity.assess(path, md, img)


def test_sd_parameters_chunk(fix):
    a = assess(fix / "sd_params.png")
    assert a.verdict == SYNTHETIC_DECLARED
    assert a.generator == "Stability AI Stable Diffusion XL (sd_xl_base_1.0)"
    assert a.vendor == "Stability AI"
    assert "PNG parameters chunk" in a.method
    row = next(e for e in a.signals if e.source == "PNG:parameters")
    assert row.detail["hash"] == "31e35c80fc"
    assert row.detail["loras"] == ["citystyle_v2"]


def test_comfyui_checkpoint_and_lora(fix):
    a = assess(fix / "comfyui.png")
    assert a.verdict == SYNTHETIC_DECLARED
    assert "FLUX.1" in a.generator and "flux1-dev.safetensors" in a.generator
    row = next(e for e in a.signals if e.source == "PNG:prompt")
    assert row.detail["loras"] == ["harbour_lora.safetensors"]


def test_c2pa_signed_declaration(fix):
    info = c2pa_read.read(fix / "c2pa_ai.jpg")
    assert info.present and info.signed
    assert info.issuer == "C2PA Test Signing Cert"
    a = assess(fix / "c2pa_ai.jpg")
    assert a.verdict == SYNTHETIC_DECLARED
    assert a.generator == "OpenAI gpt-image-1"
    assert "C2PA, signed" in a.method
    assert any("trainedAlgorithmicMedia" in e.clue for e in a.signals)


def test_plain_png_undetermined(fix):
    assert assess(fix / "plain.png").verdict == UNDETERMINED


def _jpeg_with(tmp_path, exif_items=None, xmp=None, name="x.jpg"):
    im = Image.new("RGB", (320, 240), (120, 130, 140))
    exif = Image.Exif()
    for k, v in (exif_items or {}).items():
        exif[k] = v
    p = tmp_path / name
    kw = {"exif": exif.tobytes()}
    if xmp:
        kw["xmp"] = xmp.encode()
    im.save(p, "JPEG", **kw)
    return p


def test_camera_exif_no_signals(tmp_path):
    from PIL import ExifTags

    exif = Image.Exif()
    exif[0x010F] = "Google"
    exif[0x0110] = "Pixel 8"
    ifd = exif.get_ifd(ExifTags.IFD.Exif)
    ifd[0x9003] = "2026:03:14 14:22:05"
    p = tmp_path / "cam.jpg"
    firmware = [[min(255, 2 + (i * 7) % 23) for i in range(64)], [min(255, 3 + (i * 5) % 29) for i in range(64)]]  # not libjpeg tables
    Image.new("RGB", (320, 240), (100, 110, 120)).save(p, "JPEG", exif=exif.tobytes(), qtables=firmware)
    a = assess(p)
    assert a.verdict == NO_SYNTHETIC_SIGNALS
    assert a.camera == "Google Pixel 8"
    assert a.captured.startswith("2026-03-14 14:22")


def test_camera_exif_written_by_libjpeg_is_resaved(tmp_path):
    exif = Image.Exif()
    exif[0x010F], exif[0x0110], exif[0x0131] = "Google", "Pixel 8", "PhotoScape"
    p = tmp_path / "cam.jpg"
    Image.new("RGB", (320, 240), (100, 110, 120)).save(p, "JPEG", exif=exif.tobytes())
    a = assess(p)
    assert a.verdict == "EDITED" and "PhotoScape" in a.method and "re-saved" in a.method


def test_photoshop_is_edited(tmp_path):
    p = _jpeg_with(tmp_path, {0x0131: "Adobe Photoshop 25.0 (Windows)"})
    a = assess(p)
    assert a.verdict == EDITED
    assert "Photoshop" in a.method


XMP = """<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
<rdf:Description xmlns:Iptc4xmpExt="http://iptc.org/std/Iptc4xmpExt/2008-02-29/" xmlns:xmp="http://ns.adobe.com/xap/1.0/"
 Iptc4xmpExt:DigitalSourceType="http://cv.iptc.org/newscodes/digitalsourcetype/trainedAlgorithmicMedia"
 xmp:CreatorTool="Midjourney v6"/></rdf:RDF></x:xmpmeta>"""


def test_xmp_digital_source_type_and_midjourney(tmp_path):
    p = _jpeg_with(tmp_path, xmp=XMP)
    md = metadata.read(p)
    assert md.xmp["Iptc4xmpExt:DigitalSourceType"][0].endswith("trainedAlgorithmicMedia")
    a = assess(p)
    assert a.verdict == SYNTHETIC_DECLARED
    assert "Midjourney" in a.generator


def test_generator_fields_glob():
    hits = generators.match({"PNG:Software": "NovelAI", "PNG:Source": "Stable Diffusion XL C1E1DE52"})
    assert {h.id for h in hits} == {"novelai", "novelai-source"}


def test_serials_redacted(tmp_path):
    from PIL import ExifTags

    exif = Image.Exif()
    exif.get_ifd(ExifTags.IFD.Exif)[0xA431] = "SN123456"  # BodySerialNumber
    p = tmp_path / "s.jpg"
    Image.new("RGB", (64, 64)).save(p, "JPEG", exif=exif.tobytes())
    md = metadata.read(p)
    assert md.serials == {"BodySerialNumber": "SN123456"}
    assert md.summary()["BodySerialNumber"] == "present (redacted)"


def test_gps_parsed(tmp_path):
    from PIL import ExifTags

    exif = Image.Exif()
    gps = exif.get_ifd(ExifTags.IFD.GPSInfo)
    gps[1], gps[2] = "N", (10.0, 30.0, 0.0)
    gps[3], gps[4] = "E", (20.0, 15.0, 36.0)
    p = tmp_path / "g.jpg"
    Image.new("RGB", (64, 64)).save(p, "JPEG", exif=exif.tobytes())
    md = metadata.read(p)
    assert abs(md.lat - 10.5) < 1e-4 and abs(md.lon - 20.26) < 1e-4


def test_thumbnail_mismatch_flags_edit(tmp_path):
    """EXIF thumbnail showing a different picture than the main image."""
    import numpy as np

    def noise(seed, size):
        rng = np.random.default_rng(seed)
        small = rng.integers(0, 255, (8, 8, 3), dtype=np.uint8)
        return Image.fromarray(small).resize(size, Image.BICUBIC)

    md = metadata.Metadata()
    buf = io.BytesIO()
    noise(1, (160, 120)).save(buf, "JPEG")
    md.thumbnail = buf.getvalue()
    img = noise(2, (640, 480))
    p = tmp_path / "t.jpg"
    img.save(p)
    a = authenticity.assess(p, md, img)
    assert a.verdict == EDITED
    assert "thumbnail" in a.method
    same = metadata.Metadata(thumbnail=_jpeg_bytes(img.resize((160, 120))))
    assert authenticity.assess(p, same, img).verdict != EDITED


def _jpeg_bytes(im):
    buf = io.BytesIO()
    im.save(buf, "JPEG")
    return buf.getvalue()
