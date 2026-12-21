# Benchmark

`geosint bench` measures how often geosint places a photo correctly, and how far off it is when it does not. Every accuracy number in this project comes from a run of this benchmark. No run, no number.

## Dataset

- **Source.** Wikimedia Commons Quality images with a camera position. The Commons search API returns them in random order. No image is stored in this repository.
- **Manifest.** `bench/manifest.csv` is the frozen dataset: one row per image with the Commons page, the thumbnail URL, the camera position, country, continent, area type, licence and author. `bench/manifest.meta.json` records when and how it was drawn.
- **Area type.** The share of built-up land in a square of ±500 m around the camera, from ESA WorldCover 10 m 2021 (class 50). 30 % or more is `urban`, 2 % or less is `landscape`, the rest is `suburban_rural`. The dataset is 40 % urban, 30 % suburban or rural, 30 % landscape.
- **Continent.** The country comes from the reverse geocoder at the camera position, the continent from Unicode CLDR (`data/continents.json`). Each area type is spread over six continents as evenly as Commons allows. When a continent runs short, the search is repeated around a random country of that continent.
- **Spacing.** Images closer than 1 km to one already drawn are skipped. At most 4 images per author.
- **Text.** Whether an image shows readable text is not known before the run. The report splits results by whether the model read any text.

The cut-offs and quotas are in `src/geosint/data/bench.toml`. They are definitions used by this benchmark.

The dataset has known limits. Commons Quality images are good photographs, often of notable places, and more of them come from Europe than from anywhere else. Some are interiors or close-ups that show little of the place. Results on this dataset do not carry over to phone snapshots or social media images.

## What the tool sees

Each image is downloaded as a 1280 px Commons thumbnail. Before the run, geosint removes every piece of metadata that states where or when the photo was taken or describes it: the GPS block, all dates, the description and comment fields, maker notes, IPTC, XMP and file comments. The pixel data is copied unchanged. The file is renamed to its benchmark ID, because Commons file names often name the place.

The image's own Commons file is excluded from the reference photos used for photo comparison, so an image can never be matched against itself.

`--with-exif` runs on the original files with their metadata. That measures the real-world case of a file that still carries its camera data.

## Systems

| System | What it is |
|---|---|
| `geosint` | The full pipeline. A point counts only for `FIXED` or `NARROWED`. Any other verdict is "no point". |
| `top` | The same run, taking its first possible place whatever the verdict. For comparison with systems that always answer. |
| `vlm` | One call to the first configured model: where was this photo taken, answer with coordinates. No checks. |
| `geoclip` | GeoCLIP's most likely area. |

## Scores

- **Within 1, 25, 200, 750 and 2500 km.** Share of all images whose reported point is within that distance of the camera position. An image with no point counts as a miss.
- **Median error.** Over the images with a point.
- **No point.** Share of images the system declined to place.
- **Calibration.** For each level percentage geosint shows, the report compares what was stated with what was right. Country: the place is in the right country. City: within 25 km. Street: within 1 km. The expected calibration error (ECE) is the mean gap between the two, weighted by the number of images per bin. The reliability table lists each bin.
- **Runtime** per image, and **tokens** in and out for model calls that were not served from the cache. A cost in USD is shown only when prices are set in `~/.config/geosint/config.toml`:

```toml
[bench.prices]
<provider> = [<USD per million input tokens>, <USD per million output tokens>]
```

## Commands

```
geosint bench build --size 200        draw a new dataset, write bench/manifest.csv
geosint bench run                     run every system on the manifest, write the report
geosint bench run --size 50           the first 50 images
geosint bench run --systems geosint,vlm --providers ollama
geosint bench run --with-exif         original files with metadata
geosint bench run --out DIR           resume a run in DIR
geosint bench report DIR              score a run folder again
```

A run writes one `<system>.jsonl` per system, `metrics.json` and `report.md` to `bench/runs/<date-time>/`. A stopped run continues where it ended when started again with the same `--out`. Every lookup and every model answer is cached, so a second run on the same images sends no request that was already answered.

## Results

No run has been published yet.
