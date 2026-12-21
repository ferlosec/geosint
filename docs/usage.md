# Usage

## Install

```
pipx install git+https://github.com/ferlosec/geosint
```

Python 3.10 to 3.13. Linux, macOS, Windows. No API key is needed for `--real`.

GeoCLIP, open_clip, RapidOCR and duckdb are installed with it (PyTorch, about 1 GB). Ollama is the default model, no key needed. On first start in a terminal, and before an analysis when Ollama has no model that reads images or every installed one uses more than half the GPU memory, geosint checks the GPU and RAM and suggests a local vision model, with its download size and speed. It downloads only after a yes. Menu option 6 and the web key panel show the same, plus the optional keys and what each adds.

`geosint mcp` serves the tools (locate, investigate, region_search, check_claim, capture_time, file_checks, report) to an AI agent over the Model Context Protocol; see the README for the client setup and the Agent Skill.

`geosint doctor` checks the install and prints one fix per problem: Python, packages, local models, Ollama and GPU fit, each key with one real call on a random test image, every data source, and the cache and data folders. `--offline` skips keys and sources; `--json` prints the checks; exit code 1 on a problem.

## Web console

```
geosint --web
```

Starts on `127.0.0.1:8765` and opens the browser. `--host` and `--port` change the bind.

The map and the views are on the left, the answer on the right. Below 1280 px wide the answer moves under the map.

- **Top bar.** File chip (name, size, short SHA-256), the active models, the version, four icon buttons (Actions Ctrl+K, Cases H, Keys and models K, keyboard shortcuts `?`) and + New analysis (N). Nothing opens by itself: Keys and Cases are drawers, and one slim line above the answer says what works now when fewer than two models run.
- **Keys and models.** Sensitive mode, the local model with this machine's GPU and RAM and a download suggestion that asks before it downloads, one key field per hosted service with its sign-up link, and a table of every provider: cost, key state, the model in use, what it adds. Keys stay in the session unless "Save to the config file" is ticked (`~/.config/geosint/config.toml`, mode 0600). See [Providers](providers.md).
- **Empty state.** Drag and drop, browse, paste (Ctrl+V anywhere) or an image or page URL, then Analyse. Nothing else is asked. The right side lists recent photos: thumbnail, place, level, file and date. A photo analysed again updates its case.
- **Analysing.** The same layout as the result. The steps (Reading file, File check, Hiding faces, Models, First read, Clues, Text, Known places, Map checks, Photo match, Weather and terrain, Summary) each show a tick, a spinner or a dash, a line of detail and the time. A local model that loads says "Loading <model> into memory…" with the seconds. The photo appears once faces are hidden; clue boxes are drawn as they arrive ("Generating clue boxes…"); the first-read places and the possible area fill in on the map. Cancel stops the analysis.
- **Answer card.** Four lines: the place; the level (Street, City or Country level), the radius, the confidence and, when sight lines fix the camera, its heading; one sentence on how it was found; the count of matched checks and sources. When nothing passes: "Not located", the reason, and and a Set up a model button when no model could read the photo.
- **Then, top to bottom.** Summary with clue tags (click one to light up its box, line and row); location with copy and map links; three tiles (File check, Time, Checks), each opening its detail; How it was found, one row per clue with its outcome (`MATCH` green, `CONFLICT` red, `NOT FOUND` and can't check grey), a click shows every check behind it; Other possible places, collapsed; the case, notes, file check, time, reverse image search and technical log, collapsed. The export bar stays at the bottom.
- **Map.** A pin and radius for the answer, grey numbered pins for the other places. A yellow line runs from the pin to each matched feature (red and dashed for a conflict), with a label "C2 · name · distance"; labels never overlap, and the least important ones hide when space runs out. "All clues" shows every clue, "Lines" turns the lines off, "Possible area" shows the heat surface. One control bar: Map, Satellite, Terrain, 3D, Street, zoom, Fullscreen, Lines, All clues, Possible area. A camera fix draws the camera as a yellow point with its field of view; without one, a matched skyline adds the view cone.
- **Photo.** A box in each clue's own colour, C1 to C12 each different, with a solid ID tag outside the box; the box glows when its clue is picked. The report draws the same boxes and colours. Matched and conflicting clues only, unless "All clues"; clues about the whole image (sky, weather, shadows) are chips under it. Faces are hidden everywhere. Large (P) opens it full size with zoom and pan.
- **Linked highlighting.** Hover or click a clue anywhere (box, map line, row, summary tag) and the others light up.
- **Views.** A tab appears only when the result has data for it: Possible area (the probability surface and the share inside each place's radius), Photo match (the terrain horizon of the best skyline fits drawn on the photo; the photo beside each matched image, a swipe, and the matching points joined), Skyline (the photo's ridge line against the terrain horizon), Sun and shadows (the sun at the place against the shadow reading; the sun band with its share of the Earth, "Show on the map", and a time input when the file gives no time), Weather, Source agreement (places by sources, a click shows the evidence), Trace (each step with its time, the region search stages with their counts and editable filters, then each query and its answer), File (camera, software, platform traces, content credentials, all metadata, and for a photo the three pixel checks: error level analysis, noise and copy-move, each with what it can and cannot show and no verdict).
- **Workspace.** Every analysis is saved as a case (ID, time, SHA-256, a face-hidden thumbnail) under the data folder. In a case you can add, note or remove clues, pin or reject a place, write notes and rerun; each change goes to the case log. Cases (H) lists them and runs a batch.
- **Keys.** Ctrl+K all actions by name, `?` the list of shortcuts, Esc closes. Every control has a label for screen readers; motion stops when the system asks for reduced motion.
- **Export.** HTML report (the same answer, photo, evidence and views, printable), JSON, GeoJSON, KML, an evidence image, and a handover pack: a zip with all of them, the photo with faces hidden, the plain summary, the case notes and a SHA-256 list. The original photo is never in the pack.
- **Evidence image.** One PNG: the photo with its clue boxes, faces hidden, beside the map zoomed to the answer. Each feature found on the map is a dot in the colour of its box in the photo. The camera and its field of view when fixed. The caption: place, coordinates, level, radius, percentage, heading, version and the photo's SHA-256.

<img src="images/web-empty.png" alt="empty state" width="900">

<img src="images/web-analysing.png" alt="analysing: steps, clue boxes as they arrive" width="900">

<img src="images/web-result.png" alt="result: answer card, map with lines to matched features, photo with coloured clue boxes" width="900">

<img src="images/web-evidence.png" alt="one clue selected: its row, box, line and label lit" width="900">

<img src="images/web-map.png" alt="result on the street map" width="900">

<img src="images/web-3d.png" alt="3D terrain around the answer" width="900">

<img src="images/web-street.png" alt="the photo beside the nearest street-level photo" width="900">

<img src="images/web-photo.png" alt="the photo large, with zoom and pan" width="900">

<img src="images/web-view-possible-area.png" alt="possible area view" width="900">

<img src="images/web-view-sun-and-shadows.png" alt="sun and shadows view" width="900">

<img src="images/web-sun-band.png" alt="sun band on the map" width="900">

<img src="images/web-view-weather.png" alt="weather view" width="900">

<img src="images/web-view-source-agreement.png" alt="source agreement view" width="900">

<img src="images/web-view-trace.png" alt="investigation trace view" width="900">

<img src="images/web-view-file.png" alt="file analysis view" width="900">

<img src="images/web-pixels.png" alt="noise check over the photo" width="900">

<img src="images/web-palette.png" alt="command palette" width="900">

<img src="images/web-keys.png" alt="keyboard shortcuts" width="900">

<img src="images/web-cases.png" alt="cases drawer" width="900">

## Terminal

| Command | Does |
|---|---|
| `geosint` | Menu |
| `geosint IMG` | Locate, no prompts. The steps update in place while it runs; Ctrl-C stops and prints the partial result |
| `geosint -i IMG` | Same as the positional `IMG` |
| `geosint IMG --context TEXT` | Analyst context passed to the models and logged in the report |
| `geosint IMG --guess REGION` | Biases the geocoder. Never scores, never counts as evidence |
| `geosint IMG --claim PLACE --date DATE` | Checks a claimed place and time. `--date` takes `YYYY-MM-DD` or `YYYY-MM-DDTHH:MM`, local time at the claimed place |
| `geosint IMG --real` | Authenticity only. No network, no model |
| `geosint IMG --time` | Sun elevation from shadows solved against the capture date |
| `geosint IMG --json` | `result.json` to stdout |
| `geosint IMG -o report.html -o result.json` | Exports. `.html`, `.json`, `.geojson`, `.kml`, `.png` for the evidence image, or `.zip` for the handover pack |
| `geosint --batch DIR` | Every image in DIR. Per-image reports, `summary.html`, `summary.csv` |
| `geosint --providers gemini,groq` | Restrict model providers |
| `geosint IMG --sensitive` | Only providers whose terms say inputs are not used for training, and local models |
| `geosint IMG --api-key KEY` | Key for this run, used by the first provider in `--providers` (default gemini). Not stored |
| `geosint IMG --model NAME` | Model for the first provider in `--providers` (default gemini) |
| `geosint --offline` | Cache only. A check whose request is not in the cache can't be checked, never a silent match |
| `geosint IMG --timeout SECONDS` | Optional time limit for one analysis. Default: none, every check runs to the end. Checks still running at the limit are listed in the notes |
| `geosint IMG --debug` | Prints how long each step took, and for each local model call num_ctx, num_predict, image tokens, tokens generated and tokens per second |
| `geosint IMG --investigate` | The model also reads each quarter of the image for small details. Slower |
| `geosint --update` | Refresh generator signatures and knowledge base |
| `geosint --plain` | No colour, no animation |
| `geosint --web` | Web console |

`IMG` is a file path or an `http(s)` URL. Downloaded images are stored by sha256 under the data directory, and the case log (`sources.jsonl`) records the image URL and fetch time.

### Web page URLs

A URL that returns HTML is not stored. geosint reports `That's a web page, not an image.` and lists the images on the page: `og:image`, `twitter:image`, `<img>`, `<picture>`, `srcset` and lazy-load sources, resolved against the page URL. Icons, logos, trackers, SVG, GIF and duplicate files are dropped. There is no size limit. Each image is fetched once, so the list shows real format, dimensions and size.

```
geosint https://<site>/<page>
  That's a web page, not an image.
  <page title>
  [ 1] <width>x<height>  <size> KB  JPEG  <file name>  og:image
  [ 2] <width>x<height>  <size> KB  JPEG  <file name>  img
  Image (number, a for all):
```

Pick a number to analyse one image, or `a` to analyse all of them as a batch. Without a terminal, `--pick N` or `--pick a` makes the choice. The case log records the page as `source_page` and the image as `source_url`. The web console shows the same list as thumbnails, faces blurred.

Any other response that is not an image is refused: `Not an image (content-type: application/json)`.

### Menu

<img src="images/term-menu.png" alt="terminal menu" width="900">

```
                              __
    ___ ____ ___  ___ (●)__  / /_
   / _ `/ -_) _ \(_-</ / _ \/ __/
   \_, /\__/\___/___/_/_//_/\__/
  /___/  Image Geolocation and Verification  v0.1.0
         Benjamin Ferlauto

  [1] Locate an image
  [2] Verify a claimed place and date
  [3] Check authenticity
  [4] Estimate the capture time
  [5] Analyse a folder
  [6] Model providers and API keys
  [7] Update reference data
  [w] Web console    [e] Export    [v] Verdict guide    [h] Help    [q] Quit

geosint>
```

`[e] Export` joins the footer once there is a result to save.

In an interactive terminal the dot of the i blinks twice at startup. `--plain`, `NO_COLOR`, `GEOSINT_NO_ANIM=1` or output that is not a terminal turn the animation off; `--plain` and `NO_COLOR` also turn colour off.

[1] asks for the path only. A path or URL typed straight at the menu prompt runs [1]. Quotes are stripped; Windows paths are converted under WSL. A file that cannot be read prints an error and returns to the prompt.

[6] takes a key for the session and offers to save it to `config.toml`.

### Output

```
  loaded  street.jpg  JPEG  1600x1200  412 KB
          /home/analyst/cases/street.jpg
          sha256 4f1c...
```

Then, in the same order as the web console: the RESULT panel (verdict and level, place, radius, Country / City / Street percentages, File check, Time and Checks), SUMMARY, LOCATION with clickable Google Maps, OpenStreetMap and Street View links (OSC 8, where the terminal supports it), HOW IT WAS FOUND (top 6 signals, `+<n> more (-v)`), the "Can't check" line, OTHER POSSIBLE PLACES with bars, NOTES, and the footer `o open in web console · e export · v verbose`. `--plain` or `NO_COLOR` keeps the structure without colour; under 80 columns the bars are dropped. `-v` shows every signal. `--open`, or `o` in the menu, opens the result in the web console.

`report.html` is a single file: inline CSS, embedded images, map and sun diagram, no scripts. Faces blurred, serial numbers redacted.

`result.json` holds every evidence row, every request (URL with secrets removed, status, cached or live), links, the levels with their percentages, the AI summary and the input hashes.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Ran |
| 1 | Input error |
| 2 | Usage error |

`geosint doctor`: 0 when no check found a problem, 1 when one did. Warnings do not change the code.
