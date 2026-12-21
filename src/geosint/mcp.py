"""geosint mcp: the analysis as tools for an AI agent, over the Model Context Protocol.

Transport: stdio, one JSON-RPC 2.0 message per line. Requests are handled one at a time. Nothing but
protocol messages goes to stdout; anything a library prints goes to stderr. Each tool runs the same
analysis as the CLI (faces blurred before any model sees the image) and returns a brief: the answer,
the deciding evidence rows and the path of the evidence image and result.json written for it.

Tools: locate, investigate, region_search, check_claim, capture_time, file_checks, report.
"""

from __future__ import annotations

import contextlib
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from geosint import __version__, config
from geosint.engine import Engine, Options
from geosint.models import CONFLICT, MATCH, Result

PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
EVIDENCE_ROWS = 12  # deciding rows in a brief; result.json has every row

_PATH = {"type": "string", "description": "Image file path or image URL"}
_CTX = {"type": "string", "description": "What is known about the image: source, caption, claimed story. Logged in the report"}
TOOLS: list[dict[str, Any]] = [
    {"name": "locate", "title": "Where was it taken",
     "description": "Geolocate a photo: the place, coordinates with a radius, the level (street, city, country), "
                    "the evidence rows that decided it and the evidence image. Takes from under a minute to several minutes.",
     "inputSchema": {"type": "object", "required": ["path"], "properties": {
         "path": _PATH, "context": _CTX,
         "guess": {"type": "string", "description": "Region or place to search first. Biases the search, never counted as evidence"},
         "when": {"type": "string", "description": "When it was taken, if the file does not say: YYYY-MM-DD HH:MM, +HH:MM for the UTC offset"}}}},
    {"name": "investigate", "title": "Locate, reading every quarter",
     "description": "Like locate, and the model also reads each quarter of the image for small text and distant signs. Slower.",
     "inputSchema": {"type": "object", "required": ["path"], "properties": {"path": _PATH, "context": _CTX,
                                                                          "guess": {"type": "string", "description": "Region or place to search first"}}}},
    {"name": "region_search", "title": "Search a region for the camera point",
     "description": "Run the analysis with region search filters: camera points across a region scored by the clue features "
                    "in view. Returns the search stages with counts and the points kept.",
     "inputSchema": {"type": "object", "required": ["path"], "properties": {
         "path": _PATH,
         "lat": {"type": "number", "description": "Region centre latitude; without it, the best possible place"},
         "lon": {"type": "number", "description": "Region centre longitude"},
         "radius_km": {"type": "number", "description": "Region radius in km"},
         "view_m": {"type": "number", "description": "How far the camera sees, in metres"},
         "min_share": {"type": "number", "description": "Share of the clue features that must be in view, 0 to 1"},
         "keep": {"type": "integer", "description": "Points kept as possible places"},
         "features": {"type": "array", "items": {"type": "string"}, "description": "Map feature keys to use; empty: all from the clues"}}}},
    {"name": "check_claim", "title": "Check a claimed place and date",
     "description": "Is a stated place, and optionally a local date and time, consistent with the image? CONSISTENT, INCONSISTENT or UNVERIFIABLE, with reasons.",
     "inputSchema": {"type": "object", "required": ["path", "place"], "properties": {
         "path": _PATH, "place": {"type": "string", "description": "The claimed place"},
         "date": {"type": "string", "description": "Claimed local date or time: YYYY-MM-DD or YYYY-MM-DDTHH:MM"}, "context": _CTX}}},
    {"name": "capture_time", "title": "When was it taken",
     "description": "The capture time from the file, whether sun and weather at the place agree with it, and the sun band.",
     "inputSchema": {"type": "object", "required": ["path"], "properties": {
         "path": _PATH, "when": {"type": "string", "description": "A time to test when the file has none: YYYY-MM-DD HH:MM[+HH:MM]"}}}},
    {"name": "file_checks", "title": "What the file says about itself",
     "description": "Provenance and metadata only: content credentials, AI generator marks, edit traces, encoder, platform traces. "
                    "No model, no network. Gives no verdict on the pixels.",
     "inputSchema": {"type": "object", "required": ["path"], "properties": {"path": _PATH}}},
    {"name": "report", "title": "Write a report",
     "description": "Write the report of the last analysis of this file in this session (or locate it first): html, json, geojson, kml, png (evidence image) or zip (handover pack).",
     "inputSchema": {"type": "object", "required": ["path", "format"], "properties": {
         "path": _PATH, "format": {"type": "string", "enum": ["html", "json", "geojson", "kml", "png", "zip"]}}}},
]


class ToolError(Exception):
    pass


def out_dir(sha: str) -> Path:
    d = config.data_home() / "mcp" / sha[:16]
    d.mkdir(parents=True, exist_ok=True)
    return d


def brief(r: Result, folder: Path) -> dict[str, Any]:
    """What an agent may say about the result, and the files to cite. Every value comes from the result."""
    from geosint import answer, views
    from geosint.report import write

    ev = write(r, folder / "evidence.png") if r.verdict or r.candidates else None
    res = write(r, folder / "result.json")
    a = answer.of(r, 1)
    cam = views.camera(r, 1) if r.candidates else None
    rows = [e for e in r.evidence if e.result in (MATCH, CONFLICT)][:EVIDENCE_ROWS]
    out: dict[str, Any] = {
        "verdict": r.verdict, "place": r.place, "lat": r.lat, "lon": r.lon, "radius_m": r.radius_m,
        "level": r.level,
        "answer": {"title": a.title, "level": a.level_label, "percent": a.confidence, "how": a.how},
        "camera": {k: cam[k] for k in ("lat", "lon", "radius_m", "heading", "fov") if k in cam} if cam else None,
        "places": [{"rank": i, "name": c.name, "lat": c.lat, "lon": c.lon, "radius_m": c.radius_m, "fit": round(c.score, 3)}
                   for i, c in enumerate(r.candidates[:5], start=1)],
        "evidence": [{"clue": e.clue, "source": e.source, "check": e.check, "result": e.result, "places": e.candidates} for e in rows],
        "file_check": r.authenticity.verdict if r.authenticity else "",
        "time": {"taken": r.time.taken, "verdict": r.time.verdict, "check": r.time.check} if r.time else None,
        "faces_blurred": r.faces,
        "notes": r.notes,
        "evidence_file": str(ev) if ev else None,
        "result_file": str(res),
    }
    if r.claim is not None:
        out["claim"] = {"verdict": r.claim.verdict, "place": r.claim.place, "reasons": r.claim.reasons}
    if r.search:
        out["region_search"] = {k: r.search.get(k) for k in ("lat", "lon", "radius_m", "source", "stages", "points", "stopped") if k in r.search}
    if r.sun_band and not r.sun_band.get("needs_time"):
        out["sun_band"] = {k: v for k, v in r.sun_band.items() if not k.startswith("rects")}
    return out


class Server:
    def __init__(self, cfg: config.Config | None = None, net=None, options: Callable[[Options], Options] = lambda o: o):
        from geosint.net import Net

        self.cfg = cfg or config.load()
        self.net = net or Net(offline=self.cfg.offline, cache_days=self.cfg.cache_days)
        self.options = options  # tests: recorded answers
        self.last: dict[str, Result] = {}

    # -------------------------------------------------------------- analysis
    def _analyse(self, path: str, opts: Options, investigate: bool = False) -> Result:
        from geosint.inputs import resolve

        if not path:
            raise ToolError("path is required")
        try:
            res = resolve(path, self.net)
        except FileNotFoundError as exc:
            raise ToolError(f"no such file: {path}") from exc
        if res.info.media_type != "image":
            raise ToolError(f"not an image: {path}")
        tiles = self.cfg.tiles
        self.cfg.tiles = tiles or investigate
        try:
            self.net.log.clear()
            r = Engine(self.cfg, self.net, None).run(res.path, res.info, self.options(opts))
        finally:
            self.cfg.tiles = tiles
        self.last[res.info.sha256] = r
        return r

    def call(self, name: str, a: dict[str, Any]) -> dict[str, Any]:
        p = str(a.get("path") or "")
        if name in ("locate", "investigate"):
            r = self._analyse(p, Options(context=a.get("context", ""), guess=a.get("guess", ""), when=a.get("when", "")), name == "investigate")
        elif name == "region_search":
            keys = ("lat", "lon", "radius_km", "view_m", "min_share", "keep", "features")
            r = self._analyse(p, Options(search={k: a[k] for k in keys if a.get(k) not in (None, "", [])}))
        elif name == "check_claim":
            if not a.get("place"):
                raise ToolError("place is required")
            r = self._analyse(p, Options(context=a.get("context", ""), claim_place=a["place"], claim_date=a.get("date", ""), mode="claim"))
        elif name == "capture_time":
            r = self._analyse(p, Options(mode="time", when=a.get("when", "")))
        elif name == "file_checks":
            r = self._analyse(p, Options(mode="real"))
            from geosint import views

            fa = views.file_analysis(r)
            folder = out_dir(r.input.sha256)
            from geosint.report import write

            return {"file_check": r.authenticity.verdict, "made_by": fa.get("generator"), "camera": fa.get("camera"), "how_known": fa.get("method"),
                    "checks": {g: [{"what": it["what"], "result": it["result"], "found": it["found"]} for it in items] for g, items in fa["groups"].items()},
                    "notes": r.notes, "result_file": str(write(r, folder / "result.json"))}
        elif name == "report":
            fmt = str(a.get("format") or "")
            if fmt not in ("html", "json", "geojson", "kml", "png", "zip"):
                raise ToolError("format must be html, json, geojson, kml, png or zip")
            from geosint.inputs import resolve
            from geosint.report import write

            sha = resolve(p, self.net).info.sha256 if p else ""
            r = self.last.get(sha) or self._analyse(p, Options())
            f = write(r, out_dir(r.input.sha256) / f"report.{fmt}")
            return {"file": str(f), "format": fmt, "verdict": r.verdict}
        else:
            raise ToolError(f"unknown tool: {name}")
        return brief(r, out_dir(r.input.sha256))

    # -------------------------------------------------------------- protocol
    def handle(self, msg: dict[str, Any]) -> dict[str, Any] | None:
        mid, method = msg.get("id"), msg.get("method")
        if mid is None:  # a notification: nothing to answer
            return None

        def ok(result: dict) -> dict:
            return {"jsonrpc": "2.0", "id": mid, "result": result}

        def err(code: int, text: str) -> dict:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": text}}

        params = msg.get("params") or {}
        if method == "initialize":
            want = params.get("protocolVersion")
            return ok({"protocolVersion": want if want in PROTOCOLS else PROTOCOLS[0],
                       "capabilities": {"tools": {"listChanged": False}},
                       "serverInfo": {"name": "geosint", "title": "geosint - Image Geolocation and Verification", "version": __version__},
                       "instructions": "State only what the tools return. Cite the evidence_file and result_file of each answer. "
                                       "Faces are blurred before any model sees the image; geosint locates places, never people."})
        if method == "ping":
            return ok({})
        if method == "tools/list":
            return ok({"tools": TOOLS})
        if method == "tools/call":
            name = params.get("name")
            if name not in {t["name"] for t in TOOLS}:
                return err(-32602, f"unknown tool: {name}")
            try:
                with contextlib.redirect_stdout(sys.stderr):  # stdout carries the protocol only
                    data = self.call(name, params.get("arguments") or {})
            except ToolError as exc:
                return ok({"content": [{"type": "text", "text": str(exc)}], "isError": True})
            except Exception as exc:  # noqa: BLE001 - the agent sees what went wrong; the server keeps running
                return ok({"content": [{"type": "text", "text": f"{type(exc).__name__}: {str(exc)[:300]}"}], "isError": True})
            return ok({"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False, default=str)}],
                       "structuredContent": json.loads(json.dumps(data, default=str)), "isError": False})
        return err(-32601, f"method not found: {method}")


def serve(stdin=None, stdout=None, server: Server | None = None) -> None:
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    srv = server or Server()
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            reply: dict | None = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        else:
            reply = srv.handle(msg) if isinstance(msg, dict) else {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "invalid request"}}
        if reply is not None:
            stdout.write(json.dumps(reply, default=str) + "\n")  # ASCII: safe on any console code page
            stdout.flush()


def main(argv: list[str]) -> int:
    import argparse

    ap = argparse.ArgumentParser(prog="geosint mcp", description="Serve the geosint tools over the Model Context Protocol (stdio)")
    ap.add_argument("--offline", action="store_true", help="Cache only: no request leaves the machine")
    args = ap.parse_args(argv)
    cfg = config.load()
    cfg.offline = args.offline
    serve(server=Server(cfg))
    return 0
