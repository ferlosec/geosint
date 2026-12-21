"""Command line and interactive menu."""

from __future__ import annotations

import argparse
import hashlib
import mimetypes
import sys
from pathlib import Path

import httpx
from rich.console import Console
from rich.padding import Padding
from rich.prompt import Prompt
from rich.table import Table
from rich.text import Text

from geosint import __version__, config, inputs, pages, refdata, report, tui
from geosint.clues import providers as prov
from geosint.engine import Engine, Options
from geosint.models import Result
from geosint.net import Net, OfflineMiss

HELP_EXAMPLES = """Examples:
  Geolocate an image
    geosint photo.jpg

  Geolocate an image from a URL and save an HTML report and the JSON result
    geosint https://example.org/photo.jpg -o report.html -o result.json

  Verify a claimed location and time
    geosint photo.jpg --claim "<city>, <CC>" --date <YYYY-MM-DDTHH:MM>

  Check a file for AI generation and editing traces only
    geosint photo.jpg --real

  Analyse all images in a folder
    geosint --batch ./case-0412

  Start the web console
    geosint --web
"""


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="geosint",
        description=f"geosint v{__version__} - Image Geolocation and Verification",
        epilog=HELP_EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("target", nargs="?", help="Image file, image URL or web page URL (starts the menu if omitted)")

    g = p.add_argument_group("Analysis")
    g.add_argument("-i", "--image", metavar="IMG", default="", help="Image file, image URL or web page URL (same as the positional target)")
    g.add_argument("--context", metavar="TEXT", default="",
                   help="What is known about the image (source, caption, claimed story). Passed to the models and logged in the report")
    g.add_argument("--guess", metavar="PLACE", default="",
                   help="Region or place to search first. Biases the search for possible places, never counted as evidence")
    g.add_argument("--when", metavar="TIME", default="",
                   help="When the photo was taken, if the file does not say: YYYY-MM-DD HH:MM, add +HH:MM for the UTC offset. Draws the sun band")
    g.add_argument("--claim", metavar="PLACE", default="", help="Verify the image against a claimed location")
    g.add_argument("--date", metavar="DATE", default="",
                   help="Claimed date or time for --claim: YYYY-MM-DD or YYYY-MM-DDTHH:MM, local time at the claimed place")
    g.add_argument("--investigate", action="store_true",
                   help="Investigate mode: the model also reads each quarter of the image for small details. Slower")
    g.add_argument("--real", action="store_true",
                   help="Authenticity check only: provenance, AI generation and editing traces. No model, no network")
    g.add_argument("--time", action="store_true", help="Capture time check only: time window from shadow length and the capture date")
    g.add_argument("--batch", metavar="DIR", help="Analyse all images in a folder, write per-image reports and a summary")
    g.add_argument("--pick", metavar="N", default="",
                   help="Target is a web page: analyse image N of the page, or 'a' for all of them as a batch")

    g = p.add_argument_group("Output")
    g.add_argument("--json", action="store_true", help="Print the full result as JSON to stdout")
    g.add_argument("-o", "--output", action="append", default=[], metavar="FILE",
                   help="Write a report: .html, .json, .geojson, .kml, .png for the evidence image, or .zip for the handover pack. Can be used multiple times")
    g.add_argument("--out-dir", metavar="DIR", default="geosint-out", help="Output folder for --batch (default: ./geosint-out)")

    g = p.add_argument_group("Providers and Network")
    g.add_argument("--providers", metavar="LIST", default="",
                   help="Model providers to use, comma-separated: " + ", ".join(config.provider_ids())
                   + " (default: a local ollama when it runs, plus every provider with a key, at the same time)")
    g.add_argument("--api-key", metavar="KEY", default="",
                   help="API key for this run, used by the first provider in --providers (default: gemini). Overrides env and config, never stored")
    g.add_argument("--model", metavar="NAME", default="",
                   help="Model for the first provider in --providers (default: gemini). Without it, the provider's models are listed and tested and the fastest that passes runs")
    g.add_argument("--sensitive", action="store_true",
                   help="Only providers whose terms say inputs are not used for training, and local models")
    g.add_argument("--offline", action="store_true", help="Use cached responses only, send no network requests")
    g.add_argument("--timeout", metavar="SECONDS", type=float, default=0.0,
                   help="Stop the analysis after this many seconds and report the checks that did not run (default: no limit)")

    g = p.add_argument_group("Web Console")
    g.add_argument("--web", action="store_true", help="Start the web console and open it in the browser")
    g.add_argument("--host", metavar="ADDR", default="127.0.0.1", help="Listen address (default: 127.0.0.1)")
    g.add_argument("--port", type=int, default=8765, help="Listen port (default: 8765)")

    g = p.add_argument_group("Other")
    g.add_argument("--plain", action="store_true", help="No colour, no animation")
    g.add_argument("-v", "--verbose", action="store_true", help="Every signal, the full input path or URL")
    g.add_argument("--debug", action="store_true",
                   help="Print how long each step took and, per local model call, num_ctx, num_predict, image tokens, tokens generated and tokens per second")
    g.add_argument("--open", action="store_true", help="Open the result in the web console afterwards")
    g.add_argument("--update", action="store_true", help="Update reference data: generator signatures and the country knowledge base")
    g.add_argument("--version", action="version", version=f"geosint v{__version__}")
    return p


class App:
    def __init__(self, args: argparse.Namespace, console: Console):
        self.args = args
        self.console = console
        self.cfg = config.load()
        self.cfg.offline = args.offline
        if getattr(args, "investigate", False):
            self.cfg.tiles = True
        self.cfg.sensitive = self.cfg.sensitive or bool(getattr(args, "sensitive", False))
        first = (args.providers.split(",")[0].strip() if args.providers else "") or "gemini"
        if args.api_key:
            if first == "ollama":
                raise SystemExit("geosint: --api-key does not apply to ollama")
            self.cfg.keys[first] = args.api_key
        if args.model:
            self.cfg.models[first] = args.model
        names = [x.strip() for x in args.providers.split(",") if x.strip()] if args.providers else None
        if names:
            bad = set(names) - set(config.provider_ids())
            if bad:
                raise SystemExit(f"Unknown provider: {', '.join(sorted(bad))}")
        self.provider_names = names
        self.net = Net(offline=args.offline, cache_days=self.cfg.cache_days)
        self.last: Result | None = None

    # -- progress ----------------------------------------------------------
    def progress(self, status):
        def cb(engine: str, state: str, detail: str) -> None:
            if state == "run":
                status.update(f"[bold]{engine}[/bold] {detail}")
            elif state == "error":
                self.console.print(f"  [red]{engine:<18}[/red] {detail}", highlight=False)
            elif state in ("done", "skip"):
                self.console.print(f"  [dim]{engine:<18} {detail}[/dim]", highlight=False)

        return cb

    def engine(self, status=None) -> Engine:
        return Engine(self.cfg, self.net, self.progress(status) if status else None, self.provider_names)

    def run(self, target: str, opts: Options, pick: str = "") -> Result | None:
        try:
            with self.console.status("Loading input"):
                res = inputs.resolve(target, self.net)
            if res.info.media_type != "image":
                ctype = mimetypes.guess_type(res.info.name)[0] or "unknown"
                self.console.print(f"  [red]Not an image (content-type: {ctype})[/red]")
                return None
            return self.analyse(res, opts)
        except pages.WebPage as wp:
            return self.page(wp.page, opts, pick)
        except pages.NotImage as exc:
            self.console.print(f"  [red]{exc}[/red]")
            return None
        except FileNotFoundError as exc:
            self.console.print(f"  [red]File not found:[/red] {exc}")
            return None
        except (ValueError, OSError) as exc:
            self.console.print(f"  [red]Cannot load input:[/red] {exc}")
            return None
        except httpx.HTTPError as exc:
            self.console.print(f"  [red]Could not download:[/red] {str(exc).splitlines()[0][:200]}")
            return None
        except OfflineMiss as exc:
            self.console.print(f"  [red]Offline mode, response not in cache:[/red] {exc}")
            return None

    def analyse(self, res, opts: Options) -> Result | None:
        tui.loaded(res.info, Path(res.path).resolve(), self.console)
        opts.timeout = max(0.0, getattr(self.args, "timeout", 0.0) or 0.0)
        self.need_local_model()
        try:
            self.net.log.clear()
            if getattr(self.args, "json", False):
                r = self.engine().run(res.path, res.info, opts)
            else:
                with tui.Steps(self.console, res.info.name or Path(res.path).name, plain=self.args.plain) as shown:
                    r = Engine(self.cfg, self.net, shown, self.provider_names).run(res.path, res.info, opts)
                if getattr(self.args, "debug", False):
                    tui.timings(r, self.console)
        except FileNotFoundError as exc:
            self.console.print(f"  [red]File not found:[/red] {exc}")
            return None
        except (ValueError, OSError) as exc:
            self.console.print(f"  [red]Cannot load input:[/red] {exc}")
            return None
        except httpx.HTTPError as exc:
            self.console.print(f"  [red]Could not download:[/red] {str(exc).splitlines()[0][:200]}")
            return None
        except OfflineMiss as exc:
            self.console.print(f"  [red]Offline mode, response not in cache:[/red] {exc}")
            return None
        self.last = r
        return r

    def page(self, page, opts: Options, pick: str = "") -> Result | None:
        """A page URL: list its images, analyse the one picked, or all of them as a batch."""
        self.console.print("  That's a web page, not an image.")
        self.console.print(f"  [dim]{page.title or page.url}[/dim]", highlight=False)
        if not page.images:
            self.console.print("  [red]No images on the page[/red]")
            return None
        for i, im in enumerate(page.images, start=1):
            self.console.print(f"  [{i:>2}] {im.width}x{im.height}  {_size(im.size):>8}  {im.format:<5} {im.name}  [dim]{im.via}[/dim]", highlight=False)
        choice = pick.strip().lower()
        if not choice:
            if not sys.stdin.isatty():
                return None
            choice = self.ask("Image (number, a for all)").lower()
        if choice in ("a", "all"):
            self.page_batch(page, opts)
            return None
        if not choice.isdigit() or not 1 <= int(choice) <= len(page.images):
            self.console.print(f"  [red]No such image:[/red] {choice}")
            return None
        im = page.images[int(choice) - 1]
        return self.analyse(inputs.save(im.data, im.url, name=im.name, source_page=page.url), opts)

    def page_batch(self, page, opts: Options) -> None:
        from urllib.parse import urlparse

        from geosint import batch

        items = []
        for im in page.images:
            res = inputs.save(im.data, im.url, name=im.name, source_page=page.url)
            items.append((res.path, res.info))
        out = Path(self.args.out_dir) / f"page-{urlparse(page.url).hostname or 'page'}-{hashlib.sha256(page.url.encode()).hexdigest()[:8]}"
        self.batch_table(lambda engine, on_item: batch.run_items(items, out, engine, Options(context=opts.context, guess=opts.guess), on_item), out)

    def show(self, r: Result, mode: str, menu: bool = False) -> None:
        if mode == "real":
            tui.authenticity_detail(r, self.console)
        elif mode == "time":
            tui.findings(r, self.console, show_export=False)
            tui.time_detail(r, self.console)
        else:
            tui.findings(r, self.console, show_export=menu, verbose=getattr(self.args, "verbose", False))

    def export(self, r: Result, outs: list[str]) -> bool:
        ok = True
        for o in outs:
            path = Path(inputs.clean_arg(o)).expanduser()
            try:
                report.write(r, path, offline=self.cfg.offline)
            except (ValueError, OSError) as exc:
                self.console.print(f"  [red]Report not written:[/red] {exc}")
                ok = False
                continue
            self.console.print(f"  Saved {path}")
        return ok

    # -- menu actions ---------------------------------------------------------
    def ask(self, label: str, default: str = "") -> str:
        return Prompt.ask(f"  {label}", default=default, show_default=bool(default), console=self.console).strip()

    def locate(self, target: str = "") -> None:
        target = target or self.ask("Image file or URL")
        if not target:
            return
        r = self.run(target, Options())
        if r:
            self.show(r, "locate", menu=True)

    def claim(self) -> None:
        target = self.ask("Path or URL")
        place = self.ask("Claimed place")
        date = self.ask("Claimed date")
        if target and place:
            r = self.run(target, Options(claim_place=place, claim_date=date, mode="claim"))
            if r:
                self.show(r, "locate", menu=True)

    def real(self) -> None:
        target = self.ask("Path or URL")
        if target:
            r = self.run(target, Options(mode="real"))
            if r:
                self.show(r, "real")

    def time_check(self) -> None:
        target = self.ask("Path or URL")
        if target:
            r = self.run(target, Options(mode="time"))
            if r:
                self.show(r, "time")

    def batch(self, directory: str = "", out_dir: str = "") -> None:
        from geosint import batch

        directory = directory or self.ask("Folder")
        if not directory:
            return
        d = Path(inputs.clean_arg(directory)).expanduser()
        if not d.is_dir():
            self.console.print(f"  [red]Not a folder:[/red] {d}")
            return
        out = Path(out_dir or self.args.out_dir) / f"batch-{d.name}"
        self.batch_table(lambda engine, on_item: batch.run(d, out, engine, Options(), on_item), out)

    def batch_table(self, job, out: Path) -> None:
        t = Table(box=None, padding=(0, 2), header_style="bold")
        for col in ("#", "File", "Location", "Place", "Authenticity"):
            t.add_column(col)
        with self.console.status("Batch") as status:
            def on_item(i, n, f, r):
                status.update(f"{i}/{n} {f.name}")
                t.add_row(str(i), r.input.name or f.name, f"[{tui.style(r.verdict)}]{r.verdict}[/]", r.place, f"[{tui.style(r.authenticity.verdict)}]{r.authenticity.verdict}[/]")

            rows = job(self.engine(status), on_item)
        self.console.print(t)
        self.console.print(f"  {len(rows)} images analysed, summary: {out / 'summary.html'}")

    def need_local_model(self) -> None:
        """Ollama is the default model: when it runs without a model that reads images, offer one before the analysis."""
        if getattr(self.args, "json", False) or not sys.stdin.isatty() or self.cfg.offline:
            return
        named = self.provider_names or self.cfg.providers
        if named and "ollama" not in named:
            return
        if not prov.find_ollama(self.cfg) or self.cfg.models.get("ollama"):
            return
        from geosint import hardware
        from geosint.clues import local

        have, hw = prov.ollama_vision(self.cfg), hardware.detect()
        if not have or (hw.vram_gb and not hardware.light(hw, local.spec(self.cfg, have[0]).size / 1e9)):
            self.local_model()  # none installed, or every one is heavier than the GPU budget: offer a lighter one

    def local_model(self, first: bool = False) -> None:
        """Show this machine, the suggested local model, and download it only if the analyst says yes."""
        from geosint import hardware
        from geosint import strings as S

        hw = hardware.detect()
        self.console.print(f"  {S.HW_LINE.format(hw=hw.line())}", highlight=False)
        where = prov.find_ollama(self.cfg)
        if not where:
            self.console.print(f"  [dim]{S.HW_NO_OLLAMA}[/dim]")
            return
        self.console.print(f"  {S.OLLAMA_FOUND.format(where=where, url=self.cfg.ollama_url)}", highlight=False)
        have = prov.ollama_vision(self.cfg)
        choice = hardware.recommend(self.net, hw)
        if choice is None:
            self.console.print(f"  [dim]{S.HW_NONE}[/dim]")
            return
        from geosint.clues import local

        if have and hardware.light(hw, local.spec(self.cfg, have[0]).size / 1e9):
            self.console.print(f"  {S.HW_HAVE.format(model=prov._base(have[0]))}", highlight=False)
            return
        if have:
            self.console.print(f"  {S.HW_HEAVY.format(model=prov._base(have[0]))}", highlight=False)
        self.console.print(f"  {S.HW_SUGGEST.format(model=choice.model, size=choice.size_gb, speed=choice.speed)}", highlight=False)
        if not sys.stdin.isatty():
            return
        if Prompt.ask(f"  {S.HW_ASK.format(model=choice.model, size=choice.size_gb)}", choices=["y", "n"], default="n", console=self.console) != "y":
            return
        with self.console.status(S.PULLING.format(model=choice.model, pct=0)) as status:
            why = hardware.pull(self.cfg, choice.model, lambda d, t, _s: status.update(
                S.PULLING.format(model=choice.model, pct=round(100 * d / t) if t else 0)))
        self.console.print(f"  {S.PULLED.format(model=choice.model)}" if not why else f"  [red]{S.PULL_FAILED.format(why=why)}[/red]", highlight=False)

    def providers_screen(self) -> None:
        from geosint import strings as S
        from geosint.clues import catalog

        t = Table(box=None, padding=(0, 2), header_style="bold")
        for col in ("Provider", "Cost", "Key", "Model", "Sensitive mode", "Data use"):
            t.add_column(col)
        active = prov.configured(self.cfg)
        for p in catalog.all_providers():
            if p.api == "ollama":
                key = "local"
            else:
                key = self.cfg.masked(p.id) + f" [dim]{p.env[0]}[/dim]"
            model = self.cfg.models.get(p.id) or (catalog.recall(p.id, self.cfg, offline=True).get("ranked") or [{}])[0].get("model", "")
            status = "[green]on[/green]" if p.id in active else ""
            t.add_row(f"{p.label} {status}", p.cost, key, model or "[dim]chosen by test[/dim]",
                      "stays on" if p.private else "[dim]off[/dim]", f"[dim]{p.terms}[/dim]")
        self.console.print(t)
        mode = "  [bold]Sensitive mode[/bold] on" if self.cfg.sensitive else ""
        self.console.print(f"\n  [bold]Active[/bold]  {prov.stack(self.cfg)}{mode}", highlight=False)
        self.local_model()
        self.console.print(f"\n  [bold]Keys[/bold]  [dim]{S.KEYS_NOTE}[/dim]", highlight=False)
        k = Table(box=None, padding=(0, 2), show_header=False)
        for name, env, adds, where in S.KEYS_INFO:
            k.add_row(env, "[green]set[/green]" if self.cfg.key(name) else "[dim]not set[/dim]", adds, f"[dim]{where}[/dim]")
        for p in catalog.all_providers():
            if p.api != "ollama":
                k.add_row(p.env[0], "[green]set[/green]" if self.cfg.key(p.id) else "[dim]not set[/dim]", p.adds, f"[dim]{p.signup} ({p.cost})[/dim]")
        self.console.print(Padding(k, (0, 0, 0, 2)))
        names = [p.id for p in catalog.all_providers() if p.api != "ollama"] + [n for n, *_ in S.KEYS_INFO]
        name = self.ask(f"Set key ({', '.join(names)})")
        if name in names:
            value = Prompt.ask("  Key", password=True, console=self.console).strip()
            if value:
                self.cfg.keys[name] = value
                if Prompt.ask("  Save to ~/.config/geosint/config.toml", choices=["y", "n"], default="n", console=self.console) == "y":
                    where = config.save_key(name, value)
                    self.console.print(f"  Key for {name} saved to {where} ({self.cfg.masked(name)})")
                else:
                    self.console.print(f"  Key for {name} set for this session only ({self.cfg.masked(name)})")

    def update(self) -> None:
        from geosint import update

        with self.console.status("Updating reference data"):
            done = update.run(log=lambda s: self.console.print(f"[dim]{s}[/dim]", highlight=False))
        refdata.clear()
        self.console.print(f"  Updated {len(done)} files, reference data from {refdata.data_date()}")

    def export_last(self) -> None:
        if not self.last:
            self.console.print("  No result to export yet. Analyse an image first")
            return
        name = self.ask("Report file (.html, .json, .geojson, .kml or .zip)", "report.html")
        self.export(self.last, [name])

    def web(self, result: Result | None = None) -> None:
        from geosint import web

        web.main(host=self.args.host, port=self.args.port, cfg=self.cfg, provider_names=self.provider_names, show=True,
                 preload=result)

    def open_last(self) -> None:
        if not self.last:
            self.console.print("  No result to open yet. Analyse an image first")
            return
        self.web(self.last)

    def help(self) -> None:
        self.console.print(build_parser().format_help(), highlight=False)

    def first_run(self) -> None:
        """Once per installation: suggest a local model for this machine. Nothing is downloaded without a yes."""
        mark = config.config_dir() / "first-run"
        if mark.exists() or not sys.stdin.isatty() or self.cfg.offline:
            return
        try:
            mark.parent.mkdir(parents=True, exist_ok=True)
            mark.write_text("1", "utf-8")
        except OSError:
            return
        self.local_model(first=True)
        self.console.print()

    def loop(self) -> None:
        tui.banner(self.console, plain=self.args.plain)
        self.first_run()
        actions = {
            "1": self.locate, "2": self.claim, "3": self.real, "4": self.time_check, "5": self.batch,
            "6": self.providers_screen, "7": self.update, "w": self.web, "e": self.export_last, "o": self.open_last,
            "v": lambda: tui.verdict_guide(self.console), "h": self.help,
        }
        while True:
            tui.menu(self.console, export=self.last is not None)
            try:
                choice = self.console.input(Text(tui.PROMPT, style=tui.SOFT)).strip()
            except (EOFError, KeyboardInterrupt):
                self.console.print()
                return
            if choice.lower() in ("q", "quit", "exit"):
                return
            try:
                if choice.lower() in actions:
                    actions[choice.lower()]()
                    continue
                target = inputs.clean_arg(choice)
                if inputs.is_url(target) or Path(target).expanduser().is_file():
                    self.locate(target)
                elif target:
                    self.console.print(f"  [red]Unknown option or file not found:[/red] {target}")
            except KeyboardInterrupt:
                self.console.print("  [dim]Cancelled[/dim]")
            except Exception as exc:  # noqa: BLE001 - report and stay at the prompt
                self.console.print(f"  [red]Error:[/red] {exc}")


def _size(n: int) -> str:
    return f"{n / 1048576:.1f} MB" if n >= 1048576 else f"{n / 1024:.0f} KB"


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["mcp"] and not Path("mcp").is_file():
        from geosint import mcp

        return mcp.main(argv[1:])
    if argv[:1] == ["doctor"] and not Path("doctor").is_file():
        from geosint import doctor

        return doctor.main(argv[1:])
    if argv[:1] == ["bench"] and not Path("bench").is_file():
        from geosint.bench import cli as bench_cli

        return bench_cli.main(argv[1:])
    args = build_parser().parse_args(argv)
    if args.image and args.target and args.image != args.target:
        build_parser().error("give the image once: positional target or --image")
    args.target = args.target or args.image
    for stream in (sys.stdout, sys.stderr):  # redirected output on Windows defaults to cp1252
        if hasattr(stream, "reconfigure") and (stream.encoding or "").lower().replace("-", "") != "utf8":
            stream.reconfigure(encoding="utf-8", errors="replace")
    console = Console(highlight=False, no_color=args.plain or None)
    if args.json:
        console = Console(stderr=True, highlight=False, no_color=args.plain or None)
    app = App(args, console)
    if args.update:
        app.update()
        return 0
    if args.web:
        app.web()
        return 0
    if args.batch:
        app.batch(args.batch, args.out_dir)
        return 0
    if not args.target:
        if not sys.stdin.isatty():
            build_parser().print_usage()
            return 2
        app.loop()
        return 0
    bad = [o for o in args.output if Path(o).suffix.lower() not in report.FORMATS]
    if bad:
        console.print(f"[red]Unsupported report format:[/red] {', '.join(bad)} (use {', '.join(report.FORMATS)})")
        return 2
    mode = "real" if args.real else "time" if args.time else "claim" if args.claim else "locate"
    if args.date and not args.claim:
        console.print("[red]--date needs --claim[/red]")
        return 2
    opts = Options(context=args.context, guess=args.guess, claim_place=args.claim, claim_date=args.date, mode=mode, when=args.when)
    r = app.run(args.target, opts, pick=args.pick)
    if r is None:
        return 1
    if args.json:
        from geosint.report import exports

        print(exports.to_json(r))
    else:
        app.show(r, mode)
    if args.output and not app.export(r, args.output):
        return 1
    if args.open:
        app.web(r)
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
