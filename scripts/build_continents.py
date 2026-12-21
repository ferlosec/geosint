"""Build src/geosint/data/continents.json: ISO 3166-1 country -> continent, from Unicode CLDR territory containment.

    python scripts/build_continents.py

Continents are UN M49 regions as CLDR groups them: 002 Africa, 142 Asia, 150 Europe, 009 Oceania,
019 Americas split into 005 South America and 021 + 013 + 029 North America (Northern America, Central
America, Caribbean). Antarctica (AQ) is its own continent.
"""

import json
from datetime import date
from pathlib import Path

import httpx

URL = "https://raw.githubusercontent.com/unicode-org/cldr-json/main/cldr-json/cldr-core/supplemental/territoryContainment.json"
OUT = Path(__file__).resolve().parents[1] / "src" / "geosint" / "data" / "continents.json"
GROUPS = {"002": "Africa", "142": "Asia", "150": "Europe", "009": "Oceania", "005": "South America",
          "021": "North America", "013": "North America", "029": "North America"}


def main() -> None:
    from geosint import config

    d = httpx.get(URL, headers={"User-Agent": config.USER_AGENT}, timeout=60).json()
    tc = d["supplemental"]["territoryContainment"]

    def members(code: str) -> list[str]:
        out = []
        for m in (tc.get(code) or {}).get("_contains", []):
            out += members(m) if m.isdigit() else [m]
        return out

    countries = {}
    for region, name in GROUPS.items():
        for cc in members(region):
            countries.setdefault(cc, name)
    countries["AQ"] = "Antarctica"
    OUT.write_text(json.dumps({
        "meta": {"source": "Unicode CLDR territoryContainment (UN M49 regions)", "url": URL,
                 "licence": "Unicode License v3", "updated": date.today().isoformat()},
        "countries": dict(sorted(countries.items())),
    }, indent=1, ensure_ascii=False) + "\n", "utf-8")
    print(f"{len(countries)} countries -> {OUT}")


if __name__ == "__main__":
    main()
