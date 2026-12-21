"""Build the generated knowledge base files from their upstream sources.

  countries.json      Wikidata (ISO 3166-1 alpha-2, label, coordinates, driving side)   CC0
  languages.json      Unicode CLDR via babel (territory languages, likely scripts)       Unicode licence
  postcodes.json      Google libaddressinput / Chromium i18n address data                CC-BY 4.0
  phone_formats.json  libphonenumber via phonenumbers                                    Apache-2.0

Used by scripts/build_kb.py and by `geosint --update`.
"""

from __future__ import annotations

import json
import time
from datetime import date
from pathlib import Path
from typing import Any

import httpx

from geosint import config

WIKIDATA = "https://query.wikidata.org/sparql"
ADDRESS = "https://chromium-i18n.appspot.com/ssl-address/data"
LEFT, RIGHT = "Q11920728", "Q14565199"  # Wikidata items "left" and "right" used by P1622

QUERY = """
SELECT ?item ?iso ?label ?coord ?side WHERE {
  ?item wdt:P297 ?iso .
  FILTER NOT EXISTS { ?item wdt:P576 ?dissolved }
  OPTIONAL { ?item wdt:P625 ?coord }
  OPTIONAL { ?item wdt:P1622 ?side }
  ?item rdfs:label ?label FILTER (lang(?label) = "en")
}
"""


def _client() -> httpx.Client:
    return httpx.Client(headers={"User-Agent": config.USER_AGENT}, timeout=90, follow_redirects=True)


def countries() -> dict[str, Any]:
    with _client() as c:
        r = c.get(WIKIDATA, params={"query": QUERY, "format": "json"})
        r.raise_for_status()
        rows = r.json()["results"]["bindings"]
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        iso = row["iso"]["value"].upper()
        if len(iso) != 2:
            continue
        e = out.setdefault(iso, {"name": row["label"]["value"], "lat": None, "lon": None, "driving": "", "wikidata": row["item"]["value"].rsplit("/", 1)[-1]})
        if "coord" in row and e["lat"] is None:
            lon, lat = row["coord"]["value"].removeprefix("Point(").rstrip(")").split()
            e["lat"], e["lon"] = round(float(lat), 4), round(float(lon), 4)
        if "side" in row:
            side = row["side"]["value"].rsplit("/", 1)[-1]
            e["driving"] = {LEFT: "left", RIGHT: "right"}.get(side, e["driving"])
    return {
        "meta": {
            "source": "Wikidata SPARQL: P297 (ISO 3166-1 alpha-2), P625 (coordinates), P1622 (driving side)",
            "url": WIKIDATA,
            "licence": "CC0-1.0",
            "updated": date.today().isoformat(),
        },
        "countries": dict(sorted(out.items())),
    }


def languages() -> dict[str, Any]:
    from babel.core import get_global

    territory_languages = get_global("territory_languages")
    likely = get_global("likely_subtags")
    by_lang: dict[str, dict[str, float]] = {}
    by_script: dict[str, dict[str, float]] = {}
    for territory, langs in territory_languages.items():
        if len(territory) != 2 or not territory.isalpha():
            continue
        for code, info in langs.items():
            share = float(info.get("population_percent") or 0) / 100
            if info.get("official_status") in ("official", "de_facto_official", "official_regional"):
                share = max(share, 0.05)
            if share < 0.01:
                continue
            parts = code.split("_")
            lang = parts[0]
            script = parts[1] if len(parts) > 1 and len(parts[1]) == 4 else ""
            if not script:
                tag = likely.get(f"{lang}_{territory}") or likely.get(lang) or ""
                bits = tag.split("_")
                script = next((b for b in bits if len(b) == 4 and b.istitle()), "")
            by_lang.setdefault(lang, {})[territory] = round(max(by_lang.get(lang, {}).get(territory, 0), share), 3)
            if script:
                cur = by_script.setdefault(script, {})
                cur[territory] = round(min(1.0, cur.get(territory, 0) + share), 3)
    return {
        "meta": {
            "source": "Unicode CLDR supplemental data (territory languages, likely subtags) via babel",
            "url": "https://cldr.unicode.org/",
            "licence": "Unicode-3.0",
            "updated": date.today().isoformat(),
        },
        "languages": {k: dict(sorted(v.items())) for k, v in sorted(by_lang.items())},
        "scripts": {k: dict(sorted(v.items())) for k, v in sorted(by_script.items())},
    }


def postcodes(delay: float = 0.15) -> dict[str, Any]:
    out: dict[str, dict[str, str]] = {}
    with _client() as c:
        index = c.get(ADDRESS).json()
        for cc in index.get("countries", "").split("~"):
            r = c.get(f"{ADDRESS}/{cc}")
            if r.status_code != 200:
                continue
            d = r.json()
            if d.get("zip"):
                out[cc] = {"regex": d["zip"], "example": d.get("zipex", "").split(",")[0]}
            time.sleep(delay)
    return {
        "meta": {
            "source": "Google libaddressinput address metadata (zip, zipex)",
            "url": ADDRESS,
            "licence": "CC-BY-4.0",
            "updated": date.today().isoformat(),
        },
        "postcodes": dict(sorted(out.items())),
    }


def phone_formats() -> dict[str, Any]:
    import phonenumbers

    out = {}
    for region in sorted(phonenumbers.SUPPORTED_REGIONS):
        meta = phonenumbers.PhoneMetadata.metadata_for_region(region)
        ex = phonenumbers.example_number(region)
        out[region] = {
            "calling_code": meta.country_code if meta else None,
            "national_prefix": (meta.national_prefix if meta else None) or "",
            "example": phonenumbers.format_number(ex, phonenumbers.PhoneNumberFormat.NATIONAL) if ex else "",
        }
    return {
        "meta": {
            "source": "libphonenumber metadata via phonenumbers " + phonenumbers.__version__,
            "url": "https://github.com/google/libphonenumber",
            "licence": "Apache-2.0",
            "updated": date.today().isoformat(),
        },
        "regions": out,
    }


def write_all(dest: Path, include_cldr: bool = True, log=print) -> list[str]:
    dest.mkdir(parents=True, exist_ok=True)
    written = []
    jobs = [("countries.json", countries), ("postcodes.json", postcodes), ("phone_formats.json", phone_formats)]
    if include_cldr:
        jobs.insert(1, ("languages.json", languages))
    for name, fn in jobs:
        log(f"  {name:<20} {fn.__doc__.strip().splitlines()[0] if fn.__doc__ else ''}".rstrip())
        data = fn()
        (dest / name).write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=False) + "\n", "utf-8")
        written.append(name)
    (dest / "kb_meta.json").write_text(json.dumps({"updated": date.today().isoformat(), "files": written}, indent=1) + "\n", "utf-8")
    return written
