# Knowledge base

Reference data that turns clues into country scores. It is bundled, so it works offline. `scripts/build_kb.py` rebuilds it and `geosint --update` refreshes the user copy. A file under the user data directory wins over the bundled one.

## Generated

| File | Content | Source | Licence |
|---|---|---|---|
| `countries.json` | 254 ISO 3166-1 codes, names, driving side (79 left, 171 right) | Wikidata P297, P1622 | CC0 |
| `languages.json` | Language and script shares per territory | Unicode CLDR via babel | Unicode License v3 |
| `postcodes.json` | Postcode regex for 182 regions | Google libaddressinput | Apache-2.0 |
| `phone_formats.json` | Country calling codes | libphonenumber via phonenumbers | Apache-2.0 |

Phone numbers are validated at run time with `phonenumbers`. A national-format number is tried against every region whose script and language fit the other clues.

## Curated

Every entry cites its source. Weights are deliberately low for cues shared by many countries.

| File | Cue ids |
|---|---|
| `plates.toml` | `eu_band` (band country codes), `yellow_front_and_rear`, `yellow_rear_white_front`, `red_characters`, `blue_strip_both_sides`, `red_border` |
| `road_lines.toml` | `yellow_centre_line`, `yellow_no_passing_line`, `white_centre_line`, `yellow_edge_line` |
| `bollards.toml` | `blue_hydrant_marker`, `botts_dots`, `cats_eyes` |
| `poles.toml` | `stobie_pole`, `pole_step_brackets` |
| `osm_features.toml` | 67 clue feature keys mapped to Overpass tag filters, with a specificity per key (0 to 1: cathedral 0.9, church 0.4, forest 0.1) |
| `platforms.toml` | Messenger, social platform and screenshot traces: file naming schemes, IPTC markers |
| `filename_dates.toml` | Capture timestamps in camera, phone and messenger file names, with named groups for year to second |
| `rulers.toml` | Typical sizes and spacings used as distance rulers (door, storey, car, street lights, utility poles), each with a source and an uncertainty |
| `generators.toml` | AI generator signatures, IPTC source types, watermark payloads, editor patterns, firmware words, model families |

## Adding a cue

```toml
[[cue]]
id = "yellow_centre_line"
label = "yellow centre line separating opposing traffic"
countries = ["US", "CA", "MX", "BR", "CO", "PE", "EC", "BO", "PY", "GT", "HN", "SV", "NI", "CR", "PA", "CU", "DO", "NO", "KR"]
weight = 0.6
note = "Most of the Americas; not Venezuela; Chile, Argentina, Uruguay only in some cases. Norway in Europe. South Korea."
source = "https://en.wikipedia.org/wiki/Road_surface_marking"
```

`id` is offered to the models in the prompt. `countries` are ISO 3166-1 alpha-2 codes. `weight` is the clue's maximum strength in the mixture (see [method.md](method.md)). A pull request without `source` is not merged.
