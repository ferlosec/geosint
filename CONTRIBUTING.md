# Contributing

## Setup

```
git clone https://github.com/ferlosec/geosint
cd geosint
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
ruff check src tests
pytest
```

Tests use fixtures only. No test touches the network.

## Rules

- Python only for engines. Templates are Jinja2. `report.html` has no scripts.
- Every result carries evidence: clue, source, check, result.
- A model output never sets a verdict alone.
- Every curated data entry cites a `source`.
- No face recognition, no identification of people.
- Respect the terms and rate limits of every service. Cache responses.
- Docs describe merged, tested behaviour only.
- Commit messages are one short line.

## Adding a generator signature

Add an entry to `src/geosint/data/generators.toml` with `id`, `field`, `pattern`, `name`, `vendor` and `source`. Add a fixture under `tests/fixtures/` and a test in `tests/test_provenance.py`.

## Reporting a wrong result

Use the "Wrong location" or "Missed AI image" issue template. Attach `result.json`, not the image, unless the image is public.
