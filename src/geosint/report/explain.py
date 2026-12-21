"""Plain-language text built from evidence rows. No model text: every sentence restates a check."""

from __future__ import annotations

from geosint import strings as S
from geosint.geo import fmt_radius
from geosint.models import CONFLICT, MATCH, NOT_FOUND, Result


def _join(items: list[str]) -> str:
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def candidate(r: Result, rank: int) -> str:
    c = r.candidates[rank - 1]
    rows = [e for e in r.evidence if rank in e.candidates]
    origin = "from EXIF GPS" + ("" if c.checks.get("gps") == MATCH else ", not confirmed by the photo") if c.from_gps else (
        "from the analyst guess" if c.from_guess else f"proposed by {', '.join(c.providers) or 'a model'}")
    kb = ""
    if r.country_scores and c.country:
        top = max(r.country_scores.values())
        kb = f"; country {c.country} scores {r.country_scores.get(c.country, 0):.2f} against a top of {top:.2f}"
    out = [f"#{rank} {c.name}, {origin}, score {c.score:.2f}{kb}."]

    osm = [e for e in rows if e.engine == "overpass"]
    if osm:
        found = [e for e in osm if e.result == MATCH]
        missing = [e.clue for e in osm if e.result == NOT_FOUND]
        named = [e.detail.get("near") or e.clue for e in found][:3]
        s = f"{len(found)} of {len(osm)} map features found within {fmt_radius(c.radius_m).lstrip('±')}"
        if named:
            s += ": " + _join(named)
        if missing:
            s += "; not on the map: " + _join(missing[:4])
        out.append(s + ".")
    elif c.checks.get("overpass") == "SKIP":
        out.append("Map check could not run.")

    sw = []
    for e in rows:
        if e.engine == "sun" and e.clue.startswith("shadows,"):
            sw.append(("sun position agrees with the shadows" if e.result == MATCH else "sun position contradicts the shadows") + f" ({e.check.split(' at ')[0]})")
        elif e.engine == "sun" and e.clue.startswith("shadows fall"):
            sw.append("shadow direction " + ("agrees" if e.result == MATCH else "disagrees") + f" ({e.check})")
        elif e.engine == "sun":
            sw.append(f"{e.clue}: {e.check}")
        elif e.engine == "weather":
            sw.append(("recorded weather agrees" if e.result == MATCH else "recorded weather contradicts the image") + f" ({e.check.replace('recorded ', '')})")
    if sw:
        out.append(sw[0][0].upper() + "; ".join(sw)[1:] + ".")
    return " ".join(out)


def verified(r: Result, rank: int = 1) -> str:
    """Short paragraph from passed data checks only. No model prose, nothing about people."""
    if not r.candidates or rank > len(r.candidates):
        return ""
    c = r.candidates[rank - 1]
    rows = [e for e in r.evidence if rank in e.candidates and e.result in (MATCH, CONFLICT, NOT_FOUND)]
    osm = [e for e in rows if e.engine == "overpass"]
    found = [e for e in osm if e.result == MATCH]
    out = []
    if found:
        named = [f"{e.detail.get('name') or e.clue} ({e.detail['distance_m']} m)" if e.detail.get("distance_m") is not None else e.clue
                 for e in found][:3]
        out.append(f"{len(found)} of {len(osm)} features seen in the image exist in OpenStreetMap within "
                   f"{fmt_radius(c.radius_m).lstrip('±')} of {c.name}: {_join(named)}.")
    elif osm:
        out.append(f"None of {len(osm)} features seen in the image were found in OpenStreetMap near {c.name}.")
    if c.from_gps:
        out.append("EXIF GPS " + ("confirmed by the checks." if c.checks.get("gps") == MATCH else "present, not confirmed by the photo."))
    for e in rows:
        if e.engine == "sun" and e.result == MATCH:
            out.append("Sun position agrees with the shadows.")
            break
    for e in rows:
        if e.engine == "weather":
            out.append("Recorded weather " + ("agrees." if e.result == MATCH else "contradicts the image."))
            break
    if r.verdict == "UNRESOLVED" and out:
        out.append("Not enough to fix the location.")
    return " ".join(out)


def summary(r: Result) -> str:
    """Share-safe text: verdicts, place, coordinates, counts. No image, no faces, no EXIF fields."""
    lines = [f"geosint {r.version}"]
    if r.verdict:
        from geosint import answer

        ans = answer.of(r)
        lines.append(f"Location: {ans.title}" + (f" ({', '.join(ans.chips)})" if ans.chips else ""))
        if ans.how:
            lines.append(ans.how)
        if r.levels:
            lines.append(level_line(r))
        if r.lat is not None:
            lines.append(f"Coordinates: {r.lat:.5f}, {r.lon:.5f}")
    a = r.authenticity
    lines.append(f"File check: {S.verdict_label(a.verdict)}" + (f", {a.generator}" if a.generator else ""))
    if r.time.verdict:
        lines.append(f"Time: {S.verdict_label(r.time.verdict)}, {r.time.check or r.time.window_local}")
    if r.claim:
        lines.append(f"Claim: {S.verdict_label(r.claim.verdict)} ({r.claim.place}{' ' + r.claim.date if r.claim.date else ''})")
        lines += [f"  - {x}" for x in r.claim.reasons[:4]]
    if r.candidates and r.verdict in ("FIXED", "NARROWED"):
        lines.append(candidate(r, 1))
    from geosint import signals

    t = signals.tally(signals.rows(r), 1)
    lines.append(f"Checks: {t['matched']} matched, {t['not_found']} not found, {t['conflicts']} conflicts")
    if r.links.get("openstreetmap") and r.lat is not None:
        lines.append(r.links["openstreetmap"])
    return "\n".join(lines)


def level_line(r) -> str:
    """Country <n>% · City <n>% · Street <n>%, plus the calibration mark."""
    parts = [f"{k.title()} {v['pct']}%" for k, v in r.levels.items()]
    return " · ".join(parts) + ("" if r.calibrated else " (not yet calibrated)")
