# Authenticity

`geosint IMG --real` reports what the file declares about its origin and which processing traces it carries. Pixels are not classified. Every detector that ran is listed with its result.

```
REAL       SYNTHETIC (declared)  Stability AI Stable Diffusion XL (sd_xl_base_1.0) | PNG parameters chunk, AUTOMATIC1111 WebUI / Forge

  AUTHENTICITY
     NONE      C2PA manifest                  c2pa-python        no manifest
     NONE      IPTC DigitalSourceType         C2PA, XMP          no AI source type
     DETECTED  Generator signatures           1 metadata fields  AUTOMATIC1111 WebUI / Forge (PNG:parameters)
     NONE      DWT-DCT watermark              dwtDct decoder     no known payload (SD 1.x, SDXL)
     SKIP      SynthID and proprietary marks  none available     no offline decoder exists
```

| Result | Meaning |
|---|---|
| `DETECTED` | The detector found what it looks for. |
| `NONE` | The detector ran and found nothing. |
| `SKIP` | The detector could not run. |
| `INFO` | Recorded, not judged. |

<img src="images/term-real.png" alt="geosint synthetic.png --real" width="900">

## Detectors

| Detector | Reads | DETECTED means |
|---|---|---|
| C2PA manifest | Active manifest via c2pa-python: claim generator, actions, `digitalSourceType`, signer, validation state | A manifest is present. Signer shown. |
| IPTC DigitalSourceType | C2PA assertions, `Iptc4xmpExt:DigitalSourceType` | `trainedAlgorithmicMedia`, `compositeWithTrainedAlgorithmicMedia`, `algorithmicMedia` or `compositeSynthetic` |
| Generator signatures | PNG text chunks, EXIF, XMP, IPTC | AUTOMATIC1111 / Forge `parameters`, ComfyUI `prompt` / `workflow`, InvokeAI, Fooocus, NovelAI, or a generator string (Midjourney, DALL·E, gpt-image, Firefly and others) |
| DWT-DCT watermark | Pixels, images ≥ 256 px | The SDXL reference pipeline 48-bit mark or the SD 1.x `StableDiffusionV1` mark decodes with ≥ 90 % bit agreement |
| SynthID and proprietary marks | | Always `SKIP`. No offline decoder exists. |
| Editor software | `Software`, `CreatorTool`, `softwareAgent`, `OriginatingProgram` | A known editor (Photoshop, GIMP, Lightroom, Affinity, Snapseed, Canva and others), or an EXIF `Software` value that names a program instead of camera firmware: whole words of four letters or more that are not the camera make or model, not firmware words and not a phone OS name (`[firmware]` in `generators.toml`) |
| C2PA edit actions | Manifest actions | `c2pa.edited`, `c2pa.cropped`, `c2pa.filtered`, `c2pa.color_adjustments` and similar |
| XMP edit history | `stEvt:action` | Any action other than `created` |
| EXIF thumbnail vs image | Embedded thumbnail | pHash distance > 12 bits: the thumbnail shows a different picture |
| JPEG encoder | Quantization tables | `INFO`: libjpeg quality when the tables are IJG-scaled, estimated quality otherwise, chroma subsampling, progressive |
| JPEG re-saved after capture | Quantization tables + EXIF | Camera EXIF present but the tables are generic libjpeg. Camera firmware writes its own tables; libjpeg tables mean a later re-save by software or a platform. Counts toward `EDITED`. |
| Crop after JPEG compression | 8x8 block grid in the pixels | An older JPEG block grid sits off the image edge: the picture was compressed, cropped, then saved again. The shift in pixels is reported. Blocking artefact grid method (Li, Yuan and Yu, Signal Processing 89(9), 2009). A heavier second save hides the older grid: `NONE` is not proof that nothing was cropped. Counts toward `EDITED`. |
| JPEG history | 8x8 block grid in the pixels | A JPEG block grid inside a PNG or other lossless file: converted from a JPEG. |
| Platform traces | File name, IPTC | Naming schemes and markers in `data/platforms.toml`: WhatsApp `IMG-YYYYMMDD-WA`, Telegram, Signal, Meta CDN names, screenshots, Facebook `FBMD` in IPTC SpecialInstructions |
| Camera metadata | EXIF | `INFO`: make, model, capture time |

Checkpoint names map to model families (`sd_xl_base_1.0` → Stability AI Stable Diffusion XL). Every pattern, payload, platform trace and family entry cites its source. `geosint --update` refreshes the files.

## Verdict

| Verdict | Rule |
|---|---|
| `SYNTHETIC (declared)` | C2PA, DigitalSourceType, a generator signature or a decoded watermark declares AI generation. Edit traces go to `Also`. |
| `EDITED` | Editor software or a program in EXIF `Software`, C2PA edit actions, XMP history, a mismatched thumbnail, a re-save after capture, or a crop after JPEG compression. The reason is stated. |
| `NO SYNTHETIC SIGNALS` | Camera make, model and a capture time present, nothing above. Not "authentic". |
| `UNDETERMINED` | No camera data. The result says what the file still shows: last JPEG quality and encoder, conversion from JPEG, platform traces. Normal for messenger and social media copies. |

Re-encoding and platform traces are listed, not counted toward the verdict: they show the file's path, not what it depicts.

## Pixel checks

Three views in the web console's File tab (settings: `data/pixels.toml`). Each runs on the photo's own pixels, blurs faces in the picture it shows and leaves face regions out of its numbers. Each shows what it can and cannot show beside the picture. None sets a verdict or changes the file check. Python: `geosint.report.forensics.ela`, `.noise`, `.copy_move`.

- **Error level analysis.** The image saved again at JPEG quality 90, the difference amplified. Areas that re-compress differently from their surroundings stand out. Edges, text and saturated colour are always bright; flat regions of a pasted object are the signal.
- **Noise.** The photo up to 2000 px, in 32 px blocks. Noise is measured with the Immerkær Laplacian kernel on the 60 % of pixels with the lowest gradient, so edges and texture count less; a block needs a quarter of its pixels measured, and clipped blocks (mean below 16 or above 239) are left out. Each block is compared with the median of the photo; 2 times noisier is red, 2 times quieter blue, fainter from 1.4 times. Sky, shadow, focus blur, compression and phone processing change the grain across every photo. On the three test photos 20 to 28 % of measured blocks stood out with nothing changed; a planted region with added grain stood out as a solid block.
- **Copy-move.** ORB keypoints (5000 at most, photo up to 1600 px), each matched to the nearest other point in the same photo: Hamming distance 40 or less, 0.8 of the next nearest, at least 24 px apart. Pairs are grouped by their shift in 6 px bins; a group of 12 or more is drawn, each in its own colour. Repeated things (windows, tiles, fences) match too; small, rotated or rescaled copies can be missed. On the three test photos no group was drawn; a 200 px patch copied 600 px across gave a group of over 50 points.

## Other metadata

GPS, camera, lens, focal length, heading and capture time feed the location and time engines. EXIF GPS is a claim until map, photo, sun or weather checks agree with it. Body, lens and camera serial numbers and owner names are flagged and redacted from every export. pHash and dHash of the image are recorded.

## Limits

- Metadata can be stripped or forged. A declaration is reported as what the file says. Signed C2PA shows the signer.
- The JPEG table test needs camera EXIF. A stripped re-encode shows only the encoder line.
- A re-encode is not a manipulation. Messengers re-encode everything.
