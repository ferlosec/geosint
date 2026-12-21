"""Render docs/images/ from the recorded test cases: terminal PNGs and web console panels. No network
except the map tiles the browser loads for the web console screenshots.

    python scripts/screenshots.py            # terminal and web
    python scripts/screenshots.py terminal   # terminal only

Web screenshots need Playwright with Chromium (pip install playwright; playwright install chromium).
"""

from __future__ import annotations

import os
import re
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from rich.console import Console
from rich.text import Text

sys.path.insert(0, str(Path(__file__).resolve().parent))
import termshot  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
import cases  # noqa: E402

from geosint import config, tui  # noqa: E402
from geosint.net import Net  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "images"
WIDTH = 124
PORT = 8799


def term(name: str, draw) -> None:
    c = Console(record=True, width=WIDTH, force_terminal=True, color_system="truecolor", highlight=False)
    draw(c)
    termshot.render(c, OUT / f"term-{name}.png")
    print(OUT / f"term-{name}.png")


def terminal() -> None:
    cfg = config.load()
    cfg.keys.clear()
    cfg.offline = True
    net = Net(offline=True, fixtures=cases.CACHE / "http")
    res = {c.name: cases.run_case(c, net, cfg) for c in cases.CASES}

    def menu(c):
        tui.banner(c, plain=True)
        tui.menu(c)
        c.print(Text(tui.PROMPT, style=tui.SOFT))

    term("menu", menu)

    def street(c):
        c.print("[dim]$ geosint street.jpg[/dim]")
        r = res["street"]
        tui.loaded(r.input, r.input.path.replace(str(ROOT) + os.sep, ""), c)
        tui.findings(r, c, show_export=False)

    term("locate", street)

    def claim(c):
        case = next(k for k in cases.CASES if k.name == "claim")
        c.print(f'[dim]$ geosint {case.file} --claim "{case.claim_place}" --date {case.claim_date}[/dim]')
        tui.findings(res["claim"], c, show_export=False)

    term("claim", claim)

    def synthetic(c):
        c.print("[dim]$ geosint synthetic.png --real[/dim]")
        tui.authenticity_detail(res["synthetic"], c)

    term("real", synthetic)


def _wait(port: int, timeout: float = 60) -> None:
    end = time.time() + timeout
    while time.time() < end:
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.5)
    raise SystemExit("web console did not start")


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def web() -> None:
    """One PNG per console state and per advanced view the recorded cases have data for. A view the data does
    not support has no tab, so it has no screenshot either."""
    from playwright.sync_api import sync_playwright

    env = dict(os.environ)
    tmp = tempfile.mkdtemp(prefix="geosint-shots-")
    env.update(GEOSINT_CONFIG_DIR=tmp, OLLAMA_HOST="http://127.0.0.1:9")
    for k in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        env.pop(k, None)
    env["GEOSINT_DATA_DIR"] = tmp
    env["GEOSINT_SHOT_PACE"] = "0.15"
    proc = subprocess.Popen([sys.executable, str(ROOT / "scripts" / "recorded_web.py"), str(PORT)], env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    done: set[str] = set()
    try:
        _wait(PORT)
        with sync_playwright() as p:
            b = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist"])
            pg = b.new_page(viewport={"width": 1600, "height": 1000}, device_scale_factor=1)

            def shot(name: str, full: bool = False) -> None:
                if name not in ("evidence", "photo", "palette", "keys"):
                    pg.mouse.move(700, 28)  # an empty part of the header: no hover highlight in the picture
                    time.sleep(0.3)
                pg.screenshot(path=str(OUT / f"web-{name}.png"), full_page=full)
                print(OUT / f"web-{name}.png")

            def home() -> None:
                pg.goto(f"http://127.0.0.1:{PORT}/")
                pg.wait_for_selector("text=Drop, paste or browse")
                time.sleep(1)

            def analyse(file: str, live: bool = False) -> None:
                pg.locator("input[type=file]").first.set_input_files(str(cases.FILES / file))
                time.sleep(1.5)
                pg.get_by_role("button", name="Analyse").click()
                if live:  # recorded runs are quick: catch a frame while the steps still run
                    for _ in range(1200):
                        if pg.locator("text=/^Cancel/").count() and pg.locator("text=/clue box/").count():
                            shot("analysing")
                            break
                        time.sleep(0.05)
                pg.wait_for_selector(".gs-foot >> text=Export report", timeout=180000)
                time.sleep(5)  # map tiles

            def key(k: str, wait: float = 1.0) -> None:
                pg.keyboard.press(k)
                time.sleep(wait)

            def views(case: str) -> None:
                tabs = pg.locator(".vtabs [role=tab]")
                names = [tabs.nth(i).inner_text().strip() for i in range(tabs.count())]
                for name in names:
                    if name == "Answer" or slug(name) in done:
                        continue
                    pg.locator(".vtabs").get_by_role("tab", name=name, exact=True).click()
                    time.sleep(3 if name == "Possible area" else 1.5)
                    shot(f"view-{slug(name)}")
                    done.add(slug(name))
                pg.locator(".vtabs").get_by_role("tab", name="Answer", exact=True).click()
                time.sleep(3)

            def ctrl(name: str, wait: float) -> None:
                pg.locator(".ctrl").get_by_role("button", name=name, exact=True).click()
                time.sleep(wait)

            home()
            shot("empty")
            pg.get_by_role("button", name="Keys and models").click()
            time.sleep(2)
            shot("setup")
            key("Escape")

            analyse("street.jpg", live=True)
            shot("result")
            pg.locator(".crow").first.click()  # linked highlighting: the clue's row, box, line and label
            time.sleep(1)
            shot("evidence")
            pg.locator(".crow").first.click()
            ctrl("Map", 4)
            shot("map")
            ctrl("3D", 10)
            shot("3d")
            ctrl("Street", 8)
            shot("street")
            ctrl("Satellite", 3)
            key("p", 2)
            shot("photo")
            key("Escape")
            key("Control+k")
            pg.keyboard.type("exp")
            time.sleep(0.8)
            shot("palette")
            key("Escape")
            key("?")
            shot("keys")
            key("Escape")
            pg.locator(".tile").nth(1).click()
            time.sleep(1)
            pg.locator(".gs-panel").screenshot(path=str(OUT / "web-time.png"))
            print(OUT / "web-time.png")
            views("street")
            pg.locator(".vtabs").get_by_role("tab", name="File", exact=True).click()
            time.sleep(1.5)
            pg.get_by_role("button", name="Noise", exact=True).click()
            pg.wait_for_selector('[role=dialog][aria-label="Noise"] img', timeout=60000)
            time.sleep(2)
            shot("pixels")
            key("Escape")
            pg.locator(".vtabs").get_by_role("tab", name="Sun and shadows", exact=True).click()
            time.sleep(1.5)
            pg.get_by_role("button", name="Show on the map").click()
            time.sleep(2)
            time.sleep(4)
            shot("sun-band")

            for case in ("skyline.jpg", "claim.jpg"):
                home()
                analyse(case)
                if case == "skyline.jpg":
                    shot("skyline")
                views(case)
            pg.get_by_role("button", name="Cases").click()
            time.sleep(2)
            shot("cases")
            b.close()
    finally:
        proc.terminate()
        proc.wait(10)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    terminal()
    if "terminal" not in sys.argv[1:]:
        web()


if __name__ == "__main__":
    main()
