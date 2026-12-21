"""Re-record the test-case cache (tests/cases/cache): live Nominatim, Photon, Overpass, Open-Meteo, Commons and OSM tiles.

    python scripts/record_cases.py            # all cases
    python scripts/record_cases.py claim      # one case, keep the rest
    python scripts/record_cases.py --resume claim synthetic   # finish a failed run from cache.new

Records into cache.new, retries cases whose Overpass calls failed, and replaces the recorded cache
only when every case recorded clean. Run rarely; respect the services' usage policies.
"""

import os
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "tests" / "cases" / "cache"
sys.path.insert(0, str(ROOT / "tests"))
STAGE = CACHE.with_name("cache.new")
ATTEMPTS = 6
WAIT_S = 120

if __name__ == "__main__":
    only = [a for a in sys.argv[1:] if not a.startswith("-")]
    resume = "--resume" in sys.argv  # keep a partial cache.new from a failed run, record only the named cases
    if STAGE.exists() and not resume:
        shutil.rmtree(STAGE)
    if only and CACHE.exists() and not STAGE.exists():
        shutil.copytree(CACHE, STAGE)
    os.environ["GEOSINT_CACHE_DIR"] = str(STAGE)

    import cases

    from geosint import config, report
    from geosint.net import Net

    cfg = config.load()
    cfg.keys.clear()  # case clue sets are fixtures; never call a model while recording
    net = Net(cache_root=STAGE / "http", cache_days=100000)
    out = ROOT / "geosint-out" / "record"
    clean = True
    for case in cases.CASES:
        if only and case.name not in only:
            continue
        for attempt in range(1, ATTEMPTS + 1):
            print(f"== {case.name} (attempt {attempt})", flush=True)
            r = cases.run_case(case, net, cfg, progress=lambda e, s, d: print(f"   {e:<16} {s:<5} {d}", flush=True))
            failed = [n for n in r.notes if n.startswith("overpass") or "HTTP 5" in n or "timed out" in n]
            print(f"   {r.verdict} {r.radius_m} {r.place} | {r.authenticity.verdict}" + (f" | claim {r.claim.verdict}" if r.claim else ""), flush=True)
            if not failed:
                break
            print(f"   failed: {failed}; retry in {WAIT_S} s", flush=True)
            time.sleep(WAIT_S)
        else:
            clean = False
        report.write_all(r, out / case.name)
    if not clean:
        sys.exit(f"not all cases recorded clean; bundled cache unchanged, partial recording in {STAGE}")
    if CACHE.exists():
        shutil.rmtree(CACHE)
    STAGE.rename(CACHE)
    print(f"cache: {sum(1 for _ in CACHE.rglob('*') if _.is_file())} files, {sum(p.stat().st_size for p in CACHE.rglob('*') if p.is_file()) // 1024} KB")
