# FAQ

**Does it need an API key?**
No for `--real`. Locating a new image needs one provider: a free-tier key from Gemini, Groq, Mistral or OpenRouter, a paid OpenAI or Anthropic key, or a local Ollama. Two or more give the cross-check "<n> of <m> models agree".

**Why did a model's confident guess end as UNRESOLVED?**
Model output is a hypothesis. A location resolves only when a data check passes at a candidate.

**NO SYNTHETIC SIGNALS. So it is real?**
No. It means camera metadata is present and nothing declares generation or editing. Metadata can be forged.

**UNDETERMINED on every image from a messenger.**
Messengers and most platforms strip metadata. Find the earliest copy.

**Can it detect SynthID or other invisible watermarks?**
Only DWT-DCT payloads published with open pipelines. SynthID has no offline decoder. Every report says so.

**Why does the radius differ between runs?**
It comes from OpenStreetMap features within the search radius. OSM changes. Cached runs are reproducible for 30 days.

**A note says the map check could not run.**
No Overpass endpoint answered in time, or all were rate limited. Run again later. A response with an error is never cached.

**The photo has an EXIF time. Why is there still a window?**
The verdict is the test of the EXIF time: `TIME-CONSISTENT` or `TIME-INCONSISTENT`. The window ("shadows fit") is listed beside it: the times on that date when the sun matches the shadows. The same elevation occurs in the morning and the afternoon, so it often has two parts. With EXIF `GPSImgDirection` and a shadow direction, only the part whose sun azimuth fits stays.

**EXIF GPS is there. Why is it "not confirmed by the photo"?**
GPS in a file is an edit away from anywhere. It counts as one source. It passes the city or street level only when checks on the image itself (map features, a matching photo, sun, weather) agree with it.

**Why did a cafe and a church not narrow the location?**
Every feature carries a specificity. 300 m around most town centres has both. Rare features (a cathedral, a named shop, a marketplace) narrow; common ones only rank.

**Where is my data?**
Cache: `~/.cache/geosint` (30 days). Downloads and uploads: the user data directory, by sha256. `GEOSINT_CACHE_DIR` and `GEOSINT_DATA_DIR` override.

**The web console is reachable from my network?**
Only with `--host 0.0.0.0`. The default is `127.0.0.1`.

**How does this compare to single-model geolocation tools?**
Single-model tools send the image to one model and print its answer: a place, coordinates, a confidence word and a map link. geosint takes that answer as one possible place among several and tests it.

| | Single-model guessers | geosint |
|---|---|---|
| Location source | One model's answer | Any number of models, merged, plus GeoCLIP, region search and EXIF GPS |
| Location test | None | Map features, named places, street-level photos, terrain, land cover, skyline, sun and weather per possible place |
| Camera | None | Position and heading from sight lines, with an error radius |
| Certainty | Model self-report | Country, City and Street levels with percentages, verdict rules in docs/verdicts.md, radius |
| Evidence | Model reasoning text | Rows: clue, source, check, outcome (MATCH, NOT FOUND, CONFLICT, CAN'T CHECK) |
| Country prior | Model | Knowledge base: languages, scripts, plates, phone and postcode formats, driving side |
| Authenticity | None | C2PA, IPTC, generator signatures, watermarks, edit traces, JPEG tables and grid, platform traces |
| Time | None | File dates compared; shadows tested against the sun; the sun band on the map |
| Claims | None | Place and date checked against map, sun, weather, EXIF |
| Faces | Sent to the model | Blurred before any model sees the image |
| Output | Text, JSON | Terminal, web console, HTML, JSON, GeoJSON, KML, evidence image, handover pack, batch, MCP server |

Both need a model to propose places. A single-model tool is faster to a first guess. geosint is built to say which guess survived the data.
