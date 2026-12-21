"""Terminal output with rich. Findings only."""

from __future__ import annotations

import os
import time
from pathlib import Path

from rich.console import Console
from rich.padding import Padding
from rich.table import Table
from rich.text import Text

from geosint import __version__
from geosint import strings as S
from geosint.clues import ensemble
from geosint.models import (
    CANT_CHECK,
    CONFLICT,
    CONSISTENT,
    DETECTED,
    EDITED,
    FIXED,
    INCONSISTENT,
    INFO,
    LIKELY_SYNTHETIC,
    MATCH,
    NARROWED,
    NO_SYNTHETIC_SIGNALS,
    NONE,
    NOT_FOUND,
    PLACE_NOT_FOUND,
    SKIP,
    SYNTHETIC_DECLARED,
    TIME_BOUND,
    TIME_CONSISTENT,
    TIME_INCONSISTENT,
    Result,
)

SOFT = "#8b949e"


GOOD = {FIXED, NARROWED, CONSISTENT, NO_SYNTHETIC_SIGNALS, TIME_BOUND, TIME_CONSISTENT}
BAD = {SYNTHETIC_DECLARED, LIKELY_SYNTHETIC, INCONSISTENT, PLACE_NOT_FOUND, TIME_INCONSISTENT}
WARN = {EDITED}

MENU = [
    ("1", "Locate an image", ""),
    ("2", "Verify a claimed place and date", ""),
    ("3", "Check authenticity", ""),
    ("4", "Estimate the capture time", ""),
    ("5", "Analyse a folder", ""),
    ("6", "Model providers and API keys", ""),
    ("7", "Update reference data", ""),
]
KEYS = [("w", "Web console"), ("e", "Export"), ("v", "Verdict guide"), ("h", "Help"), ("q", "Quit")]
PROMPT = "geosint> "

VERDICT_GUIDE = [
    ("Authenticity", [
        (SYNTHETIC_DECLARED, "The file declares AI generation: C2PA, IPTC DigitalSourceType, generator chunks, generator strings or a decoded watermark. Model named when declared."),
        (EDITED, "Edit traces: editor software, C2PA edit actions, XMP history, EXIF thumbnail that no longer matches."),
        (NO_SYNTHETIC_SIGNALS, "Camera metadata present, no declaration, no edit trace. Not a statement that the image is authentic."),
        ("UNDETERMINED", "Metadata stripped or absent. Normal for messenger and social media copies."),
    ]),
    ("Location", [
        (FIXED, "EXIF GPS confirmed by a rare map feature plus one more check, or 3+ map features with specificity 2.0+ within 100 m of one point."),
        (NARROWED, "Map features with specificity 0.7+ found at the best candidate, no sun or weather failure. Or EXIF GPS backed only by weak checks."),
        ("UNRESOLVED", "No candidate passed a specific data check. Model guesses alone never resolve a location."),
        (PLACE_NOT_FOUND, "File declares AI generation, or specific features exist at no candidate."),
    ]),
    ("Time", [(TIME_CONSISTENT, "The sun at the stated capture time matches the shadows: elevation, and azimuth when the camera heading is known."),
              (TIME_INCONSISTENT, "The sun at the stated capture time does not match the shadows."),
              (TIME_BOUND, "No capture time: sun elevation from shadows solved against the date, local time window(s).")]),
    ("Claim", [
        (CONSISTENT, "2+ checks match at the claimed place and time, none conflicts."),
        (INCONSISTENT, "At least one check conflicts: country, EXIF GPS or date, sun, weather."),
        ("UNVERIFIABLE", "Too few checks could run."),
    ]),
]


def style(verdict: str) -> str:
    if verdict in GOOD:
        return "bold green"
    if verdict in BAD:
        return "bold red"
    if verdict in WARN:
        return "bold yellow"
    return "bold"


# Banner, yarGen style: small slant wordmark, the dot of the i is a red ping.
ART = r"""
                              __
    ___ ____ ___  ___ (●)__  / /_
   / _ `/ -_) _ \(_-</ / _ \/ __/
   \_, /\__/\___/___/_/_//_/\__/
  /___/  Image Geolocation and Verification  v{version}
"""
PING = "#FF4D4D"
PING_RING = "#8A2A2E"
PING_DIM = "#5A1C1F"


def author_line() -> str:
    return "         Benjamin Ferlauto"


def _ping_line(line: str, dot: str) -> Text:
    a, b = line.split("(●)")
    return Text.assemble(a, ("(", PING_RING), ("●", dot), (")", PING_RING), b)


def animate(console: Console, plain: bool = False) -> bool:
    return (console.is_terminal and not console.no_color and not plain
            and os.environ.get("GEOSINT_NO_ANIM", "") != "1" and "NO_COLOR" not in os.environ)


BAR_WIDTH = 40
STEP_STYLE = {"waiting": "dim", "running": "bold", "done": "green", "skipped": "dim", "timed out": "yellow", "failed": "red"}


class Steps:
    """The analysing screen in a terminal: the step list, updated in place.

    Where the terminal cannot redraw (piped output, --plain) each step is printed once, when it ends.
    Use as the engine's progress callback inside a `with` block.
    """

    def __init__(self, console: Console, name: str, plain: bool = False):
        from geosint import steps

        self.console, self.name = console, name
        self.board = steps.Board()
        self.live = None
        self.inplace = console.is_terminal and not plain
        self._printed: set[str] = set()

    def render(self):
        from rich.console import Group

        from geosint import steps

        t = Table.grid(padding=(0, 2))
        t.add_column(width=1)
        t.add_column(min_width=17, no_wrap=True)
        t.add_column(ratio=1, no_wrap=True, overflow="ellipsis")
        t.add_column(justify="right", no_wrap=True)
        for row in self.board:
            style = STEP_STYLE[row.state]
            t.add_row(Text(steps.MARK[row.state], style=style), Text(row.label, style="" if row.state != "waiting" else "dim"),
                      Text(row.line() or (S.STEP_STATE[row.state] if row.state in ("timed out", "failed") else ""), style=SOFT),
                      Text(steps.clock(row.elapsed()), style=SOFT))
        pct = self.board.percent()
        filled = round(pct * BAR_WIDTH / 100)
        bar = Text.assemble(("█" * filled, "cyan"), ("░" * (BAR_WIDTH - filled), "dim"), f"  {pct}%")
        return Padding(Group(Text.assemble((S.ANALYSING, "bold"), "  ", (self.name, SOFT)), t, bar), (0, 0, 0, 2))

    def __enter__(self):
        if self.inplace:
            from rich.live import Live

            self.live = Live(get_renderable=self.render, console=self.console, refresh_per_second=4)
            self.live.start()
        else:
            self.console.print(f"  {S.ANALYSING}  {self.name}", highlight=False)
        return self

    def __exit__(self, *exc) -> None:
        self.board.finish()
        if self.live is not None:
            self.live.stop()
        else:
            for row in self.board:
                self._line(row)

    def _line(self, row) -> None:
        from geosint import steps

        if row.key in self._printed or row.state in ("waiting", "running", "skipped"):
            return
        self._printed.add(row.key)
        self.console.print(f"  {steps.MARK[row.state]} {row.label:<17} {row.line() or S.STEP_STATE[row.state]}  {steps.clock(row.seconds)}".rstrip(),
                           highlight=False)

    def __call__(self, engine: str, state: str, detail: str = "") -> None:
        self.board.update(engine, state, detail)


def timings(r: Result, console: Console) -> None:
    """--debug: how long each step of the analysis took, in the order it ran."""
    from geosint import steps

    t = Table.grid(padding=(0, 2))
    t.add_column(no_wrap=True)
    t.add_column(justify="right", no_wrap=True)
    t.add_column(no_wrap=True)
    total = 0.0
    for step, seconds, how in r.timings:
        total += seconds
        t.add_row(step, f"{seconds:.2f} s", how if how != "done" else "")
    live = sum(1 for q in r.requests if not q.get("cached"))
    t.add_row("requests", str(len(r.requests)), f"{live} sent, {len(r.requests) - live} from cache")
    t.add_row("sum of steps", steps.clock(total), "steps that run at the same time count once each")
    console.print(Padding(Text("TIMINGS", style="bold"), (1, 0, 0, 2)))
    console.print(Padding(t, (0, 0, 0, 2)))
    from geosint.clues import local

    calls = local.debug_lines()
    plans = [x for x in r.log if x.startswith("local model")]
    if calls or plans:
        console.print(Padding(Text("LOCAL MODEL", style="bold"), (1, 0, 0, 2)))
        for x in plans + calls:
            console.print(Padding(Text(x), (0, 0, 0, 2)))


def banner(console: Console, plain: bool = False) -> None:
    """Blank line, wordmark, tagline with the version, author line, blank line. The ping blinks twice in a live terminal."""
    lines = ART.strip("\n").replace("{version}", __version__).split("\n")
    console.print()
    for line in lines:
        if "(●)" not in line:
            console.print(Text(line), highlight=False)
            continue
        if animate(console, plain):
            for dot in (PING, PING_DIM, PING, PING_DIM):
                console.print(_ping_line(line, dot), end="", highlight=False)
                console.file.flush()
                time.sleep(0.15)
                console.file.write("\r")
        console.print(_ping_line(line, PING), highlight=False)
    console.print(Text(author_line()), highlight=False)
    console.print()


def menu(console: Console, export: bool = False) -> None:
    """The options and the footer. [e] Export shows only once there is a result to save."""
    for key, label, *_ in MENU:
        console.print(Text.assemble("  ", f"[{key}] ", label), highlight=False)
    footer = [f"[{k}] {label}" for k, label in KEYS if export or k != "e"]
    console.print(Text("  " + "    ".join(footer)), highlight=False)
    console.print()


def loaded(info, path, console: Console) -> None:
    t = Text("  loaded  ", style="dim")
    t.append(info.name or Path(str(path)).name, style="bold")
    t.append(f"  {info.format or info.media_type}  {info.width}x{info.height}  {_size(info.size)}", style="")
    t.append(f"\n          {path}", style="dim")
    t.append(f"\n          sha256 {info.sha256}", style="dim")
    if info.source_page:
        t.append(f"\n          page {info.source_page}", style="dim")
    if info.source_url:
        t.append(f"\n          from {info.source_url}", style="dim")
    console.print(t, highlight=False, soft_wrap=True)


def _size(n: int) -> str:
    return f"{n / 1048576:.1f} MB" if n >= 1048576 else f"{n / 1024:.0f} KB"


def _section(console: Console, title: str, note: str = "") -> None:
    t = Text("\n  ")
    t.append(title, style="bold")
    if note:
        t.append(f"  {note}", style="dim")
    console.print(t)


def _result_text(res: str) -> Text:
    return Text(res, style={MATCH: "bold green", CONFLICT: "bold red", DETECTED: "bold yellow", NOT_FOUND: "dim", CANT_CHECK: "dim",
                            NONE: "dim", SKIP: "dim", INFO: "dim"}.get(res, ""))


def headline(r: Result) -> Table:
    t = Table.grid(padding=(0, 2))
    t.add_column(style="bold", no_wrap=True, min_width=9)
    t.add_column(no_wrap=True)
    t.add_column(overflow="fold")
    if r.verdict:
        from geosint import answer

        ans = answer.of(r)
        t.add_row("WHERE", Text(ans.title, style=style(r.verdict)), Text(" · ".join(ans.chips) or ans.how, style="dim"))
    a = r.authenticity
    parts = [x for x in (a.generator, a.method if a.verdict in (SYNTHETIC_DECLARED, EDITED, "UNDETERMINED") else "", a.camera,
                         ) if x]
    t.add_row("REAL", Text(a.verdict, style=style(a.verdict)), " | ".join(parts))
    if a.also:
        t.add_row("", Text("also " + ", ".join(a.also), style="yellow"), "")
    if r.time.verdict or r.time.taken or r.time.date:
        tm = r.time
        word = f"{tm.verdict} {tm.capture_local or tm.window_local}".strip() if tm.verdict else (tm.taken or "no date")
        from geosint.provenance.timeline import label

        why = tm.check or (f"{label(tm.taken_source)}, no shadow to test it against the sun" if tm.taken else "the file states no date")
        if not tm.verdict and tm.taken:
            word = tm.taken
        if tm.file_check:
            why += f"; {tm.file_check}"
        t.add_row("WHEN", Text(word, style=style(tm.verdict)), Text(why, style="dim"))
    if r.claim:
        t.add_row("CLAIM", Text(r.claim.verdict, style=style(r.claim.verdict)), f"{r.claim.place}" + (f" {r.claim.date}" if r.claim.date else ""))
    return t


def _short_time(s: str) -> str:
    if len(s) >= 16 and s[4] == ":":
        return s[:10].replace(":", "-") + " " + s[11:16]
    return s


def authenticity_table(r: Result, console: Console) -> None:
    rows = r.authenticity.checks or r.authenticity.signals
    _section(console, "AUTHENTICITY")
    t = Table(box=None, padding=(0, 1), pad_edge=False, show_header=False, show_edge=False)
    t.add_column("", width=3)
    t.add_column(width=5, no_wrap=True)
    t.add_column(min_width=28, max_width=34, overflow="fold")
    t.add_column(style="dim", no_wrap=True, max_width=20)
    t.add_column(overflow="fold")
    for e in rows:
        t.add_row("", _result_text(e.result), e.clue, e.source, e.check)
    for e in r.authenticity.signals:
        if e.result == DETECTED and e.source.startswith("PNG"):
            t.add_row("", "", Text("  " + e.clue, style="yellow"), e.source, e.check)
    console.print(t)



def notes(r: Result, console: Console) -> None:
    items = []
    if r.faces:
        items.append(f"{r.faces} face{'s were' if r.faces != 1 else ' was'} found and blurred in every output.")
    if r.guess:
        items.append(f"Your location guess ({r.guess}) was used to focus the search. It does not count as a check.")
    items += r.notes[:6]
    if items:
        _section(console, "NOTES")
        for n in items:
            console.print(Padding(Text(n, style="dim"), (0, 0, 0, 3)))


TOP_SIGNALS = 6
NARROW = 80


def _link(label: str, url: str, plain: bool) -> Text:
    """OSC 8 hyperlink where the terminal supports it; the label alone in plain mode."""
    return Text(label, style="" if plain else f"underline #94a3b8 link {url}")


def result_panel(r: Result, narrow: bool = False):
    """The only box: verdict and level, place, radius, per-level percentages, then File check, Time, Checks."""
    from rich import box
    from rich.panel import Panel

    from geosint import answer, signals

    a = answer.of(r)
    head = Text()
    if r.verdict:
        head.append(a.title, style="bold")
        if a.located:
            head.append("   " + " · ".join(a.chips), style=style(r.verdict))
    lines = [head]
    if r.verdict and a.how:
        lines.append(Text(a.how, style="dim"))
    if a.counts:
        lines.append(Text(a.counts, style="dim"))
    if r.levels:
        lv = Text()
        for k, v in r.levels.items():
            lv.append(f"{S.LEVEL[k]} ", style="dim")
            lv.append(f"{v.get('pct', 0)}%", style="bold" if v.get("passed") else "")
            lv.append("   ")
        lines.append(lv)
    a, tm = r.authenticity, r.time
    tl = signals.tally(signals.rows(r)) if r.candidates else {"matched": 0, "not_found": 0, "conflicts": 0}
    n = tl["matched"] + tl["not_found"] + tl["conflicts"]
    t_word = (S.verdict_label(tm.verdict) if tm.verdict else "") or tm.taken or S.NO_DATE
    checks = S.tally(tl["matched"], tl["not_found"], tl["conflicts"]) if n else S.NO_CHECKS_WORD
    inline = Text()
    for label, word, st in ((S.FILE_CHECK, S.verdict_label(a.verdict), style(a.verdict)), (S.TIME, t_word, style(tm.verdict)),
                            (S.CHECKS, checks, "")):
        inline.append(f"{label} ", style="dim")
        inline.append(word, style=st or "bold")
        inline.append("   " if not narrow else "\n")
    lines.append(inline)
    if not n and (r.no_checks or not r.candidates):
        lines.append(Text(S.NO_CHECKS.format(why=r.no_checks or S.NO_PLACE), style="dim"))
    body = Text("\n").join(lines)
    return Panel(body, title="RESULT", title_align="left", box=box.ROUNDED, padding=(0, 1), expand=not narrow)


def findings(r: Result, console: Console, show_export: bool = True, verbose: bool = False) -> None:
    from geosint import signals

    plain = bool(console.no_color)
    narrow = console.width < NARROW
    console.print()
    console.print(Padding(result_panel(r, narrow), (0, 1)))
    sm = r.summary or {}
    if sm.get("sentences"):
        _section(console, S.SUMMARY_HEADING, S.SUMMARY_TITLE.format(n=sm.get("checks", 0)).split(" · ", 1)[1]
                 + ("" if sm.get("source") == "ai" else S.SUMMARY_TEMPLATE))
        console.print(Padding(Text(" ".join(sm["sentences"])), (0, 3)))
    c = r.candidates[0] if r.candidates else None
    spots = signals.where(r)
    if spots:
        _section(console, "LOCATION")
        wide = max(len(k) for k, _ in spots)
        for k_, v_ in spots:
            console.print(Padding(Text.assemble((f"{k_:<{wide}}  ", "dim"), (v_, "bold" if k_ == S.F_COORDS else "")), (0, 3)))
    if c is not None and r.verdict in ("FIXED", "NARROWED") and r.lat is not None:
        loc = Text()
        links = r.links or c.links
        for i, (label, k) in enumerate((("Google Maps", "google_maps"), ("OpenStreetMap", "openstreetmap"), ("Street View", "street_view"))):
            if links.get(k):
                if i:
                    loc.append(" · ", style="dim")
                loc.append_text(_link(label, links[k], plain))
        console.print(Padding(loc, (0, 3)))
    rows = signals.rows(r)
    found = sorted(signals.checked(rows), key=signals.strength) if r.candidates else []
    if found:
        _section(console, S.HOW_FOUND.upper())
        t = Table(box=None, padding=(0, 1), pad_edge=False, show_header=False, show_edge=False, expand=True)
        t.add_column(min_width=3, no_wrap=True, style="dim")
        t.add_column(overflow="ellipsis", no_wrap=True, ratio=1)
        t.add_column(no_wrap=True, justify="right")
        shown = found if verbose else found[:TOP_SIGNALS]
        for x in shown:
            o = signals.at(x, 1)
            line = Text(x["what"])
            line.append(f" → {o['text']}" + (f", {o['source']}" if o["source"] and o["result"] == MATCH else ""), style="dim")
            t.add_row(x["id"], line, _result_text(o["result"]))
        console.print(Padding(t, (0, 0, 0, 2)))
        if len(found) > len(shown):
            console.print(Padding(Text(f"+{len(found) - len(shown)} more (-v)", style="dim"), (0, 3)))
    n_un, why, _ = signals.cant_check(rows)
    if n_un:
        console.print(Padding(Text(S.CANT_CHECK_LINE.format(n=n_un) + (f" ({why})" if verbose else ""), style="dim"), (0, 3)))
    others = [(i, x) for i, x in enumerate(r.candidates[:6], start=1) if (i > 1 or r.verdict not in ("FIXED", "NARROWED")) and x.score >= 0.05]
    if others:
        _section(console, S.OTHER_PLACES.upper() if r.verdict in ("FIXED", "NARROWED") else S.POSSIBLE_PLACES.upper(), S.FIT_NOTE)
        t = Table(box=None, padding=(0, 1), pad_edge=False, show_header=False, show_edge=False)
        t.add_column(width=3, justify="right", style="dim")
        t.add_column(overflow="ellipsis", no_wrap=True, max_width=40)
        t.add_column(justify="right", no_wrap=True)
        if not narrow:
            t.add_column(no_wrap=True, style="cyan")
            t.add_column(style="dim", overflow="ellipsis", no_wrap=True)
        for i, x in others:
            pct = round(x.score * 100)
            cells = [str(i), x.name, f"{pct}%"]
            if not narrow:
                tl = signals.tally(rows, i)
                cells += ["█" * max(1, pct // 10) + "░" * (10 - max(1, pct // 10)),
                          S.tally(tl["matched"], tl["not_found"], tl["conflicts"]) + " · " + S.SUGGESTED_BY.format(who=ensemble.suggested(x))]
            t.add_row(*cells)
        console.print(Padding(t, (0, 0, 0, 2)))
    notes(r, console)
    if show_export:
        console.print(Padding(Text(S.FOOTER, style="dim"), (1, 2, 0, 2)))


def authenticity_detail(r: Result, console: Console) -> None:
    console.print()
    console.print(Padding(headline(r), (0, 2)))
    authenticity_table(r, console)
    if r.metadata:
        _section(console, "METADATA")
        t = Table(box=None, padding=(0, 1), pad_edge=False, show_header=False, show_edge=False)
        t.add_column("", width=3)
        t.add_column(style="dim", min_width=22, no_wrap=True)
        t.add_column(overflow="fold")
        for k, v in r.metadata.items():
            t.add_row("", k, str(v))
        console.print(t)
    notes(r, console)


def time_detail(r: Result, console: Console) -> None:
    _section(console, "TIME")
    t = Table.grid(padding=(0, 2))
    t.add_column(style="dim", min_width=12)
    t.add_column(overflow="fold")
    tm = r.time
    t.add_row("verdict", Text(tm.verdict, style=style(tm.verdict)) if tm.verdict else Text("not bound", style="dim"))
    if tm.check:
        t.add_row("check", Text(tm.check))
    if tm.window_local:
        t.add_row("shadows fit", Text(tm.window_local))
    t.add_row("date", f"{tm.date or 'unknown'}" + (f" ({tm.date_source})" if tm.date_source else ""))
    if tm.utc_offset:
        t.add_row("utc offset", tm.utc_offset)
    if tm.sun_azimuth is not None:
        t.add_row("sun at capture", f"azimuth {tm.sun_azimuth:.0f}°, elevation {tm.sun_elevation:.0f}°")
    t.add_row("method", tm.method or "no date and no measurable shadow")
    console.print(Padding(t, (0, 5)))


def verdict_guide(console: Console) -> None:
    for section, items in VERDICT_GUIDE:
        console.print(f"\n[bold]{section}[/bold]")
        g = Table.grid(padding=(0, 2))
        g.add_column(no_wrap=True, min_width=22)
        g.add_column()
        for v, text in items:
            g.add_row(Text(v, style=style(v)), text)
        console.print(g)
