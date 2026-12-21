# Verdicts

Four questions, fixed vocabulary. The rules are in [method.md](method.md).

The interface shows each verdict in plain words, with the code beside it in small type. The exports carry the code.

| Code | Shown as | Meaning |
|---|---|---|
| `FIXED` | Street level | Located to street level. The photo was taken within the radius shown. |
| `NARROWED` to city | City level | Located to this city. The radius is the area the checks cover. |
| `NARROWED` to country | Country level | Located to this country. No city passed the city level. |
| `UNRESOLVED` | Not located | No place passed a level, or two places passed equally. |
| `PLACE NOT FOUND` | Not located: no real place | The file says it is AI-made and nothing in it matches a real place. |
| `SYNTHETIC (declared)` | AI-made, the file says so | The file itself declares that an AI tool made it. |
| `EDITED` | Edited | The file was changed after capture. It may still show a real place. |
| `NO SYNTHETIC SIGNALS` | No AI or edit marks | Nothing in the file points to AI or editing. This does not prove it is real. |
| `UNDETERMINED` | Can't tell | The file has too little data to say anything. |
| `TIME-CONSISTENT` | Time fits | The stated capture time fits the shadows. |
| `TIME-INCONSISTENT` | Time does not fit | The stated capture time does not fit the shadows or the other dates in the file. |
| `TIME-BOUND` | Possible time window | The shadows fit this time window on the stated date. |
| `CONSISTENT` | Claim fits | Two or more checks match the claimed place and time. None conflicts. |
| `INCONSISTENT` | Claim does not fit | At least one check conflicts with the claimed place or time. |
| `UNVERIFIABLE` | Claim can't be checked | Too few checks could run. |

## Where

| Verdict | Meaning |
|---|---|
| `FIXED ±r` | Street level passes: a confirmed named place, a matching photo of the place, or 3+ map features within 100 m of each other. |
| `NARROWED ±r` | City level passes ("City level"), or only the country ("Country level", no pin, coordinates not confirmed). |
| `UNRESOLVED` | No level passes, or the checks fit two places equally well. |
| `PLACE NOT FOUND` | The file declares full AI generation and nothing matches anywhere. |

Each level has a percentage: Country <n>% · City <n>% · Street <n>%, not yet calibrated. Rules: [method.md](method.md#8-location-verdicts).

r at street level: a confirmed named place's size plus 150 m viewing distance, else the spread of 3+ matched map features (at least 25 m), else 30 m for confirmed GPS, else 75 to 150 m. At city level: the spread of 2+ map features (at least 75 m), else the search radius.

EXIF GPS is a possible place, not a fix. It counts as one source. It shows as "not confirmed by the photo" until map, photo, sun or weather checks agree with it.

## Real

| Verdict | Meaning |
|---|---|
| `SYNTHETIC (declared)` | The file declares AI generation. Generator and model named when the file names them. |
| `EDITED` | Editor software or a program named in EXIF `Software`, C2PA edit actions, XMP history, a thumbnail that shows a different picture, a re-save after capture, or a crop after JPEG compression. |
| `NO SYNTHETIC SIGNALS` | Camera metadata present, no declaration, no edit trace. Not "authentic". |
| `UNDETERMINED` | No camera data. What the file still shows is listed: JPEG quality, conversion from JPEG, platform traces. Normal for messenger and social media copies. |

`Also` lists secondary findings: `EDITED` on a declared synthetic file, `PLACE NOT FOUND`. Detector table: [authenticity.md](authenticity.md).

## When

| Verdict | Meaning |
|---|---|
| `TIME-CONSISTENT` | The sun at the stated capture time, at the best candidate, matches the shadows: elevation, and azimuth when the camera heading is known. |
| `TIME-INCONSISTENT` | The dates in the file contradict each other, or the sun at the stated time was below the horizon or in the wrong direction for the shadows. A shadow-length mismatch alone does not count until calibrated. |
| `TIME-BOUND hh:mm–hh:mm local` | No capture time, only a date: times on that date when the sun stood at the elevation the shadows show. Narrowed by shadow direction when the camera heading is known. |

## Claim

| Verdict | Meaning |
|---|---|
| `CONSISTENT` | Two or more checks match at the claimed place and time, none conflicts. |
| `INCONSISTENT` | At least one check conflicts. Each conflict is listed. |
| `UNVERIFIABLE` | Too few checks could run. |

## Evidence rows

Every row: clue, source, check, outcome. `MATCH` raises a place, `CONFLICT` lowers it, `NOT FOUND` and `CAN'T CHECK` are neutral. Several checks of one clue merge into one outcome per place: a conflict first, then a name match, a type match, not found, can't check.

| Result | Meaning |
|---|---|
| `MATCH` | Evidence supports the place. |
| `NOT FOUND` | No record in the source. Not evidence against the place. |
| `CONFLICT` | Evidence contradicts the place: the named place is elsewhere, the recorded weather contradicts the photo, the sun cannot produce the shadows, the time zone does not fit. |
| `CAN'T CHECK` | No source covers this kind of clue, or the source could not be read. |
| `DETECTED` | An authenticity detector found what it looks for. |
| `NONE` | An authenticity detector ran and found nothing. |
| `INFO` | Observation. Model clues are always INFO. |
| `SKIP` | Check could not run, with the reason. |
