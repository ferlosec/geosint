# Test cases

Four recorded cases in `tests/cases/`. The test suite runs them end to end, and `scripts/screenshots.py` renders the documentation images from them. They are not part of the installed package, and geosint has no demo mode.

Clue sets are hand-labelled fixtures in the provider output schema; they stand in for model output. Geocoder, Overpass, weather, Commons and map tile responses were recorded once with `scripts/record_cases.py` and live in `tests/cases/cache`. Every response is labelled cached. No key, no network.

## Expected output

| Case | File | Result |
|---|---|---|
| Street scene | `street.jpg` | `NARROWED ±210 m`, Vodnikov trg, Ljubljana. 4 of 6 map features found, weather and sun MATCH, `TIME-CONSISTENT` at the EXIF time 12:41 (shadows fit 10:34–15:36). A Zagreb candidate is dropped by the knowledge base. Ground truth (GPS removed from the file) lies 70 m from the anchor. |
| Rural skyline | `skyline.jpg` | `NARROWED ±300 m` at the EXIF GPS position. The GPS is not confirmed: forest is the only map feature that agrees, and it is too common to confirm a position. |
| False claim | `claim.jpg`, claimed `Kyiv, UA` on `2024-03-14T10:00` | `Claim INCONSISTENT`: EXIF date 2013, sun 31° at the claimed time against an estimated 60°, overcast with snow recorded against a clear sky. Located instead at Prešernov trg, Ljubljana. Authenticity `EDITED` (Photoshop). |
| AI image | `synthetic.png` | `SYNTHETIC (declared)`, Stability AI Stable Diffusion XL (sd_xl_base_1.0), from the AUTOMATIC1111 parameters chunk. Location `PLACE NOT FOUND`: a declared synthetic image is not assigned a place. |

<img src="images/term-claim.png" alt="false claim case" width="900">

## Files

| File | Source | Author | Licence | Changes |
|---|---|---|---|---|
| `street.jpg` | [Ljubljana (Lubiana) (30581380878).jpg](https://commons.wikimedia.org/wiki/File:Ljubljana_(Lubiana)_(30581380878).jpg) | Luciano Zironi, via Flickr | Public domain | Resized to 1600 px; GPS removed so the case locates from content. Original GPS 46.051063, 14.507452 |
| `skyline.jpg` | [View towards Triglav from the Preval pasture.jpg](https://commons.wikimedia.org/wiki/File:View_towards_Triglav_from_the_Preval_pasture.jpg) | Ajznponar | CC0 1.0 | Resized to 1600 px |
| `claim.jpg` | [View of Prešeren Square from Stritar Street, Ljubljana, 2013.jpg](https://commons.wikimedia.org/wiki/File:View_of_Pre%C5%A1eren_Square_from_Stritar_Street,_Ljubljana,_2013.jpg) | DimiTalen | CC0 1.0 | Resized to 1600 px |
| `synthetic.png` | [SD - Sportscar Aston Martin Speedster racing on racetrack in countryside 640px.png](https://commons.wikimedia.org/wiki/File:SD_-_Sportscar_Aston_Martin_Speedster_racing_on_racetrack_in_countryside_640px.png) | MrAlanKoh | Public domain | None |

Faces in every case file are blurred in all outputs.

## Recording

```
python scripts/record_cases.py           # all cases, wipes the cache
python scripts/record_cases.py claim     # one case, keeps the rest
python scripts/record_cases.py --resume claim synthetic   # finish a run that hit Overpass errors
```

Recording queries live services. Run it rarely.
