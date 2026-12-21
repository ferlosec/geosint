# geosint - Image Geolocation and Verification

[![CI](https://github.com/ferlosec/geosint/actions/workflows/ci.yml/badge.svg)](https://github.com/ferlosec/geosint/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.10%E2%80%933.13-blue)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

Where was it taken. When was it taken. What does the file say about itself.

Vision models give a first read of the photo. Every answer is then tested against map data, street-level photos, terrain, land cover, satellite imagery, solar position and weather records. Checks raise the answer, lower it or overturn it.

Places only. Never people.

<img src="docs/images/hero.png" alt="geosint: locate, capture time, provenance. The web console with an answer at city level" width="900">

## Analysis Methods

Input is one image: a file, an image URL or a web page URL. Analysis is based on the following methods:

1. **Clue Extraction**
   A local Ollama model (the default, no key) and every provider with a key (Gemini, Groq, Mistral, OpenRouter free models, OpenAI, Anthropic) give a first read at the same time: scene, ranked places, boxed clues. Each runs the fastest model that passed a short test on a random image; no model name is fixed. Answers are merged and each place shows how many models agree. Gemini searches the web for the first read and cites its sources. The models then read signs, scripts, infrastructure, landmarks, vegetation, shadows and weather in detail. GeoCLIP adds its most likely areas. RapidOCR reads the text on this machine. Faces are blurred before any model sees the image
2. **Country Scoring**
   Sign language and script, phone numbers, postcodes, plate bands, driving side, road lines, bollards and utility poles scored against Unicode CLDR, libphonenumber, libaddressinput, Wikidata and curated reference data
3. **Geocoding**
   Places the models name are geocoded with Nominatim and cross-checked with Photon, filtered by the country score. EXIF GPS is added as a possible place: a claim until the checks agree with it
4. **Region Search**
   Every mapped object of the clue features across the region around the first read. Camera points are scored by how many clue features they have in view and how rare each is in the region, then by land cover, terrain and horizon fit. The best points become possible places and get every check
5. **Map Feature Check**
   Overpass queries around every possible place for the features and names seen in the image, weighted by how rare each feature is. Names on signs are also looked up in Overture Maps places, brands in the Name Suggestion Index. Landmark names are matched in any language and word order. Where the map is thin, a missing feature is not counted
6. **Camera Position**
   Bearings from the clue boxes, distances from objects of known typical size or spacing, and the horizon line. Sight lines to named or generic features found on the map, with the skyline heading when it fits, solve where the camera stood and which way it faced, with an error radius. Every assumption is stated
7. **Photo Match**
   Street-level photos around every possible place from Wikimedia Commons, Panoramax and KartaView (and Mapillary with a token), ranked by image similarity and confirmed by matching keypoints
8. **Terrain and Land Check**
   Copernicus DEM relief, ESA WorldCover land cover, climate zone, water, snow against Sentinel-2 at the capture date, and the ridge line against the terrain horizon. A skyline scan fits the ridge line at points across the region and draws the best fits on the photo
9. **Sun Position Check**
   NOAA solar position against the shadow length and direction at the capture time. A sun band on the map shows every place where the sun stood that way; with a time from the analyst (`--when`, or the Sun and shadows view), places in night are ruled out
10. **Weather Check**
   Open-Meteo ERA5 hourly record against the sky, ground and precipitation in the image
11. **Claim Check**
   A claimed place and date checked against country cues, EXIF, map features, sun and weather

The rules behind every verdict are documented in [docs/method.md](docs/method.md). Model output is a hypothesis: it can name a country or a city with a percentage, and `FIXED` always needs checks that match.

## File checks (provenance and metadata)

`--real` runs these alone, with no model and no network:

- C2PA manifests: claim generator, actions, signer
- IPTC AI labels: DigitalSourceType in C2PA and XMP
- Generator signatures in PNG chunks, EXIF and XMP (AUTOMATIC1111, ComfyUI, InvokeAI, Fooocus, NovelAI and generator strings)
- XMP edit history and editor software
- EXIF thumbnail mismatch: the embedded thumbnail shows a different picture
- JPEG quantisation tables: encoder, quality, a re-save after capture
- JPEG grid alignment: a block grid off the image edge means the picture was cropped after compression
- Invisible watermark decoding: open DWT-DCT payloads only
- Platform traces: messenger and social media file names and markers

Pixel checks in the File tab of the web console. Each is a picture for the analyst's eye with what it can and cannot show. None gives a verdict or changes the file check:

- Error level analysis: the photo saved again as a JPEG, the difference made bright. A part saved at a different quality can stand out; edges, text and texture are bright in every photo.
- Noise: the grain measured block by block on smooth parts, blocks 2 times noisier or quieter than the whole marked. A pasted or retouched part can differ; sky, shadow, blur and phone processing change the grain too.
- Copy-move: patches that appear twice, grouped by their shift and joined by lines. Cloned parts can show; windows, tiles and fences match too.

geosint gives no verdict on manipulation inside the pixels. "No AI or edit marks" does not prove an image is real: metadata can be stripped or forged.

## Requirements

- Python 3.10 to 3.13 on Linux, macOS or Windows
- For locating new images, one vision model: a local [Ollama](https://ollama.com) with a vision model (the default, no key), or a key from Gemini, Groq, Mistral, OpenRouter, OpenAI or Anthropic. Two or more cross-check each other. Without any, the file, map and land checks still run
- Optional keys: see [Options](#options)

File checks (`--real`) need no model and no network.

## Installation

```
pipx install git+https://github.com/ferlosec/geosint
```

This installs GeoCLIP, open_clip, RapidOCR and duckdb with PyTorch (about 1 GB). Keys go in the environment or in `~/.config/geosint/config.toml`; see [docs/providers.md](docs/providers.md). Every source and its terms: [docs/data-sources.md](docs/data-sources.md).

Set keys in the environment (`GEMINI_API_KEY`, `GROQ_API_KEY`, `MISTRAL_API_KEY`, `OPENROUTER_API_KEY`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`), in `~/.config/geosint/config.toml`, or in the web console's Providers and keys panel. `--sensitive` keeps only providers whose terms say inputs are not used for training, and local models. See [docs/providers.md](docs/providers.md).

## Usage

```
usage: geosint [-h] [-i IMG] [--context TEXT] [--guess PLACE] [--when TIME] [--claim PLACE] [--date DATE]
               [--investigate] [--real] [--time] [--batch DIR] [--pick N] [--json] [-o FILE] [--out-dir DIR]
               [--providers LIST] [--api-key KEY] [--model NAME] [--sensitive] [--offline]
               [--timeout SECONDS] [--web] [--host ADDR] [--port PORT] [--plain] [-v] [--debug] [--open]
               [--update] [--version]
               [target]

geosint v0.1.0 - Image Geolocation and Verification

positional arguments:
  target             Image file, image URL or web page URL (starts the menu if omitted)

options:
  -h, --help         show this help message and exit

Analysis:
  -i, --image IMG    Image file, image URL or web page URL (same as the positional target)
  --context TEXT     What is known about the image (source, caption, claimed story). Passed to the models
                     and logged in the report
  --guess PLACE      Region or place to search first. Biases the search for possible places, never counted
                     as evidence
  --when TIME        When the photo was taken, if the file does not say: YYYY-MM-DD HH:MM, add +HH:MM for
                     the UTC offset. Draws the sun band
  --claim PLACE      Verify the image against a claimed location
  --date DATE        Claimed date or time for --claim: YYYY-MM-DD or YYYY-MM-DDTHH:MM, local time at the
                     claimed place
  --investigate      Investigate mode: the model also reads each quarter of the image for small details.
                     Slower
  --real             Authenticity check only: provenance, AI generation and editing traces. No model, no
                     network
  --time             Capture time check only: time window from shadow length and the capture date
  --batch DIR        Analyse all images in a folder, write per-image reports and a summary
  --pick N           Target is a web page: analyse image N of the page, or 'a' for all of them as a batch

Output:
  --json             Print the full result as JSON to stdout
  -o, --output FILE  Write a report: .html, .json, .geojson, .kml, .png for the evidence image, or .zip for
                     the handover pack. Can be used multiple times
  --out-dir DIR      Output folder for --batch (default: ./geosint-out)

Providers and Network:
  --providers LIST   Model providers to use, comma-separated: gemini, groq, mistral, openrouter, openai,
                     anthropic, ollama (default: a local ollama when it runs, plus every provider with a
                     key, at the same time)
  --api-key KEY      API key for this run, used by the first provider in --providers (default: gemini).
                     Overrides env and config, never stored
  --model NAME       Model for the first provider in --providers (default: gemini). Without it, the
                     provider's models are listed and tested and the fastest that passes runs
  --sensitive        Only providers whose terms say inputs are not used for training, and local models
  --offline          Use cached responses only, send no network requests
  --timeout SECONDS  Stop the analysis after this many seconds and report the checks that did not run
                     (default: no limit)

Web Console:
  --web              Start the web console and open it in the browser
  --host ADDR        Listen address (default: 127.0.0.1)
  --port PORT        Listen port (default: 8765)

Other:
  --plain            No colour, no animation
  -v, --verbose      Every signal, the full input path or URL
  --debug            Print how long each step took and, per local model call, num_ctx, num_predict, image
                     tokens, tokens generated and tokens per second
  --open             Open the result in the web console afterwards
  --update           Update reference data: generator signatures and the country knowledge base
  --version          show program's version number and exit

Examples:
  Geolocate an image
    geosint photo.jpg

  Geolocate an image from a URL and save an HTML report and the JSON result
    geosint https://example.org/photo.jpg -o report.html -o result.json

  Verify a claimed location and time
    geosint photo.jpg --claim "<city>, <CC>" --date <YYYY-MM-DDTHH:MM>

  Check a file for AI generation and editing traces only
    geosint photo.jpg --real

  Analyse all images in a folder
    geosint --batch ./case-0412

  Start the web console
    geosint --web
```

`geosint mcp` serves the tools to an AI agent; see [MCP Server and Agent Skill](#mcp-server-and-agent-skill).

`geosint doctor` checks that the machine is ready and prints one fix for each problem:

- Python and every package, with versions
- Local models: face detector, text reader, GeoCLIP weights, open_clip
- Ollama, and whether each installed vision model fits the GPU
- Each key, with one real call: the model list, then one model reads a random test image. The key is never shown
- Every data source, with one plain request. Overpass counts when any of its endpoints answers
- Cache and data folders writable

`--offline` skips keys and sources. `--json` prints the checks. Exit code 1 when a problem is found.

The benchmark is a subcommand: `geosint bench build`, `run`, `report` and `smoke`. See [docs/benchmark.md](docs/benchmark.md).

Running `geosint` without arguments opens the interactive menu.

<img src="docs/images/term-menu.png" alt="geosint menu" width="760">

## Interface

### Terminal

```
geosint <image>
```

<img src="docs/images/term-locate.png" alt="terminal result" width="900">

The steps update in place while it runs. Then: the RESULT panel (verdict, level, place, radius, Country / City / Street percentages, File check, Time, Checks), SUMMARY, LOCATION with Google Maps, OpenStreetMap and Street View links, HOW IT WAS FOUND, OTHER POSSIBLE PLACES and NOTES. Ctrl-C stops and prints the partial result.

### Web console

```
geosint --web
```

Opens on `127.0.0.1:8765`.

- **Answer card.** The place; the level, radius, percentage and, when the camera is fixed, its heading; one sentence on how it was found; matched checks and sources.
- **Map.** The answer pin and radius, numbered pins for the other possible places, a yellow line from the pin to each matched feature (red and dashed for a conflict) with a "C2 · name · distance" label. Map, Satellite, Terrain, 3D and Street layers. The camera and its field of view when fixed.
- **Photo.** A box per clue, each in its own colour with its ID (C1, C2 ...). Faces blurred. Hover a box, a row or a line and the others light up.
- **Views.** Answer, Possible area, Photo match, Skyline, Sun and shadows, Weather, Source agreement, Trace and File. A tab appears only when the result has data for it. 3D is a map layer. Photo match draws the best skyline fits on the photo. Trace shows each region search stage with its counts and time, and filters to change before searching again.
- **How it was found.** One row per clue with its outcome; a click shows every check behind it. Other possible places below, each with its own checks.
- **Cases.** The history icon or H.
- **Actions.** Ctrl+K: every action by name.
- **Keys and models.** The key icon or K: local model, GPU fit, keys, sensitive mode.
- **Keyboard shortcuts.** `?` lists them: N new analysis, E export, C copy summary, R rerun, L lines, A all clues, M, S, T, 3 and V map layers, F fullscreen, P large photo, 1 and 2 views, Esc closes.

<img src="docs/images/web-3d.png" alt="3D terrain around the answer" width="900">

<img src="docs/images/web-evidence.png" alt="one clue selected: its box, row and map line lit" width="900">

## Cases

Every analysis is saved as a case: ID, time, the file's SHA-256, a face-blurred thumbnail, the result, notes, notes per clue, pinned and rejected places, and an analyst log of every change with its time. The same photo analysed again updates its case. Cases are stored locally under the data folder (`GEOSINT_DATA_DIR` overrides), one directory each. Nothing is uploaded.

## Verdicts

The interface shows the plain label; the code stays beside it and in every export.

| Question | Code | Shown as | Meaning |
|---|---|---|---|
| Location | `FIXED` | Street level | Located to street level. The photo was taken within the radius shown. |
| Location | `NARROWED` (city) | City level | Located to this city. The radius is the area the checks cover. |
| Location | `NARROWED` (country) | Country level | Located to this country. No city passed the city level. |
| Location | `UNRESOLVED` | Not located | No place passed a level, or two places passed equally. |
| Location | `PLACE NOT FOUND` | Not located: no real place | The file says it is AI-made and nothing in it matches a real place. |
| File | `SYNTHETIC (declared)` | AI-made, the file says so | The file itself declares that an AI tool made it. |
| File | `EDITED` | Edited | The file was changed after capture. It may still show a real place. |
| File | `NO SYNTHETIC SIGNALS` | No AI or edit marks | Nothing in the file points to AI or editing. This does not prove it is real. |
| File | `UNDETERMINED` | Can't tell | The file has too little data to say anything. |
| Time | `TIME-CONSISTENT` | Time fits | The stated capture time fits the shadows. |
| Time | `TIME-INCONSISTENT` | Time does not fit | The stated capture time does not fit the shadows or the other dates in the file. |
| Time | `TIME-BOUND` | Possible time window | The shadows fit this time window on the stated date. |
| Claim | `CONSISTENT` | Claim fits | Two or more checks match the claimed place and time. None conflicts. |
| Claim | `INCONSISTENT` | Claim does not fit | At least one check conflicts with the claimed place or time. |
| Claim | `UNVERIFIABLE` | Claim can't be checked | Too few checks could run. |

Every check has one outcome: `MATCH` (supports the place), `NOT FOUND` (no record; not evidence against it), `CONFLICT` (contradicts it) or `CAN'T CHECK`. Details: [docs/verdicts.md](docs/verdicts.md).

## Options

- **Investigate mode.** `--investigate`, or `tiles = true` in the config: the model also reads each quarter of the image, so small text and distant signs are read. Slower: four more model calls per provider.
- **GeoCLIP.** On by default; `geoclip = false` in the config turns it off. GeoCLIP's most likely areas join the first read as possible places, with their share of its weight. It runs on this machine, on the CPU, beside the AI models. The first run downloads the CLIP ViT-L/14 image encoder from Hugging Face (about 1.7 GB). Measured on the test machine: 25 s to load, 11 to 13 s per image.
- **Reverse image search.** Every result carries Google Lens, Bing, Yandex and TinEye links to their upload pages, never the image itself, with a download of the face-blurred copy to upload. With `TINEYE_API_KEY`, geosint sends the face-blurred copy to the TinEye API before the first read and lists the copies found with the first date seen.
- **`MAPILLARY_TOKEN`.** Adds Mapillary to the street-level photo search and the Street layer.
- **Provider keys.** `GEMINI_API_KEY` (or `GOOGLE_API_KEY`), `GROQ_API_KEY`, `MISTRAL_API_KEY`, `OPENROUTER_API_KEY`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`. Each adds one model to the first read. Gemini also searches the web and cites its sources.
- **Sensitive mode.** `--sensitive`: only providers whose terms say inputs are not used for training, and local models.

Keys go in the environment, in `~/.config/geosint/config.toml`, or in the web console's Keys and models drawer. They are never printed or written to a report. See [docs/providers.md](docs/providers.md).

## Output

- `report.html`: one file, inline CSS, embedded map and sun diagram, no scripts, faces blurred
- `result.json`: every evidence row, every request (URL with secrets removed, status, cached or live), the levels, input hashes
- `report.geojson`, `report.kml`: possible places, radius circles, the answer area, the claimed place
- `evidence.png`: the photo with clue boxes beside the map at the answer, each found feature in its box's colour, the camera and its field of view when fixed
- `.zip` handover pack, one folder `<name>-geosint/` with:
  - `<name>.html`, `result.json`, `<name>.geojson`, `<name>.kml`
  - `<name>-boxes.jpg`: the photo with clue boxes, faces blurred
  - `<name>-evidence.png`
  - `summary.txt`: the plain summary, no image, no metadata
  - `case.json`: the case notes and log, when the analysis is a saved case
  - `SHA256SUMS`: a hash of every file, plus the original photo's hash. The original is not included
- Batch: per-image reports, `summary.html`, `summary.csv`

## Data Sources

| Source | Used for | Terms |
|---|---|---|
| File metadata: C2PA, IPTC, XMP, EXIF, PNG chunks, JPEG tables | File checks, GPS, heading, capture time | |
| [Ollama](https://ollama.com) (local), [Gemini](https://ai.google.dev) with Google Search, [Groq](https://groq.com), [Mistral](https://mistral.ai), [OpenRouter](https://openrouter.ai), [OpenAI](https://openai.com), [Anthropic](https://www.anthropic.com) | First read, clues, summary | Each provider's terms, [docs/providers.md](docs/providers.md) |
| [GeoCLIP](https://github.com/VicenteVivan/geo-clip) (local, on by default) | Most likely areas | MIT |
| [open_clip](https://github.com/mlfoundations/open_clip) ViT-B-32 (local) | Image similarity for photo match | MIT |
| [RapidOCR](https://github.com/RapidAI/RapidOCR) (local) | Text in the photo | Apache 2.0 |
| [YuNet](https://github.com/opencv/opencv_zoo) (local) | Finding faces to blur | MIT |
| Wikidata, Unicode CLDR, libphonenumber, libaddressinput, curated cues | Country scores | CC0, Unicode License v3, Apache 2.0 |
| [Nominatim](https://nominatim.openstreetmap.org), [Photon](https://photon.komoot.io) | Geocoding | [Nominatim policy](https://operations.osmfoundation.org/policies/nominatim/), ODbL |
| [Overpass API](https://overpass-api.de) and public mirrors | Map feature checks, map coverage | ODbL |
| [Overture Maps](https://docs.overturemaps.org) places | Names on signs | CDLA-Permissive-2.0 |
| [Name Suggestion Index](https://nsi.guide) | Brands and where they operate | BSD-3-Clause |
| [Wikidata](https://www.wikidata.org) | Named places, their type and photos | CC0 |
| [Wikimedia Commons](https://commons.wikimedia.org), [Panoramax](https://panoramax.fr), [KartaView](https://kartaview.org), [Mapillary](https://www.mapillary.com) (token) | Street-level and reference photos | Each photo under its own licence |
| [Copernicus DEM GLO-30](https://registry.opendata.aws/copernicus-dem/), [AWS Terrain Tiles](https://registry.opendata.aws/terrain-tiles/) | Relief, skyline horizon, 3D view | Copernicus terms; Mapzen attribution list |
| [ESA WorldCover](https://esa-worldcover.org) 2021 | Land cover | CC BY 4.0 |
| [Sentinel-2 L2A](https://registry.opendata.aws/sentinel-2-l2a-cogs/) via Earth Search | Snow at the capture date | Copernicus Sentinel data terms |
| NOAA solar position (computed locally) | Sun elevation and azimuth | |
| [Open-Meteo](https://open-meteo.com) ERA5 archive | Historical weather, time zone, climate zone | CC BY 4.0 |
| [TinEye API](https://services.tineye.com) (key) | Reverse image search | TinEye terms |
| [OpenStreetMap tiles](https://tile.openstreetmap.org), [Esri World Imagery and Topo](https://www.arcgis.com) | Maps | [Tile policy](https://operations.osmfoundation.org/policies/tiles/), Esri attribution |
| [Ollama registry](https://registry.ollama.ai) | Sizes of the models geosint can suggest | Ollama terms |

Responses are cached for 30 days. Each service's rate limit is kept. Limits and terms per source: [docs/data-sources.md](docs/data-sources.md).

## Privacy

- Faces of everyone in the photo are detected and blurred before the image goes to any model, provider or search, and in every report, export and view. No setting turns it off. Faces are counted, never compared or identified.
- The models are told to ignore people; clues about people are dropped.
- Camera body, lens and camera serial numbers and owner names are redacted from exports.
- The original photo is never put in the handover pack.
- With a local Ollama model and no keys, the image does not leave the machine. Hosted providers receive the face-blurred copy.
- Keys are never printed, logged, cached or written to a report.
- The web console listens on 127.0.0.1 unless `--host` says otherwise.

See [docs/ethics.md](docs/ethics.md).

## Limitations

- A model's first read is a hypothesis. Without an AI model there are no clues: GeoCLIP's areas and the GPS in the file are the only starting places, and the checks have little to test.
- Map checks find what is mapped. Thinly mapped areas give few matches; a feature missing from the map counts for nothing.
- Street level needs specific evidence: a named place, a matching photo or a tight cluster of rare features. Most photos end at city or country level.
- The skyline check needs a ridge line against the sky and fits rarely; it is not calibrated.
- Shadow length read by a model is rough; it can confirm a time but not contradict one.
- The level percentages are set by hand and not calibrated.
- geosint gives no verdict on manipulation inside the pixels: the three pixel checks are pictures for the eye, and repeated or smooth scenes give false marks. File checks read what the file says about itself; metadata can be stripped or forged.
- Public services rate-limit and fail. A failed source is named in the notes and its checks are `CAN'T CHECK`.

## MCP Server and Agent Skill

`geosint mcp` serves the analysis to an AI agent over the Model Context Protocol (stdio). Tools:

| Tool | What it returns |
|---|---|
| `locate` | The answer, coordinates ± radius, level, camera position when fixed, the deciding evidence rows, possible places |
| `investigate` | As `locate`, the model also reads each quarter of the image |
| `region_search` | The analysis with region search filters: stages with counts, points kept |
| `check_claim` | `CONSISTENT`, `INCONSISTENT` or `UNVERIFIABLE` for a stated place and date, with reasons |
| `capture_time` | The capture time, whether sun and weather agree, the sun band |
| `file_checks` | Provenance and metadata, by group. No model, no network |
| `report` | A report file of the last analysis: html, json, geojson, kml, png or zip |

Every analysis writes `evidence.png` and `result.json` to `<data folder>/mcp/<hash>/` and returns their paths as `evidence_file` and `result_file`. Faces are blurred before any model sees the image, as in every other mode. `--offline` uses the cache only. Add it to an MCP client that runs stdio servers:

```json
{"mcpServers": {"geosint": {"command": "geosint", "args": ["mcp"]}}}
```

For Claude Code: `claude mcp add geosint -- geosint mcp`.

`skills/geosint/` is an Agent Skill: `SKILL.md` and `scripts/geosint_brief.py`, which prints the same brief as the tools without the server. The skill tells the agent to state only what the tools returned and to cite the evidence file. Install it by copying the folder into the agent's skills folder; for Claude Code:

```
git clone https://github.com/ferlosec/geosint
cp -r geosint/skills/geosint ~/.claude/skills/
```

geosint must be installed and on PATH, in the Python the script runs with.

## Python API

```python
from geosint import Geosint

with Geosint() as g:
    r = g.locate("<photo.jpg>")
    print(r.verdict, r.level, r.place, r.lat, r.lon, r.radius_m)
    for e in r.evidence:
        print(e.result, e.clue, e.source, e.check)
```

See [docs/sdk.md](docs/sdk.md).

## Documentation

[Usage](docs/usage.md) · [Method](docs/method.md) · [Authenticity](docs/authenticity.md) · [Verdicts](docs/verdicts.md) · [Providers](docs/providers.md) · [Data sources](docs/data-sources.md) · [Knowledge base](docs/knowledge-base.md) · [Python API](docs/sdk.md) · [Benchmark](docs/benchmark.md) · [Ethics](docs/ethics.md) · [Test cases](docs/test-cases.md) · [FAQ](docs/faq.md) · [Roadmap](docs/roadmap.md) · [Doc audit](docs/doc-audit.md)

## Credits

OpenStreetMap contributors (ODbL). Nominatim, Photon and Overpass API operators. Overture Maps Foundation. Name Suggestion Index. Wikidata and Wikimedia Commons contributors. Panoramax, KartaView and Mapillary contributors. Copernicus DEM (DLR, Airbus) and Sentinel-2 (ESA, European Union). ESA WorldCover (Zanaga et al. 2022). Mapzen terrain tiles. Open-Meteo and Copernicus ERA5. Esri World Imagery and Topo. NOAA solar calculator. Unicode CLDR. Google libphonenumber and libaddressinput. Content Authenticity Initiative c2pa-python. GeoCLIP (Vivanco Cepeda et al. 2023). open_clip and LAION. RapidOCR. OpenCV YuNet. TinEye. Test images from Wikimedia Commons, listed in [docs/test-cases.md](docs/test-cases.md).

## License

MIT. See [LICENSE](LICENSE).

## Contact

ferlosec, [github.com/ferlosec](https://github.com/ferlosec)
