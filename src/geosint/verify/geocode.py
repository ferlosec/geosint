"""Nominatim geocoding. 1 request per second, descriptive User-Agent, cached.

Usage policy: https://operations.osmfoundation.org/policies/nominatim/
"""

from __future__ import annotations

from dataclasses import dataclass

from geosint.net import Net

URL = "https://nominatim.openstreetmap.org"
PHOTON = "https://photon.komoot.io/api/"


@dataclass
class Place:
    name: str
    display_name: str
    lat: float
    lon: float
    country: str
    kind: str
    bbox: tuple[float, float, float, float] | None  # south, north, west, east
    importance: float = 0.0
    cached: bool = False
    city: str = ""
    country_name: str = ""
    rank: int = 30  # Nominatim place_rank: 2 continent, 4 country, 8 state, 16 city, 30 building
    addresstype: str = ""  # Nominatim: continent, country, state, city, sea, ...

    def extent_m(self) -> float:
        from geosint.geo import haversine

        if not self.bbox:
            return 0.0
        s, n, w, e = self.bbox
        return haversine(s, w, n, e)


CITY_KEYS = ("city", "town", "municipality", "village", "hamlet")  # settlements only: never a road, place or province


def _place(d: dict, cached: bool) -> Place:
    bb = d.get("boundingbox")
    bbox = tuple(float(x) for x in bb) if bb and len(bb) == 4 else None
    addr = d.get("address") or {}
    return Place(
        name=d.get("name") or d.get("display_name", "").split(",")[0],
        display_name=d.get("display_name", ""),
        lat=float(d["lat"]),
        lon=float(d["lon"]),
        country=(addr.get("country_code") or "").upper(),
        kind=f'{d.get("category", d.get("class", ""))}={d.get("type", "")}',
        bbox=bbox,  # type: ignore[arg-type]
        importance=float(d.get("importance") or 0),
        cached=cached,
        city=next((addr[k] for k in CITY_KEYS if addr.get(k)), ""),
        country_name=addr.get("country", ""),
        rank=int(d.get("place_rank") or 30),
        addresstype=str(d.get("addresstype") or ""),
    )


def search(net: Net, q: str, country: str = "", viewbox: tuple[float, float, float, float] | None = None) -> Place | None:
    params = {"q": q, "format": "jsonv2", "limit": 1, "addressdetails": 1, "accept-language": "en"}
    if country:
        params["countrycodes"] = country.lower()
    if viewbox:
        s, n, w, e = viewbox
        params["viewbox"] = f"{w},{n},{e},{s}"
        params["bounded"] = 0
    entry = net.request("GET", f"{URL}/search", params=params, engine="geocode")
    rows = entry.get("json") or []
    if not rows:
        return None
    first = _place(rows[0], entry["cached"])
    if first.addresstype in REGION_TYPES:
        # a town and its province often share a name: the claim names the town, so ask for settlements only
        town = _settlement(net, q, params, first)
        if town is not None:
            return town
    return first


REGION_TYPES = {"state", "province", "region", "county", "state_district", "district"}


def _settlement(net: Net, q: str, params: dict, region: Place) -> Place | None:
    from geosint import text

    p = {**params, "featureType": "settlement", "limit": 3}
    try:
        entry = net.request("GET", f"{URL}/search", params=p, engine="geocode")
    except Exception:  # noqa: BLE001 - the region answer stands
        return None
    head = q.split(",")[0]
    for row in entry.get("json") or []:
        pl = _place(row, entry["cached"])
        if pl.addresstype not in REGION_TYPES and text.similar(head, pl.name) >= 0.9:
            return pl
    return None


def reverse(net: Net, lat: float, lon: float, zoom: int = 16) -> Place | None:
    params = {"lat": f"{lat:.6f}", "lon": f"{lon:.6f}", "format": "jsonv2", "zoom": zoom, "addressdetails": 1, "accept-language": "en"}
    entry = net.request("GET", f"{URL}/reverse", params=params, engine="geocode")
    d = entry.get("json") or {}
    if not d or "lat" not in d:
        return None
    return _place(d, entry["cached"])


def short_name(p: Place) -> str:
    parts = [x.strip() for x in p.display_name.split(",") if x.strip()]
    if not parts:
        return p.name
    head = parts[0]
    city = next((x for x in parts[1:4] if not x[:1].isdigit()), "")
    return ", ".join(x for x in (head, city, p.country) if x)


def photon(net: Net, q: str, country: str = "") -> Place | None:
    """Photon (komoot), OSM-based, better on shop and POI names than Nominatim. Fallback when Nominatim
    finds nothing, and a cross-check when it does."""
    entry = net.request("GET", PHOTON, params={"q": q, "limit": 5, "lang": "en"}, engine="geocode")
    feats = ((entry.get("json") or {}).get("features")) or []
    if country:
        feats = [f for f in feats if str((f.get("properties") or {}).get("countrycode", "")).upper() == country.upper()] or []
    if not feats:
        return None
    f = feats[0]
    pr = f.get("properties") or {}
    lon, lat = f["geometry"]["coordinates"][:2]
    ext = pr.get("extent")  # minlon, maxlat, maxlon, minlat
    bbox = (float(ext[3]), float(ext[1]), float(ext[0]), float(ext[2])) if ext and len(ext) == 4 else None
    parts = [pr.get(k) for k in ("name", "street", "city", "state", "country") if pr.get(k)]
    return Place(
        name=pr.get("name") or (parts[0] if parts else q),
        display_name=", ".join(dict.fromkeys(parts)),
        lat=float(lat), lon=float(lon),
        country=str(pr.get("countrycode", "")).upper(),
        kind=f'{pr.get("osm_key", "")}={pr.get("osm_value", "")}',
        bbox=bbox, cached=entry["cached"],
        city=pr.get("city") or pr.get("county") or "",
        country_name=pr.get("country", ""),
    )
