"""Benchmark scores: distance thresholds, median error, abstention, calibration (ECE), runtime and cost."""

from __future__ import annotations

import statistics
from typing import Any

from geosint.bench.dataset import settings


def within(rows: list[dict], km: float, answered_only: bool = False) -> float | None:
    """Share of images with a reported point within `km`. An image with no point counts as a miss, unless answered_only."""
    pool = [r for r in rows if r.get("error_km") is not None] if answered_only else rows
    if not pool:
        return None
    return sum(1 for r in pool if r.get("error_km") is not None and r["error_km"] <= km) / len(pool)


def ece(pairs: list[tuple[float, bool]], bins: int) -> tuple[float | None, list[dict]]:
    """Expected calibration error and the reliability table: per bin, images, mean stated %, share correct."""
    if not pairs:
        return None, []
    table, total = [], 0.0
    for b in range(bins):
        lo, hi = b / bins, (b + 1) / bins
        sel = [(p, ok) for p, ok in pairs if lo <= p < hi or (b == bins - 1 and p == 1.0)]
        if not sel:
            table.append({"bin": f"{round(lo * 100)}-{round(hi * 100)}%", "n": 0, "stated": None, "correct": None})
            continue
        stated = sum(p for p, _ in sel) / len(sel)
        correct = sum(1 for _, ok in sel if ok) / len(sel)
        total += len(sel) / len(pairs) * abs(stated - correct)
        table.append({"bin": f"{round(lo * 100)}-{round(hi * 100)}%", "n": len(sel), "stated": stated, "correct": correct})
    return total, table


def level_pairs(rows: list[dict], level: str) -> list[tuple[float, bool]]:
    """(stated probability, was it right) for one level. Country: same country; city and street: distance."""
    km = settings()["metrics"]["level_km"]
    out = []
    for r in rows:
        pct = (r.get("levels") or {}).get(level)
        if pct is None or r.get("place_error_km") is None:
            continue
        ok = r.get("place_country") == r["truth_country"] if level == "country" else r["place_error_km"] <= km[level]
        out.append((pct / 100, ok))
    return out


def summarize(rows: list[dict], prices: dict | None = None) -> dict[str, Any]:
    m = settings()["metrics"]
    answered = [r for r in rows if r.get("error_km") is not None]
    errs = sorted(r["error_km"] for r in answered)
    out: dict[str, Any] = {
        "images": len(rows),
        "answered": len(answered),
        "abstained": len(rows) - len(answered),
        "abstention": (len(rows) - len(answered)) / len(rows) if rows else None,
        "within": {str(k): within(rows, k) for k in m["thresholds_km"]},
        "within_answered": {str(k): within(rows, k, True) for k in m["thresholds_km"]},
        "median_km": statistics.median(errs) if errs else None,
        "runtime_s": statistics.mean(r["runtime_s"] for r in rows) if rows else None,
        "runtime_median_s": statistics.median(r["runtime_s"] for r in rows) if rows else None,
    }
    tin = [sum(v[0] for v in (r.get("tokens") or {}).values()) for r in rows]
    tout = [sum(v[1] for v in (r.get("tokens") or {}).values()) for r in rows]
    out["tokens_in"], out["tokens_out"] = (statistics.mean(tin), statistics.mean(tout)) if rows else (None, None)
    out["cost_usd"] = None  # claimed only when every provider used has a configured price
    if prices is not None:  # USD per million tokens, from config [bench.prices.<provider>] = [input, output]
        cost = []
        for r in rows:
            c = 0.0
            for prov, (i, o) in (r.get("tokens") or {}).items():
                pin, pout = prices.get(prov, (None, None))
                if pin is None:
                    c = None
                    break
                c += i / 1e6 * pin + o / 1e6 * pout
            cost.append(c)
        out["cost_usd"] = statistics.mean(cost) if cost and None not in cost else None
    if any(r.get("levels") for r in rows):
        out["calibration"] = {}
        for lv in ("country", "city", "street"):
            e, table = ece(level_pairs(rows, lv), m["bins"])
            out["calibration"][lv] = {"ece": e, "table": table}
    return out


def by(rows: list[dict], key: str, km: float) -> dict[str, dict]:
    """Within-km share and image count per value of `key` (area, continent, text)."""
    groups: dict[str, list[dict]] = {}
    for r in rows:
        groups.setdefault(str(r.get(key, "")), []).append(r)
    return {k: {"n": len(v), "within": within(v, km), "abstention": sum(1 for r in v if r.get("error_km") is None) / len(v)}
            for k, v in sorted(groups.items())}
