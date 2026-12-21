# SDK

```python
from geosint import Geosint

with Geosint(providers=["<provider>", "<provider>"]) as g:
    r = g.locate("<photo.jpg>", context="<what is known>", guess="<region>")
    print(r.verdict, r.radius_m, r.place)
    for e in r.evidence:
        print(e.result, e.clue, e.source, e.check)
```

## Geosint

```python
Geosint(providers=None, offline=False, config_path=None, progress=None, fixtures=None, sensitive=False)
```

| Argument | Meaning |
|---|---|
| `providers` | List from `gemini`, `groq`, `mistral`, `openrouter`, `openai`, `anthropic`, `ollama`. `None`: a local Ollama when it answers, plus every provider with a key. Unknown names raise `ValueError`. |
| `sensitive` | Only providers whose terms say inputs are not used for training, and local models. |
| `offline` | Cache only |
| `config_path` | Alternative `config.toml` |
| `progress` | Callable `(engine, status, detail)`, called per step |
| `fixtures` | Directory of recorded responses, read before the network |

| Method | Returns |
|---|---|
| `locate(image, context="", guess="")` | `Result` |
| `check_claim(image, place, date="", context="")` | `ClaimResult` |
| `check_claim_full(image, place, date="", context="")` | `Result` with `.claim` set |
| `is_real(image)` | `Authenticity`. No network, no model |
| `time_check(image, context="")` | `TimeResult` |

`image` is a path or an `http(s)` URL. Every method also takes `clue_fixtures`: clue JSON files used instead of model calls, the format in `tests/cases/fixtures/`.

## Result

| Field | Type |
|---|---|
| `verdict` | `FIXED`, `NARROWED`, `UNRESOLVED`, `PLACE NOT FOUND` |
| `radius_m`, `lat`, `lon`, `place`, `country` | Best candidate |
| `candidates` | `list[Candidate]`: name, lat, lon, country, score, radius_m, checks, providers, from_gps, votes (model -> [confidence, rank]), agree ([backing models, models that answered]) |
| `evidence` | `list[Evidence]`: clue, source, check, result (`MATCH`, `NOT FOUND`, `CONFLICT`, `CAN'T CHECK`, `DETECTED`, `NONE`, `INFO`, `SKIP`), candidates (ranks), engine, detail, cached |
| `clues` | `list[Clue]`: kind, label, value, confidence, bbox, language, script, osm, providers |
| `authenticity` | verdict, generator, vendor, method, camera, captured, also, signals |
| `time` | verdict, capture_local, check, window_local, date, method, utc_offset, windows |
| `claim` | verdict, place, date, lat, lon, reasons |
| `country_scores` | `dict[str, float]` |
| `faces` | Count blurred |
| `requests` | Every request: URL (secrets removed), status, cached |
| `notes` | Skipped checks and fallbacks |

`Result.to_dict()` returns plain data. `geosint.report.write_all(r, out_dir)` writes `report.html`, `result.json`, `report.geojson` and `report.kml`. Exports leave out face boxes.

## Examples

```python
g = Geosint(offline=True)
a = g.is_real("<image.png>")
if a.verdict == "SYNTHETIC (declared)":
    print(a.generator, a.method)
```

```python
c = Geosint().check_claim("<photo.jpg>", "<city>, <CC>", "<YYYY-MM-DDTHH:MM>")
print(c.verdict, c.reasons)
```
