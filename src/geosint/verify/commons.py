"""Geotagged photos on Wikimedia Commons near a point: reference views to compare by eye.

Not a check. Rows are INFO. https://www.mediawiki.org/wiki/API:Geosearch
"""

from __future__ import annotations

from dataclasses import dataclass

from geosint.geo import haversine
from geosint.net import Net

API = "https://commons.wikimedia.org/w/api.php"


@dataclass
class Photo:
    title: str
    lat: float
    lon: float
    distance_m: float
    thumb: str
    page: str
    cached: bool = False


def depicts(net: Net, qid: str, limit: int = 12, width: int = 320, lat: float | None = None, lon: float | None = None) -> list[Photo]:
    """Commons files whose structured data says they depict the Wikidata item (P180)."""
    params = {
        "action": "query", "format": "json", "generator": "search", "gsrsearch": f"haswbstatement:P180={qid}",
        "gsrnamespace": 6, "gsrlimit": limit, "prop": "imageinfo|coordinates", "iiprop": "url", "iiurlwidth": width,
    }
    entry = net.request("GET", API, params=params, engine="commons")
    pages = ((entry.get("json") or {}).get("query") or {}).get("pages") or {}
    out = []
    for p in pages.values():
        ii = (p.get("imageinfo") or [{}])[0]
        if not ii.get("thumburl"):
            continue
        co = (p.get("coordinates") or [{}])[0]
        plat, plon = co.get("lat", lat), co.get("lon", lon)
        dist = haversine(lat, lon, plat, plon) if None not in (lat, lon, plat, plon) else 0.0
        out.append(Photo(title=p.get("title", "").removeprefix("File:"), lat=plat if plat is not None else 0.0,
                         lon=plon if plon is not None else 0.0, distance_m=dist, thumb=ii["thumburl"],
                         page=ii.get("descriptionurl", ""), cached=entry["cached"]))
    return out


def nearby(net: Net, lat: float, lon: float, radius_m: float = 500, limit: int = 8, width: int = 320) -> list[Photo]:
    params = {
        "action": "query", "format": "json", "generator": "geosearch",
        "ggscoord": f"{lat:.6f}|{lon:.6f}", "ggsradius": int(min(10000, max(10, radius_m))),
        "ggslimit": limit, "ggsnamespace": 6, "prop": "imageinfo|coordinates",
        "iiprop": "url", "iiurlwidth": width,
    }
    entry = net.request("GET", API, params=params, engine="commons")
    pages = ((entry.get("json") or {}).get("query") or {}).get("pages") or {}
    out = []
    for p in pages.values():
        co = (p.get("coordinates") or [{}])[0]
        ii = (p.get("imageinfo") or [{}])[0]
        if "lat" not in co or not ii.get("thumburl"):
            continue
        out.append(Photo(
            title=p.get("title", "").removeprefix("File:"), lat=co["lat"], lon=co["lon"],
            distance_m=haversine(lat, lon, co["lat"], co["lon"]), thumb=ii["thumburl"],
            page=ii.get("descriptionurl", ""), cached=entry["cached"],
        ))
    return sorted(out, key=lambda x: x.distance_m)
