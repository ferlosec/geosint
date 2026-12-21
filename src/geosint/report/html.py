"""report.html: Jinja2, inline CSS, images embedded, no scripts."""

from __future__ import annotations

from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from geosint.geo import fmt_radius
from geosint.models import (
    CONSISTENT,
    EDITED,
    FIXED,
    INCONSISTENT,
    LIKELY_SYNTHETIC,
    NARROWED,
    NO_SYNTHETIC_SIGNALS,
    PLACE_NOT_FOUND,
    SYNTHETIC_DECLARED,
    Result,
)
from geosint.report import annotate, maps, sundiagram

_env = Environment(
    loader=FileSystemLoader(Path(__file__).parent / "templates"),
    autoescape=select_autoescape(["html"]),
    trim_blocks=True,
    lstrip_blocks=True,
)

ORDER = {"MATCH": 0, "CONFLICT": 1, "NOT FOUND": 2, "CAN'T CHECK": 3, "INFO": 4, "SKIP": 5}


def cls(result: str) -> str:
    """CSS class of an outcome: letters only."""
    return "".join(ch for ch in str(result) if ch.isalpha())


_env.filters["cls"] = cls


def css_class(verdict: str) -> str:
    if verdict in (FIXED, NARROWED, CONSISTENT, NO_SYNTHETIC_SIGNALS):
        return "good"
    if verdict in (SYNTHETIC_DECLARED, LIKELY_SYNTHETIC, INCONSISTENT, PLACE_NOT_FOUND):
        return "bad"
    if verdict in (EDITED,):
        return "mid"
    return ""


def render(r: Result, offline: bool = False, extra_tiles: Path | None = None) -> str:
    """The report: the same answer, photo with boxes, map, evidence and views as the web console, readable printed."""
    from geosint import answer, signals, views
    from geosint import strings as S
    from geosint.clues import ensemble
    from geosint.web import OUTCOME_HEX, matched_text, tiles_for

    a = answer.of(r)
    rows = signals.rows(r)
    boxes, _ = annotate.clue_boxes(r)
    img = annotate.annotated(r)
    map_png = maps.render(r, offline=offline, extra_tiles=extra_tiles) if r.candidates else None
    evidence = [e for e in r.evidence if e.engine != "clues"]
    evidence.sort(key=lambda e: (e.engine == "provenance", ORDER.get(e.result, 9)))
    found = [{"id": x["id"], "what": x["what"], "result": signals.outcome(x, 1), "matched": matched_text(x, 1)}
             for x in sorted(signals.checked(rows), key=signals.strength)] if r.candidates else []
    n_cant, why_cant, _ = signals.cant_check(rows)
    tone = {x["id"]: signals.outcome(x, 1) for x in rows}
    summary_html = _summary(r.summary.get("sentences") or [], tone, OUTCOME_HEX)
    sk = views.skyline(r)
    return _env.get_template("report.html").render(
        r=r, a=a, S=S, evidence=evidence, found=found, n_cant=n_cant, why_cant=why_cant,
        level_tone=answer.LEVEL_TONE.get(a.level, "none"),
        claim_tone={"CONSISTENT": "match", "INCONSISTENT": "conflict"}.get(r.claim.verdict, "none") if r.claim else "",
        tiles=tiles_for(r, 1 if r.candidates else 0, rows), c1=r.candidates[0] if r.candidates and a.located else None,
        others=[(i, c) for i, c in enumerate(r.candidates[:8], start=1) if i > 1 or not a.located],
        suggested=ensemble.suggested, summary_html=summary_html,
        photo_caption=f"{S.count(len(boxes), 'clue box', 'clue boxes')} · {S.count(r.faces, 'face', 'faces')} hidden",
        hex=OUTCOME_HEX, tone_of={"MATCH": "match", "CONFLICT": "conflict"},
        fmt_radius=fmt_radius, label=S.verdict_label, means=S.verdict_means,
        image_uri=annotate.to_data_uri(img), map_uri=annotate.png_uri(map_png) if map_png else "",
        heat=views.heat(r) if r.candidates else None, comparisons=views.comparisons(r), skyline=sk,
        skyline_svg=views.skyline_svg(sk) if sk else "", sun_svg=sundiagram.svg(r, dark=False), weather=views.weather(r),
        agreement=views.agreement(r),
        links=(("Open in maps", "google_maps"), ("OpenStreetMap", "openstreetmap"), ("Street view", "street_view"), ("3D", "google_earth_3d")),
    )


def _summary(sentences: list[str], tone: dict[str, str], hexes: dict[str, str]) -> str:
    import html as htmlmod
    import re

    out = []
    for snt in sentences[:4]:
        e = htmlmod.escape(snt)
        out.append(re.sub(r"\[(C\d+)\]", lambda m: f'<span class="ctag"><i style="background:{hexes.get(tone.get(m.group(1), ""), "#9ca3af")}"></i>{m.group(1)}</span>', e))
    return " ".join(out)
