# Changelog

## 0.1.0 (2026-12-22)

First public release.

Location
- First read from a local Ollama vision model (no key) and every provider with a key (Gemini with web search, Groq, Mistral, OpenRouter free models, OpenAI, Anthropic), all at once. Each provider's models are listed and tested on a random image; no model name is fixed. Answers are merged and each place shows how many models agree.
- GeoCLIP on by default, on the CPU; `geoclip = false` turns it off. RapidOCR reads text on the machine. `--investigate` reads each quarter of the image as well.
- Country scores from language and script, phone numbers, postcodes, plates, driving side, road lines, bollards and poles.
- Places geocoded with Nominatim and cross-checked with Photon. EXIF GPS is a claim until checks agree.
- Region search: every mapped object of the clue features around the first read; camera points scored by the features in view and their rarity, then land cover, terrain and horizon. The Trace view shows each stage and lets the analyst change the filters.
- Map checks on Overpass, Overture Maps places and the Name Suggestion Index, weighted by rarity. Where the map is thin, a missing feature is `CAN'T CHECK`.
- Named places looked up in Wikidata, kept when their type fits the photo, and compared with Commons photos of them.
- Street-level photo match from Wikimedia Commons, Panoramax, KartaView, and Mapillary with a token.
- Geometry in the photo: bearings from clue boxes, distances from objects of known size or spacing (`data/rulers.toml`), horizon roll and pitch. Sight lines to named or generic map features solve the camera position and heading, with an error radius. Every assumption is stated.
- Terrain, land cover, climate zone, water and snow checks. The skyline is fitted against the terrain horizon at the place and, in a scan, at points across the region; the best fits are drawn on the photo.
- Levels: Country, City and Street, each with a percentage. Verdicts `FIXED`, `NARROWED`, `UNRESOLVED`, `PLACE NOT FOUND`. Check outcomes `MATCH`, `NOT FOUND`, `CONFLICT`, `CAN'T CHECK`. The percentages are set by hand and not calibrated.

Time
- Every date in the file read and compared. Shadows tested against the sun position at the place; weather against the ERA5 record.
- Sun band: every place where the sun stood as the shadows show, drawn on the map. A time from the analyst (`--when`, or the Sun and shadows view) rules out places in night.

File
- `--real`: C2PA, IPTC AI labels, generator signatures, XMP history, EXIF thumbnail, JPEG tables and grid, open watermarks, platform traces. No model, no network.
- Pixel checks in the File tab: error levels, noise, copy-move. Pictures for the eye; none gives a verdict.

Claims
- `--claim` and `--date`: a stated place and time checked against country cues, EXIF, map, sun and weather. `CONSISTENT`, `INCONSISTENT` or `UNVERIFIABLE`.

Interface and output
- Web console on 127.0.0.1: answer card, map with Map, Satellite, Terrain, 3D and Street layers, photo with clue boxes, views per check, cases, command palette, keyboard shortcuts.
- Terminal: live steps, result panels, interactive menu. Batch over a folder.
- Reports: HTML (no scripts), JSON, GeoJSON, KML, evidence image, handover pack with SHA-256 list. Python API.
- `geosint mcp`: an MCP server with the tools locate, investigate, region_search, check_claim, capture_time, file_checks and report. Each answer carries its evidence image and result file.
- Agent Skill in `skills/geosint/`, with a script that prints the same brief as the MCP tools.
- `geosint doctor`: Python, packages, local models, Ollama and GPU fit, keys with one real call, every data source, cache and data folders. One fix per problem.
- `geosint bench`: dataset builder, runner and report. No result is published yet.

Privacy
- Faces detected and blurred before any model, provider or search sees the image, and in every output. No setting turns it off. Faces are counted, never compared or identified.
- Keys never printed, logged or written to a report. Camera serials and owner names redacted from exports. The original file never goes in the handover pack.
