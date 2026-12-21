# Documentation audit

README.md and every file in docs/ checked against the code. One row per claim that was checked. "Fixed" means the doc now says what the code does.

| Claim | Doc | Code | Action |
|---|---|---|---|
| Web console: candidate pins, dashed lines to features that passed, Map, Satellite, 3D, Street; exports HTML, JSON, GeoJSON, KML | README.md:167 | web.py: yellow solid lines, red dashed for conflict; Terrain layer; evidence image and handover pack exports | Fixed |
| Authenticity verdict `LIKELY SYNTHETIC` | README.md:178, verdicts.md:15 | Defined in models.py, never set by provenance/authenticity.py | Removed from docs |
| Terminal output: candidates with score and radius, checks per candidate, clues | README.md:186 | tui.py: RESULT, SUMMARY, LOCATION, HOW IT WAS FOUND, OTHER POSSIBLE PLACES, NOTES | Fixed |
| Python API example prints `r.confidence`, uses `guess="Slovenia"` | README.md:230 | models.Result has no `confidence`; place names are not allowed in docs | Fixed: `r.level`, placeholders |
| SDK `providers=None`: every provider with a key, Ollama only when none has one | sdk.md:21 | clues/providers.py `configured()`: Ollama whenever it answers, plus every provider with a key | Fixed |
| SDK examples use a place name and real file names | sdk.md:7, 61, 67 | | Fixed: placeholders |
| Verdict labels "Match: exact spot", "Match: city", "Match: country only", "No match" | verdicts.md:9-13, 30; CHANGELOG.md:41 | strings.py VERDICT_LABEL: "Street level", "City level", "Country level", "Not located" | Fixed |
| r: feature spread, min 75 m; 30 m for GPS | verdicts.md:37 | engine.py: street level 25 m minimum spread, named place size + 150 m, 30 m GPS, 75 to 150 m otherwise; city level 75 m minimum | Fixed |
| `--real` sample: `MATCH Generator signatures 31 metadata fields` | authenticity.md:5-11 | Real output: `DETECTED`, `1 metadata fields`, AUTHENTICITY header | Fixed from a real run |
| Detector table header "MATCH means" | authenticity.md:25 | Detectors report DETECTED, NONE, SKIP, INFO | Fixed |
| Vision model list from `data/vision_models.toml` | data-sources.md:11 | File does not exist; hardware.py reads the Ollama library vision listing | Fixed |
| Reverse image search is links only, never uploads | data-sources.md:44 | verify/tineye.py sends the face-blurred copy with `TINEYE_API_KEY` | Fixed |
| Offline: a request not in the cache is reported as `SKIP` | data-sources.md:54 | net.py raises OfflineMiss; the check does not run and a note says so | Fixed |
| Overpass: 1 query per second per server | data-sources.md:23 | net.py RATE: 1 s for overpass-api.de and overpass.openstreetmap.fr only | Fixed |
| "An Overpass check says SKIP" | faq.md:21 | engine.py writes the note "The map check for location n could not run" | Fixed |
| Output and authenticity rows in the comparison table | faq.md:49, 53 | report/__init__.py: evidence image and pack; provenance/jpeg.py grid | Fixed |
| Roadmap lists Cases and camera resection as planned | roadmap.md:7-8 | cases.py and verify/camera.py exist | Removed from roadmap |
| `osm_features.toml` has 70 keys; forest 0.2 | knowledge-base.md:26, method.md:140 | 67 keys; forest 0.1 | Fixed |
| countries.json: 254 codes, 79 left, 171 right | knowledge-base.md:9 | 254 entries, 79 left, 171 right, 4 without a side | Confirmed |
| postcodes.json: 182 regions | knowledge-base.md:11 | 182 | Confirmed |
| Image sent: 1600 px, 1024 px for Ollama | method.md:33, providers.md:3 | clues/providers.py: 1600 px; Ollama gets the encoder's native size from clues/local.py | Fixed |
| Stricter second clue pass when fewer than 5 clues | method.md:53 | engine.py: hosted providers only | Fixed |
| Overpass name pattern example with a real brand; landmark example with a real person and place | method.md:142-143 | | Fixed: placeholders |
| GeoCLIP needs the `[vision]` extra | providers.md:108 | pyproject.toml installs it by default; it is on by default, `geoclip = false` turns it off | Fixed |
| Face detection: score 0.6, side 0.6 %, NMS 0.3, 2x and 3x tiles, 50 faces, strict 0.85 and 1.5 % | method.md:27-29, ethics.md:13 | faces.py constants | Confirmed |
| Level weights and thresholds | method.md:265-287 | levels.py constants | Confirmed |
| Up to 4 names per image; 8 possible places; 2 km merge | method.md:140, 134, 44 | overpass.MAX_NAMES 4, engine.MAX_CANDIDATES 8, ensemble.NEAR_M 2000 | Confirmed |
| Serial numbers and owner names redacted | README.md:211, ethics.md:25 | provenance/metadata.py redaction list | Confirmed |
| Cache 30 days, `GEOSINT_CACHE_DIR`, `GEOSINT_DATA_DIR` | faq.md:34 | config.py | Confirmed |
| Web console binds 127.0.0.1 | faq.md:37, usage.md:19 | cli.py `--host` default | Confirmed |
| open_clip ViT-B-32 | data-sources.md:13, method.md:129 | verify/landmark.py | Confirmed |
| RapidOCR whole image and four quarters | method.md:78 | clues/ocr.py | Confirmed |
| Views: Possible area, Photo match, Skyline, Sun and shadows, Weather, Source agreement, Trace, File | usage.md:32 | views.VIEW_LABEL | Confirmed |
| Menu items and footer keys | usage.md:130-137 | tui.MENU, tui.KEYS | Confirmed |
| Bench commands and options | benchmark.md:50-57 | bench/cli.py | Confirmed |
