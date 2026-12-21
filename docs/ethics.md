# Ethics

geosint is OSINT for images: authenticity, location, capture time. It does not identify people.

## Scope

- **No face recognition.** Faces are detected only to blur them. No embedding, no matching, no comparison.
- **No identifying people.** The prompt tells models to ignore people. Clues about people are dropped after fusion. Clothing, uniforms and number plates of a specific vehicle are not looked up.
- **No tracking.** One image, one place. geosint does not link images of a person across sources.

## Faces

Faces are detected with YuNet (OpenCV Zoo, MIT) at full view and on 2x and 3x upscaled tiles, then blurred:

- before the image is sent to any model
- in `report.html` and the annotated image
- in the web console

The count of blurred faces is reported. Face boxes are not written to any export.

Limits: faces turned away, heavily occluded or only a few pixels wide can be missed. False positives (a car grille, a statue) are blurred too. The original file on disk is never modified.

## Personal data in metadata

Camera body, lens and camera serial numbers and owner names are flagged and redacted from all exports. EXIF GPS is used as a candidate and reported, because location is the subject of the tool.

## Use

Verify before you publish. A verdict is evidence for an analyst, not a conclusion. Read the evidence rows. Confirm independently before acting on a location, especially when people are in the picture.

Do not use geosint to locate a private person, their home or their routine.
