"""Batch: folder in, per-item reports and a summary table out."""

from __future__ import annotations

import csv
from pathlib import Path

from jinja2 import Environment, select_autoescape

from geosint import report
from geosint.engine import Engine, Options
from geosint.geo import fmt_radius
from geosint.inputs import describe, expand_dir
from geosint.models import Result

SUMMARY = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>geosint batch</title>
<style>body{font:14px/1.4 -apple-system,"Segoe UI",Helvetica,Arial,sans-serif;max-width:1180px;margin:24px auto;padding:0 20px}
h1{font:700 20px ui-monospace,Menlo,Consolas,monospace;letter-spacing:2px}table{border-collapse:collapse;width:100%}
th{text-align:left;border-bottom:1px solid #222;padding:5px}td{border-bottom:1px solid #e1e4e8;padding:5px;vertical-align:top}
.mono{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:12px}</style></head><body>
<h1>GEOSINT batch</h1><p>{{ rows|length }} files</p><table>
<tr><th>File</th><th>Location</th><th>Place</th><th>Authenticity</th><th>Time</th><th>SHA-256</th></tr>
{% for r in rows %}<tr><td><a href="{{ r.dir }}/report.html">{{ r.name }}</a></td><td>{{ r.verdict }} {{ r.radius }}</td><td>{{ r.place }}</td>
<td>{{ r.auth }}</td><td>{{ r.time }}</td><td class="mono">{{ r.sha[:16] }}</td></tr>{% endfor %}
</table></body></html>"""


def row(r: Result, name: str, sub: str) -> dict:
    return {
        "name": name,
        "dir": sub,
        "verdict": r.verdict,
        "radius": fmt_radius(r.radius_m),
        "place": r.place,
        "auth": r.authenticity.verdict + (f" ({r.authenticity.generator})" if r.authenticity.generator else ""),
        "time": f"{r.time.verdict} {r.time.capture_local or r.time.window_local}".strip(),
        "sha": r.input.sha256,
    }


def run(directory: Path, out: Path, engine: Engine, opts: Options, on_item=None) -> list[dict]:
    return run_items([(f, describe(f)) for f in expand_dir(directory)], out, engine, opts, on_item)


def run_items(items: list, out: Path, engine: Engine, opts: Options, on_item=None) -> list[dict]:
    """Analyse (path, InputInfo) pairs; per-image reports plus summary.html and summary.csv in `out`."""
    rows = []
    for i, (f, info) in enumerate(items, start=1):
        name = info.name or f.name
        sub = f"{i:03d}-{Path(name).stem}"[:60]
        engine.net.log.clear()
        r = engine.run(f, info, opts)
        report.write_all(r, out / sub, offline=engine.cfg.offline)
        rows.append(row(r, name, sub))
        if on_item:
            on_item(i, len(items), f, r)
    out.mkdir(parents=True, exist_ok=True)
    env = Environment(autoescape=select_autoescape(default=True))
    (out / "summary.html").write_text(env.from_string(SUMMARY).render(rows=rows), "utf-8")
    with (out / "summary.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["name", "verdict", "radius", "place", "auth", "time", "sha", "dir"])
        w.writeheader()
        w.writerows(rows)
    return rows
