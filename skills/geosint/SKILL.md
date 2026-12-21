---
name: geosint
description: Geolocate a photo, date it, and read what the file says about itself. Runs geosint and reports the place, coordinates with radius, level, camera position when fixed, the evidence rows behind them and the evidence image. Use when asked where a photo was taken, to check a claimed place or date, or to read a file's provenance.
---

# geosint

geosint does the whole analysis. Do not rebuild its steps by hand: run it, read its answer, report.

## Rule

State only what the tools returned. Cite the evidence file (`evidence_file`) and the result file (`result_file`) of every answer. Do not add places, coordinates, dates or reasons that are not in them. geosint locates places, never people.

## Run

With the MCP server connected (`geosint mcp`), call its tools:

| Tool | Use |
|---|---|
| `locate` | Where was it taken. `guess` biases the search; `when` gives a time when the file has none |
| `investigate` | As `locate`, the model also reads each quarter: small text, distant signs. Slower |
| `region_search` | Search a region for the camera point: `lat`, `lon`, `radius_km`, `view_m`, `min_share`, `keep`, `features` |
| `check_claim` | Is a stated `place` (and local `date`) consistent with the image |
| `capture_time` | When was it taken, and do sun and weather agree |
| `file_checks` | Provenance and metadata only. No verdict on the pixels |
| `report` | Write `html`, `json`, `geojson`, `kml`, `png` or `zip` for the last analysis of the file |

Without the server, run the script in this folder with the Python geosint is installed in:

```
python scripts/geosint_brief.py PHOTO
python scripts/geosint_brief.py PHOTO --claim "<place>" --date <YYYY-MM-DDTHH:MM>
python scripts/geosint_brief.py PHOTO --time
python scripts/geosint_brief.py PHOTO --file
```

A run takes from under a minute to several minutes. It waits on slow sources; do not cut it short. Run `geosint doctor` once when a run fails to start.

## Read the brief

- `verdict`: `FIXED`, `NARROWED`, `UNRESOLVED` or `PLACE NOT FOUND`. `answer`: title, level, percent and one sentence on how it was found.
- `place`, `lat`, `lon`, `radius_m`, `level`; `camera` when sight lines fixed where the camera stood and its heading.
- `places`: possible places, best first.
- `evidence`: the `MATCH` and `CONFLICT` rows that decided it: `clue`, `source`, `check`, `result`. `result.json` has every row.
- `claim`, `time`, `sun_band`, `region_search` when they apply. `notes`: sources that failed.

## Report

1. One line: place, coordinates ± radius, level and percent, heading when `camera` is present.
2. Show the evidence image and name its path.
3. The deciding evidence rows, by clue.
4. Other possible places and what separates them.
5. The notes when a source failed.
6. Name `result_file` as the full record.

## Limits

- Faces are blurred before any model sees the image and in every output. Do not use geosint to find a person.
- `NOT FOUND` is neutral: missing from a source is not evidence against a place.
- The pixel checks are aids for the eye and give no verdict. "No AI or edit marks" does not prove an image is real.
