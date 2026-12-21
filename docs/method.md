# Method

geosint answers first and verifies after. Each AI model gives a first read of the photo: where it is and which visible things say so. Every place it names is then tested against map data, land cover, solar position and historical weather. Model output is a hypothesis. Checks raise it, lower it or overturn it. They never block an answer, and `FIXED` needs checks that match.

```
image ─► file check ─► faces ─► first read ─► clues, text ─► country ─► places ─► checks ─► levels ─► verdicts
         C2PA, IPTC,   detect,  one call      detail passes,  KB score   Nominatim,  Overpass,   country,   location, time,
         PNG, JPEG,    blur     per model     text reader                Photon,     land, sun,  city,      file check, claim
         watermarks                                                      Wikidata    weather     street
```

A check has one of four outcomes:

| Outcome | Meaning | Effect |
|---|---|---|
| `MATCH` | The source has what the photo shows, at this place. | Raises the place. |
| `NOT FOUND` | The source has no record of it here. Maps are incomplete, so this says nothing against the place. | None. |
| `CONFLICT` | The evidence contradicts the place: the named feature is somewhere else, the recorded weather is different, the sun cannot cast these shadows, the land cover is absent. | Lowers the place. |
| `CAN'T CHECK` | No source for this kind of clue, a missing date, or a service that did not answer. | None. |

## 1. Provenance

Runs first, needs no network. See [authenticity.md](authenticity.md).

## 2. Faces

YuNet face detection (OpenCV, ONNX), full view plus 2x and 3x tiles. A face needs a detector confidence of 0.6 and a side of at least 0.6% of the longer image side; overlapping detections are merged (non-maximum suppression at 0.3). Every face is blurred before the image goes to a model, the report or the web console. Faces are counted, never compared.

More than 50 faces, or more than one per 1% of the image area, is more likely texture than a crowd. The image is then read again without tiles, at confidence 0.85 and a minimum side of 1.5%, and that answer is kept.

## 3. Clues

Every provider with a key gets the same prompts and the same blurred JPEG (longest side 1600 px; a local Ollama model gets its image encoder's native size) and returns strict JSON. Providers run at the same time. Each runs the fastest model that passed a short test on a random image; no model name is fixed ([Providers](providers.md)).

### First read

One call per provider, with the photo (plus `--context` and `--guess` when given on the command line). The answer has:

- `interpretation`: what the scene shows, places and scenery, never people;
- `locations`: up to 5, ranked, each with country, region, city, landmark, latitude and longitude, a radius, a confidence from 0 to 100 and reasons;
- `named_places`: places the scene resembles;
- `clues`: type, a short label and a box in image pixels, for each of the nine categories or "none visible".

Every place is geocoded. Places within 2 km merge. A model backs a place when it named it or when its own position lies within its stated radius (2 to 25 km); the place shows "<n> of <m> models agree". Agreement raises the model score and the levels (sections 7 and 8); a place one model backs counts at most 0.5. Gemini answers with Google Search grounding and every page it cites is an evidence row. The web console shows the first read at once: the top place on a map, the clue boxes, and "First read · checking…".

### Detail passes

The prompt names nine categories and asks for at least one clue in each, or the category in `none_visible`: text, landmark, water, terrain, vegetation, land use, built structures, sky and season, road features. Each clue has its own box and confidence. Categories with neither are listed in the technical log.

Passes per provider, after the first read:

1. The whole image.
2. If a hosted model's answer has fewer than 5 clues and the scene is not indoor: once more with a stricter prompt. A local model is not asked twice: its GPU time goes to the image. The technical log records it and how many clues the second answer had.
3. Four quarter crops (2x2, 10% overlap) with a clues-only prompt, so small signs and details are readable. Boxes are mapped back to the whole image. Only in investigate mode: `--investigate`, or `tiles = true` in `config.toml`.

| Field | Content |
|---|---|
| `clues` | kind, label, sign text with language and script, bounding box, confidence, OSM feature keys, curated cue ids, and for nature clues: relief, water type, biome, season |
| `none_visible` | categories with nothing visible |
| `landmarks` | up to 3 named places the scene resembles, with the reason. Hypotheses, checked like any other suggestion |
| `sun` | shadows visible, sun elevation estimate and uncertainty, shadow direction in the image |
| `weather` | sky, ground, falling precipitation |
| `candidates` | up to 5 places with reason and confidence |

Fusion across providers:

- Text is normalised (NFC, whitespace) and folded for comparison. `<BrandName>`, `<Brand Name>` and `<BRAND NAME>` are one clue.
- Same kind and folded text: merged, providers listed, highest confidence kept.
- Same kind (not text) and boxes overlapping by 60% or more: one object seen in two passes, merged.
- Any clue whose label mentions a person is dropped.
- Language and script names are normalised to ISO codes (`Czech`, `čeština` and `cs-CZ` become `cs`; `latin` becomes `Latn`).
- Sun estimate: median across providers.

Model output is labelled `INFO` everywhere. It never sets a verdict.

### Text reader

RapidOCR reads the text on this machine: the whole image, then the same four quarters. A phrase needs a reader confidence of 0.6 and two letters or digits. Text is normalised (Unicode NFKC, single spaces). A read cut off at the inner edge of a quarter is dropped, the same text read twice is kept once, and words next to each other on one line are joined into one phrase with one box.

Text the model also read keeps the model's clue and gains the reader's box. Text only the reader found becomes a new text clue. Without the extra the step is skipped and the model's reading is used alone. Turn off with `ocr = false` in `config.toml`.

Clue IDs (C1, C2 ...) are given once per result and never reused.

## 4. Country

Clues that map to reference data produce a country score before any model guess is used. Mixture model per factor, strength s = weight × clue confidence:

```
m(c) = s · L(c) / ΣL + (1 − s) / N          N = 254 countries
score(c) ∝ Π m(c)
```

| Factor | Weight | Source |
|---|---|---|
| plate band country code | 0.95 | curated, cited |
| phone number valid for region | 0.90 | libphonenumber |
| language of sign text | 0.80 | Unicode CLDR |
| driving side | 0.70 | Wikidata P1622 |
| script | 0.50 | Unicode CLDR |
| postcode format | 0.25 | libaddressinput |
| curated cues: road lines, plates, bollards, poles | 0.2 to 0.8 per cue | curated, cited |

Language and script count only for text clues. Models tag their own descriptions of buildings and landmarks with the language they answer in, which says nothing about the place.

Latin, Ancient Greek, Church Slavonic, Sanskrit, Pali, Syriac and Coptic carry no country weight. A church inscription in Latin says nothing about the country.

## 5. Candidates

| Source | Handling |
|---|---|
| Model guesses | Geocoded with Nominatim and Photon. Within 2 km of each other: the geocoders agree. Further apart: Photon's place is checked too, at half the model's confidence. Nominatim finds nothing: Photon's place is used. Still nothing: the place name without its first component. |
| EXIF GPS | Reverse geocoded. A claim: file metadata can be edited. One source, never enough alone. |
| `--guess` | Sets the geocoder viewbox. Becomes a candidate only if nothing else exists. Never scored. |

| Named places the scene resembles | See below. Kept only when Wikidata has them with a type the photo shows. |
| GeoCLIP | Vivanco Cepeda et al. 2023, an image-to-location model. It runs in the first read, beside the AI models. Its top 100 points are grouped within 25 km; the up to 3 groups with 5 % or more of its weight become possible places, 2 km radius, with that percentage. Independent of the AI models: where both name the same area, the country and city levels count two sources. On by default; `geoclip = false` turns it off. It runs on the CPU; the first run downloads the CLIP ViT-L/14 image encoder from Hugging Face (about 1.7 GB). |

Countries, continents and seas are not candidates (Nominatim place rank 4 or lower, or type `country`, `continent`, `sea`, `ocean`), and neither is any area wider than 100 km. A 2 km search radius around the centroid of a country tests nothing.

### Named places

Each provider is asked whether the scene resembles a known named place, with up to 3 names and reasons. Landmark clues with a proper name are added. Each name is a hypothesis:

1. **Wikidata.** `wbsearchentities` in the language of the sign text and in English. An item is kept when one of its labels or aliases, in any language, matches the name on its distinctive part (similarity 0.8 or more after removing case, accents, punctuation and the words of the item's own type labels, such as "tower" or "church" in every language) and it has coordinates (P625).
2. **Type.** The item's instance-of (P31) and its superclasses (P279) are matched to the families in `data/type_families.toml` (sources cited there). The family must be one the photo's clue kinds can show: a body of water needs a water clue, a mountain a terrain clue. Wrong family: a `CONFLICT` row, "doesn't match". Not in Wikidata: "can't check".
3. **OpenStreetMap.** Nominatim search for the name within about 5 km of the Wikidata point. Found within 1 km: "mapped at that spot", with its tag and distance.
4. **Photos.** Up to 12 Wikimedia Commons photos that depict the item (P180), 12 geotagged within 500 m, and 12 each from Panoramax, KartaView and Mapillary (with a token) are compared with the input:
   - SIFT keypoints, Lowe ratio test 0.75, MAGSAC fundamental matrix. Panoramas and strips (aspect over 3:1) and matches on a thin band are rejected. 40 or more consistent points: a match. Unrelated photos gave 5 to 19 on test pairs.
   - open_clip ViT-B-32 image similarity. 0.70 or more: a match. Photos of the same building gave 0.72 to 0.81 on test pairs, other places 0.30 to 0.45.
   - A match is a `MATCH` row with the photo and its source linked. No close match among the photos is `NOT FOUND`; no photos at all is `CAN'T CHECK`. Neither says anything against the place.

A resolved place becomes a possible place at its Wikidata point, 500 m radius. A type match and a photo match each add as much map strength as one rare map feature. Thresholds are from test pairs and not yet calibrated.

A candidate is dropped when the top country scores ≥ 0.50 and the candidate's country scores < 0.01. Candidates within 2 km are merged. At most 8.

## 6. Checks

### Map (Overpass)

Clue feature keys map to OSM tag filters (`data/osm_features.toml`, 67 keys). Up to 4 names per image are searched:

- **Brands and sign text** become case-insensitive `name`, `brand` and `operator` regexes, tolerant of spaces and punctuation between words (`<Word>[ .'’-]?<Word>`).
- **Landmark names** are reduced to their distinctive words, cut to tolerate inflection, and matched against every name tag (`name`, `name:*`, `alt_name`, `old_name`, `official_name`, `short_name`, `int_name`). Word order and language do not matter: `Statue of <Given> <Family>` gives the stems of `<given>` and `<family>` and matches a name tag in another language that holds both words in any order and inflection.
- **Circular matches are not counted.** A candidate geocoded from a name finds that name by construction. The row is shown as `INFO` and adds nothing to the map strength.

One query per candidate. Radius: 300 m around EXIF GPS, otherwise half the geocoded extent clamped to 300 to 2000 m. Each feature: `MATCH` with the nearest named match and distance, or `NOT FOUND`. A feature that is not on the map is not evidence against the place: map data is incomplete everywhere.

A clue that shows a named place is matched only by that place: a map feature with its name, or within 100 m of its recorded position. Another feature of the same type nearby is `NOT FOUND`, noted as "nearby <type>, not <name>".

Every feature has a specificity, 0 to 1: how few places have it. Cathedral 0.9, marketplace 0.7, church 0.4, cafe 0.3, square 0.2, forest 0.1, bollard 0.1. Sign names 1.0. Unlisted keys 0.5. A match on a rare feature narrows more than a match on a common one: 300 m around almost any town centre has a cafe.

Generic features (specificity 0.3 or less: squares, parks, forests, bollards, cafes) are found almost anywhere. Together they add at most 0.3, and only next to a specific feature. Generic matches alone give strength 0: they never lift a candidate.

```
specific = Σ specificity of features found above 0.3
generic  = min(0.3, Σ specificity of features found at 0.3 or less)
strength = specific + generic   if specific > 0, else 0
map term = strength / strength if every feature checked were found
```

Sign text is normalised before it is queried or shown. A dropped space is restored after three or more lower-case letters ("<Abcdef><Ghijk>" becomes "<Abcdef> <Ghijk>"); shorter lower-case prefixes and single inner capitals stay as written. The Overpass pattern tolerates spaces, dots, apostrophes and hyphens between words.

Anchor and spread: among matches of the rarest feature, the point minimising the largest distance to the nearest match of every other feature. That largest distance is the spread.

Overpass error pages served with HTTP 200 are detected and never cached as "nothing found". The main instance is retried, then public mirrors.

### Land cover, climate, terrain, water

Checks that need no text, for the first three possible places. Sources and thresholds: `data/nature.toml`. Thresholds are not yet calibrated.

| Check | Clue | Source | MATCH | CONFLICT |
|---|---|---|---|---|
| Land cover | a word in a clue label that names a land cover class (trees, fields, water, snow ...) | ESA WorldCover 10 m 2021 (CC BY 4.0), read by HTTP range from the public cloud-optimised GeoTIFFs | the class covers 2 % or more within 2 km | trees, fields, built-up, water or mangroves missing within 2 km. Classes that can be too small for a 10 m map, or seasonal (snow), are "can't check" |
| Climate | the biome the model reads from the vegetation | Köppen-Geiger class computed from 1991-2020 ERA5 monthly means (Open-Meteo archive), rules of Peel et al. 2007 | class compatible with the biome | class not compatible |
| Terrain | relief: mountains, hills, flat, valley | AWS Terrain Tiles elevation; relief classes after Meybeck et al. 2001 | mountains: 500 m height difference within 15 km; hills: 50 m within 5 km; flat: under 30 m within 2 km | mountains under 150 m; flat over 150 m |
| Water | water type: sea, lake, river, canal, pond, reservoir, wetland, salt | OpenStreetMap tags (Key:water, Key:waterway, natural=coastline) | mapped within 3 km (sea 10 km) | never: none mapped there is `NOT FOUND` |

Each matching check adds 0.08 to the city level (at most 0.25). Each conflict halves the city and street levels.

### Sun (NOAA)

NOAA solar position (Meeus), better than 0.1° for 1800 to 2100, refraction corrected.

- **Capture time:** EXIF `DateTimeOriginal` with `OffsetTimeOriginal` when present. Otherwise the UTC offset in force on that date in the IANA zone Open-Meteo returns for the candidate (DST aware). Failing that, longitude / 15 (noted).
- **Elevation:** computed elevation within max(8°, model uncertainty) of the shadow estimate and above the horizon: MATCH.
- **Azimuth:** EXIF `GPSImgDirection` gives the camera heading. Shadows falling left put the sun at heading + 90°, right at heading − 90°, toward the camera at the heading, away at heading + 180°. Computed azimuth within 60°: MATCH. A CONFLICT here fails the sun check.
- **Night:** clear sky, no shadows, sun below −6°: CONFLICT.

### Sun band

When the photo shows shadows and the time is known, every place on Earth where the sun stood that way (settings: `data/sunband.toml`). The time is the file's; when the file gives none, the analyst's (`--when "YYYY-MM-DD HH:MM[+HH:MM]"`, or the time input in the Sun and shadows view). A file's time is never replaced.

- **Grid.** 1° cells. At each, the NOAA solar elevation and azimuth at that moment.
- **Sun up.** Shadows mean the sun was above the horizon. Drawn grey. Decisive: with a time from the analyst, a possible place in night is a `CONFLICT` ("the sun was below the horizon here"). With the file's time, the per-place sun check above already tests this.
- **Elevation range.** The model's shadow reading, ± max(8°, its uncertainty). Drawn yellow. Shown, not counted, for the reason in the elevation rule above.
- **Azimuth.** With a camera heading in the file and a shadow direction, the sun azimuth ± 60° narrows the yellow band.
- **Unknown UTC offset.** Each offset from −12 to +14 hours is tried, and keeps only the longitudes within 30° of 15 x its offset, where its time zone can lie. Near local noon this leaves the sun up almost everywhere; only the elevation range narrows it.

An `INFO` row gives the time, its source and the share of the Earth in each part. The map shows the band when no place is located, or after "Show on the map" in the Sun and shadows view, at world zoom. The band is in `result.json` as `sun_band`, rectangles `[south, west, north, east]`.

### Weather (Open-Meteo, ERA5)

Hourly archive, ±1 h around capture. Recorded conditions are described from the data only: sky from cloud cover (clear < 25 %, partly cloudy < 62.5 %, mostly cloudy < 87.5 %, overcast), precipitation in mm, temperature, snow depth.

| Image shows | CONFLICT when the record shows |
|---|---|
| clear sky | mean cloud cover > 85 % |
| overcast | mean cloud cover < 15 % |
| snow on the ground | no snow depth and > 8 °C |
| dry ground | > 2 mm precipitation |
| wet ground | no precipitation in the prior 6 h and > 0 °C |
| falling precipitation | 0 mm |

Dates within the last 5 days are skipped (archive lag).

### References (Wikimedia Commons)

For a FIXED or NARROWED result: geotagged Commons photos within the radius (150 to 1000 m), nearest first. For comparison by eye. `INFO`, not scored.

### Overture Maps places

Names read in the photo are looked up among Overture Maps places within the search radius (newest release, read with duckdb from the public GeoParquet files; only the row groups inside the area are read). A name or brand that matches (similarity 0.8 or more) is a `MATCH` row with the place, its category and distance. A name Overture has and OpenStreetMap lacks counts like a named map feature. No match is `NOT FOUND`.

### Brands

Every clue's text and label is looked up in the Name Suggestion Index (brands and operators). Each listing has a location set; country codes, ISO 3166-2 areas, NSI areas and UN M49 regions are resolved to countries with Unicode CLDR territory containment. At each place: the brand operates in the place's country, `MATCH`; NSI lists it only in other countries, or excludes the country, `CONFLICT`; a listing without a country limit, `NOT FOUND`. A match adds 0.5 to the country level, a conflict halves it.

### Street-level photos

Around every place that no photo of a named place already matched: up to 12 photos each from Wikimedia Commons, Panoramax and KartaView, and Mapillary with a token, over a grid of up to 3 x 3 points that covers the search radius. All thumbnails are ranked by open_clip similarity; the 12 most similar get the keypoint check of the named-place photos. A match is a `MATCH` row with the photo; none is `NOT FOUND`; no photos is `CAN'T CHECK`. A source that fails is named in the notes.

### Snow (Sentinel-2)

A clue with a snow word (`data/nature.toml`) is checked against the Sentinel-2 L2A scene classification within 3 days of the capture date, found with the Earth Search STAC API, read 500 m around the place. Snow on 5 % or more of the clear pixels: `MATCH`. At least 60 % clear and no snow: `CONFLICT`. Too cloudy in every scene: `CAN'T CHECK`.

### Skyline

When a clue reports hills or mountains, the ridge line in the photo (the first row in each column that differs from the sky tone) is compared with the horizon at the place: the highest elevation angle per half degree of azimuth out to 40 km from AWS Terrain Tiles, with Earth curvature and refraction 0.13. Pearson correlation over every heading, field of view (from the EXIF 35 mm focal length, or 40, 55, 70 and 85 degrees) and camera roll of -1, 0 and +1 degree: a hand-held photo is rarely level, and a roll tilts the ridge line. Correlation 0.90 or more, 0.10 above the best fit at any other heading: `MATCH`, 0.5 on the city level. After a match, the same fit runs from 81 positions on a 9 x 9 grid over the place's radius (600 m to 4 km). When a position fits better than the place itself, the row names it with a radius that holds every position within 0.01 of the best correlation; with no sight-line fix, the map draws the camera there. The pin does not move: the terrain grid is 76 m. Anything else is `NOT FOUND`, never a conflict. On 49 local benchmark photos the fit was strong at the true place once and at a wrong place never; not yet useful, not calibrated.

### Skyline scan

When a clue reports hills or mountains and the photo has a ridge line, the same fit runs across the region search's region (settings: `[skyline]` in `data/search.toml`): points 500 m apart within 10 km, terrain read 30 km out from each, at most 9 x 9 elevation tiles. A first pass uses the ridge line thinned to 96 columns, no roll; the 25 best points are fitted again in full with roll. Fits closer than 1 km are one; the best 3 are kept as `INFO` rows with their point, heading and correlation. The best becomes a possible place, found by "skyline scan", only when it is a strong fit and beats the next by 0.03 or more. The scan stops at 120 s or on cancel and keeps what it has.

The terrain horizon of the best fits (at a possible place or from the scan, 3 at most) is drawn on the photo in the Photo match view and in the evidence image, each with its correlation. The camera tilt is unknown, so each line sits at the photo skyline's mean height: only its shape counts. On the local skyline photo with a GPS position, a scan over 6 km took 10 s for 441 points; the best three fits were 3 to 7 km from the true point with correlations within 0.02 of each other, so none became a possible place.

### Region search

Checking a named place only works when a model names the right one. The region search finds places instead. It runs once per analysis, before the checks, when the clues map to OpenStreetMap features. Settings: `data/search.toml`.

1. **Region.** A circle around the best possible place: its radius, at least 10 km, clamped to 2 to 25 km. The analyst can set the centre and radius.
2. **Objects.** One Overpass query for every mapped object of every clue feature in the region, up to 20000.
3. **Rarity.** A feature found n times in a region of radius R has bits = -log2(n × view² / R²), with view 300 m, capped at 8 bits. A feature mapped once in the region is rare; one mapped every few hundred metres is not.
4. **Points.** Camera points at the objects, rarest features first, up to 4000.
5. **Score.** Each point scores the bits of every clue feature with an object within 300 m.
6. **Filter.** A point needs at least half of the clue features in view. Points within 500 m merge, the best kept.
7. **Detail.** The 10 best points get the land cover, climate, terrain and water checks (1 bit per `MATCH`, minus 1 per `CONFLICT`) and, when the photo has a ridge line, the horizon fit (3 bits times the correlation).
8. **Keep.** The best 3 that are not within 500 m of a possible place already become possible places, named by reverse geocoding, with a 300 m radius. The normal checks then run on them like on any other place. An `INFO` row per point lists its bits and the features in view with their distances.

Budgets: 180 s, 40 requests, the object and point caps above. A stage that hits a budget, or a cancel, ends the search with what it has, and the Trace view says which budget. Every stage records how many items went in and out and its time. In the Trace view the analyst can change the centre, radius, view distance, the share of clues in view, the number kept and the features used, then search again; the change goes to the case log.

### Measuring the photo

From each clue box (settings: `data/geometry.toml`, rulers: `data/rulers.toml`):

- **Bearing.** The box centre's horizontal offset from the image centre is an angle from the camera's heading, through a rectilinear lens with the field of view from the EXIF 35 mm focal length. Without one, the camera fit tries 35 to 90 degrees in 5 degree steps, and distances use 60 degrees, stated as assumed.
- **Distance from a ruler.** A clue whose label names an object of known typical size (a door, a storey, a car) gives a distance from the box's angular height. Two or more clues of a kind with a known typical spacing (street lights, utility poles) give one from the angular gap between neighbours. Each ruler has a source and an uncertainty; without a focal length the uncertainty grows by 25 %. Every distance says what it assumed. People are never rulers.
- **Horizon line.** A straight line through the photo's skyline gives the camera roll and, taking the far skyline as eye level, its pitch. An `INFO` row states both and the assumption.

### Camera position

Every feature found on the map and boxed in the photo is a sight line at its bearing; a ruler adds its distance. A named feature (a name read in the photo, in OpenStreetMap or Overture Maps) has one position. A generic feature (a lamp, a pole, a bench) has every instance the map check found: at each trial position and heading, the instance that fits the line best is taken. Three lines fix the camera when one is named; four when all are generic; one fewer when the skyline gave a heading, which then counts as a line with 5 degrees of uncertainty. Points closer than 15 m are one feature; the lines must span 8 degrees of the view.

The fit searches a grid over the place's radius (61 x 61 with named features only; 41 x 41 and headings in 2 degree steps when instances must be chosen, the 25 nearest per line), then a finer grid around the best point. The angle errors, weighted by box width (at least 0.75 degrees per line), and the ruler distance errors give a chi-square. The error radius holds every position within chi-square + 4 of the best, under any field of view tried: an unknown lens widens it. A fit with an angle error above 4 degrees is no fix. With generic features, an error radius over 250 m means other instances fit as well: no fix.

A fix is a `MATCH` row "camera at lat, lon ±r m, facing h°" that lists every assumption; the pin moves to the camera and the radius shrinks when it is tighter than the place's own. The map draws the camera and its field of view.

The region search uses the same bearings: at its 10 best points, the objects in view are tested against the bearings the photo shows them at, and ruler distances against the real ones; a fit adds up to 4 bits.

### Map coverage

A feature that is not on the map counts for nothing either way. Where OpenStreetMap maps fewer than 250 objects per km² within 500 m of the place, such a row is `CAN'T CHECK` with the count: a thin map cannot show absence.

### Terrain

Relief at each place comes from Copernicus DEM GLO-30 (30 m), and from AWS Terrain Tiles where Copernicus has no tile.

### Reverse image search

With `TINEYE_API_KEY`, the face-blurred copy is searched on TinEye before the first read. The row lists the copies found and the first date one was seen online, with its page. Without the key, the result offers reverse search links only.

## 7. Score

```
score = 0.30 country + 0.20 model + 0.35 map + 0.10 sun + 0.05 weather
```

| Term | Value |
|---|---|
| country | candidate country score / top score; 0.5 without country cues |
| model | backing models' confidence / the rank each gave, summed over the models that answered and divided by their number; at most 0.5 with one backer; 0.5 for EXIF GPS |
| map | specificity sum of the features found, full at 2.0. Features that are not on the map do not lower it |
| sun, weather | MATCH 1, CONFLICT 0, not run 0.5 |

The score ranks candidates. Verdicts follow the rules below, not the score.

## 8. Location verdicts

The result is judged at three levels: country, city, street (`levels.py`). Each level collects the signals that point at the best possible place and the places that agree with it (same city, or within 2 km), and turns them into a percentage with a noisy-OR: p = 1 − ∏(1 − w).

| Signal | Weight | Level |
|---|---|---|
| clues fit the country (knowledge base share) | 0.8 × share | country |
| an AI model suggests a place there | 0.7 × its stated confidence (country), 0.5 × (city) | country, city |
| EXIF GPS there | 0.45 | country, city |
| named place of the right type, in Wikidata | 0.4; 0.15 when 5 or more photos of it were compared and none looks like the input | country, city |
| Commons photo of the place matches | 0.6 | city, street |
| map features with strength ≥ 0.7 | 0.5 | city |
| a confirmed named place | 0.75 | street |
| 3+ map features within 100 m, strength ≥ 2.0 | 0.6 | street |
| a name seen in the photo is mapped there | 0.35 | street |
| sun, weather agree | 0.1 each | city |
| land cover, climate, terrain, water agree | 0.08 each, at most 0.25 | city |

Each AI model counts once per level, with the highest confidence it stated for a place there. Models that agree raise the level. A place only one model backs counts at most 50 %. The street level counts data checks only. Map features that are the named place itself add nothing to it: a place cannot confirm itself.

An answer the size of a region ("<region>, <country>") with no position counts for the country level only. Nothing on a map can be checked for it, and it names no city.

A deeper level lifts the ones above it. Each check that contradicts the place (sun, shadow direction, weather, time zone, land cover, climate, terrain, a confirmed named place elsewhere) halves the city and street levels. A rival place more than 2 km away, in another city, with at least 80 % of the map strength halves them too. `NOT FOUND` and `CAN'T CHECK` change nothing.

A level passes at 50 % (country), 60 % (city), 70 % (street). A level cannot pass when the one above it does not. Checks raise, lower or overturn a first read. They never block one. One AI model alone does not pass a level: a second model, the clues or a check must agree.

**Named places.** A named place is confirmed when it has the right type and one more independent signal: a matching photo, a name seen in the photo mapped there, or map features other than the place itself with strength ≥ 2.0. The pin then moves to the place itself. The radius becomes half its mapped size plus a viewing distance of 150 m. A possible place inside 500 m of a confirmed place is the same place and is merged into it. At possible places elsewhere, a confirmed named place is a `CONFLICT`. An unconfirmed one says nothing about them.

| Verdict | Rule |
|---|---|
| `FIXED ±r` | Street level passes. r = a confirmed named place's size plus viewing distance, or the map feature spread (min 25 m), 30 m for confirmed GPS, else up to 150 m. |
| `NARROWED ±r` to city | City level passes. r = spread of 2+ map features (min 75 m), else the search radius. |
| `NARROWED` to country | Only the country level passes. No pin. |
| `UNRESOLVED` | Nothing passes, or the checks fit two places equally well. |
| `PLACE NOT FOUND` | The file declares full AI generation and nothing matches anywhere. |

EXIF GPS is a claim. It counts as one source and can never pass a level alone.

Each level is shown as a percentage: Country <n>% · City <n>% · Street <n>%. The weights and thresholds are set by hand and are **not yet calibrated**: the confidence carries a tooltip that says so. The benchmark will fit them.

Fit: each possible place's score shown as 0 to 100 %. It ranks the places. It is not the chance that the place is right.

## 9. Time

The model estimates the sun elevation from shadow length, with an uncertainty (floor 8°). With an EXIF camera heading, the shadow direction in the image gives an expected sun azimuth (±60°).

### Dates in the file

Every date the file carries is read: EXIF `DateTimeOriginal`, `DateTimeDigitized` and `DateTime` with their `OffsetTime*` fields, the EXIF GPS clock (always UTC), XMP (`exif:DateTimeOriginal`, `photoshop:DateCreated`, `xmp:CreateDate`, `xmp:ModifyDate`, `xmp:MetadataDate`), IPTC `DateCreated` and `TimeCreated`, and capture timestamps in file names (`data/filename_dates.toml`). The capture time is the first of: taken, digitised, file name, GPS clock.

The dates are checked against each other. Each check is `MATCH`, `CONFLICT` or `INFO`:

- Two "taken" dates more than 2 minutes apart: `CONFLICT`.
- Digitised or file-name time against the taken time: agree within 2 minutes `MATCH`, a day or more apart `CONFLICT`, otherwise `INFO` (scans, renamed copies).
- Saved (`DateTime`, `xmp:ModifyDate`) before taken: `CONFLICT`.
- Any date in the future: `CONFLICT`.
- GPS clock against camera clock gives a UTC offset in 15-minute steps. Against a stated offset: `MATCH` or `CONFLICT`. Without one, it becomes the offset.

Any `CONFLICT` makes the time `TIME-INCONSISTENT`, with the failing check as the reason. A date in the file is a claim made by the file, not proof: these checks only say whether its claims agree.

Per location, the file's UTC offset is compared with the local time zone there on that date (Open-Meteo). A mismatch is `CONFLICT` for that location: the camera clock was not set to that place's time.

### Sun

The sun elevation comes from the clue answer. When that answer has none and the photo is outdoors and not overcast, the model gets one short question about shadows only (`SUN` in `clues/prompt.py`): pick a vertical object, compare its height with its shadow, elevation = atan(height / shadow).

Measured on test photos, a 7B local model reads a high sun as low: 30 to 45° for a sun at 55 to 65°, with a claimed error of ±5°. So, until the benchmark calibrates the estimate, it can confirm a time or a place but never contradict one. A mismatch is shown as `INFO` with both numbers and counts for nothing. Two cases still fail: shadows while the sun was below the horizon, and shadow direction against an EXIF camera heading.

With a capture time, the time is tested, not estimated. The NOAA sun position at that time and the best candidate is compared with the shadows:

- `TIME-CONSISTENT`: elevation inside the shadow band and, with a heading, azimuth inside ±60°.
- `TIME-INCONSISTENT`: the sun was below the horizon, or the azimuth is outside ±60°. A wrong camera clock, a wrong time zone or a wrong place. An elevation mismatch alone leaves the time untested (see above).

The row reads `EXIF 12:41: sun elevation 55° vs shadows 55°±12°` and is `MATCH` or `CONFLICT`. The times on that date when the sun fits the shadows are listed beside it as "shadows fit", for reference.

With a date and no time, `TIME-BOUND hh:mm–hh:mm local` lists every 2-minute step where the computed elevation lies inside the shadow band. Morning and afternoon give two windows. With a camera heading, the shadow direction keeps only the window whose azimuth fits.

<img src="images/web-time.png" alt="time panel with sun diagram" width="900">

## 10. Claims

`--claim PLACE --date DATE`. The place is geocoded. Each check runs there, and at the claimed time when one is given.

| Check | CONFLICT when |
|---|---|
| country | top country ≥ 0.50 and claimed country < 0.05 |
| EXIF GPS | more than max(5 km, half the place's extent) away |
| EXIF date | more than 1 day from the claimed date |
| sun | sun outside the shadow band, or below the horizon, at the claimed time |
| weather | as above, at the claimed place and time |

Map features missing at the claimed place are `NOT FOUND` and do not count against the claim.

Any CONFLICT: `INCONSISTENT`. Two or more MATCH and no CONFLICT: `CONSISTENT`. Otherwise `UNVERIFIABLE`.

## 11. Summary

The first section of the result. Two inputs go to the first configured model: the face-blurred image, for describing the scene, and the structured result (the first-read scene, verdict, levels with percentages, possible places, the 12 strongest signals with their IDs and outcomes, what could not be checked).

Rules given to the model: 3 to 5 short, plain sentences of at most 25 words; the first describes the scene, never people; location claims, checks and numbers only from the result, each citing signal IDs like [C3]; features by plain name and type, each name once; no map tags, no database IDs; `NOT FOUND` only when it matters, and never as evidence against the place.

A validator then checks the answer:

- 3 to 5 sentences, counted one by one even when the model puts several in one item, none over 25 words;
- no words about people (the clue filter's list);
- no raw map tag (`key=value`) and no Wikidata ID;
- no "no clues" when the result has clues;
- every cited ID is a real signal;
- every number is in the result;
- after the first sentence, any sentence naming a place from the result, or a number, cites at least one ID;
- after the first sentence, no capitalised word that is not in the result (an invented place).

A rejected answer is retried once with the reason. If it is rejected again, or only a local model runs (its GPU time goes to reading the image), or no model is set up, or the run is offline, a template writes the summary from the same data in the same plain style. The heading says "written from the result" then. Rejections are listed in the technical log.

## 12. Time limits

No check is dropped for being slow. A slow source is waited for, and the analysing screen says which one after 30 seconds. Accuracy comes first.

| Limit | Value |
|---|---|
| Connect | 5 s |
| Read, per request | 30 s; Overpass 30 s with `[timeout:25]`; Wikidata 60 s; climate 120 s; AI model providers 180 s, retried up to 5 times after 429 or 5xx; Ollama 900 s |
| Retries | At most 2, with doubling backoff and jitter, only after a timeout, HTTP 429 or 5xx. A `Retry-After` header is honoured up to 20 s. |
| Whole analysis | No limit. `--timeout SECONDS` sets one. |

A source that does not answer after 3 tries is a failure. The check it serves is `CAN'T CHECK`, and the note names the source. With `--timeout`, the checks still running at the limit do not run, and one note lists them.

Possible places are checked four at a time. Each service has its own cap on requests at the same time: Overpass 2, Nominatim 1 (and 1 request per second), Wikimedia Commons 4, Mapillary 4. An Overpass query carries `[timeout:25]` and a result limit, and each place needs one batched query. Reference photos are thumbnails; a file over 8 MB is not downloaded. Every response is cached for 30 days.

Cancel in the web console, or Ctrl-C in the terminal, stops at the next step and returns the partial result with a note. `--debug` prints the time of every step.
