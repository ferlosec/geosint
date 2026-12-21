"""result.json, GeoJSON and KML. Face boxes and serial values never leave the tool."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from geosint.geo import circle
from geosint.models import Result


def public_dict(r: Result) -> dict[str, Any]:
    d = r.to_dict()
    d.pop("face_boxes", None)  # count is kept; coordinates of faces are not exported
    d["input"]["path"] = Path(d["input"]["path"]).name  # no local directory names in exports
    return d


def to_json(r: Result) -> str:
    return json.dumps(public_dict(r), indent=2, ensure_ascii=False, default=str)


def to_geojson(r: Result) -> str:
    feats: list[dict[str, Any]] = []
    for i, c in enumerate(r.candidates, start=1):
        props = {
            "rank": i, "name": c.name, "country": c.country, "score": c.score,
            "radius_m": round(c.radius_m or 0), "providers": c.providers, "checks": c.checks,
            "best": i == 1, "explanation": c.explanation, "links": c.links,
        }
        feats.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [round(c.lon, 6), round(c.lat, 6)]}, "properties": props})
        if c.radius_m:
            ring = [[round(x, 6), round(y, 6)] for x, y in circle(c.lat, c.lon, c.radius_m)]
            feats.append({"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [ring]}, "properties": {"rank": i, "kind": "radius", "radius_m": round(c.radius_m)}})
    if r.lat is not None and r.radius_m:
        ring = [[round(x, 6), round(y, 6)] for x, y in circle(r.lat, r.lon, r.radius_m)]
        feats.append({"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [ring]}, "properties": {"kind": "verdict", "verdict": r.verdict, "radius_m": round(r.radius_m)}})
    if r.claim and r.claim.lat is not None:
        feats.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [r.claim.lon, r.claim.lat]}, "properties": {"kind": "claim", "place": r.claim.place, "verdict": r.claim.verdict}})
    doc = {
        "type": "FeatureCollection",
        "properties": {"verdict": r.verdict, "radius_m": r.radius_m, "level": r.level, "levels": {k: v.get("pct") for k, v in r.levels.items()}, "calibrated": r.calibrated, "sha256": r.input.sha256, "generated_at": r.generated_at, "tool": f"geosint {r.version}"},
        "features": feats,
    }
    return json.dumps(doc, indent=2, ensure_ascii=False)


def to_kml(r: Result) -> str:
    pm = []
    for i, c in enumerate(r.candidates, start=1):
        desc = f"score {c.score:.2f}, radius {c.radius_m:.0f} m, checks {c.checks}"
        if c.explanation:
            desc += f". {c.explanation}"
        if c.links.get("openstreetmap"):
            desc += f" {c.links['openstreetmap']}"
        pm.append(
            f"<Placemark><name>{i} {escape(c.name)}</name><description>{escape(desc)}</description>"
            f"<Point><coordinates>{c.lon:.6f},{c.lat:.6f},0</coordinates></Point></Placemark>"
        )
    if r.lat is not None and r.radius_m:
        coords = " ".join(f"{x:.6f},{y:.6f},0" for x, y in circle(r.lat, r.lon, r.radius_m))
        pm.append(
            f"<Placemark><name>{escape(r.verdict)} ±{r.radius_m:.0f} m</name><Style><PolyStyle><color>4d2b39c0</color></PolyStyle></Style>"
            f"<Polygon><outerBoundaryIs><LinearRing><coordinates>{coords}</coordinates></LinearRing></outerBoundaryIs></Polygon></Placemark>"
        )
    if r.claim and r.claim.lat is not None:
        pm.append(
            f"<Placemark><name>claim: {escape(r.claim.place)} ({escape(r.claim.verdict)})</name>"
            f"<Point><coordinates>{r.claim.lon:.6f},{r.claim.lat:.6f},0</coordinates></Point></Placemark>"
        )
    name = escape(f"geosint {r.verdict} {r.input.sha256[:12]}")
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<kml xmlns="http://www.opengis.net/kml/2.2"><Document>'
        f"<name>{name}</name>" + "".join(pm) + "</Document></kml>\n"
    )
