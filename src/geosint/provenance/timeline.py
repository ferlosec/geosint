"""Every date and time a file carries, and whether they agree with each other.

Sources: EXIF DateTimeOriginal / DateTimeDigitized / DateTime with OffsetTime*, EXIF GPS date and time
(always UTC), XMP and IPTC creation dates, and capture timestamps in file names (data/filename_dates.toml).
A file date is a claim made by the file, not proof: the cross-checks only say whether the claims agree.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from geosint import refdata
from geosint.models import CONFLICT, INFO, MATCH, Evidence

TAKEN, DIGITISED, MODIFIED, GPS_UTC, NAMED = "taken", "digitised", "modified", "gps", "file name"
AGREE_S = 120  # two "taken" stamps further apart than this disagree
MAX_OFFSET = timedelta(hours=14)
_DT = re.compile(r"(\d{4})[:-](\d{2})[:-](\d{2})(?:[ T](\d{2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?)?\s*(Z|[+-]\d{2}:?\d{2})?")


@dataclass
class Stamp:
    kind: str  # taken, digitised, modified, gps, file name
    field: str  # where it was read, e.g. EXIF:DateTimeOriginal
    local: datetime  # naive wall-clock time as written (UTC for gps)
    offset: timedelta | None = None  # UTC offset when the file states one
    has_time: bool = True

    @property
    def utc(self) -> datetime | None:
        if self.kind == GPS_UTC:
            return self.local
        return self.local - self.offset if self.offset is not None else None

    def text(self) -> str:
        t = self.local.strftime("%Y-%m-%d %H:%M" if self.has_time else "%Y-%m-%d")
        if self.kind == GPS_UTC:
            return t + " UTC"
        return t + (f" {_fmt(self.offset)}" if self.offset is not None else "")


@dataclass
class Timeline:
    stamps: list[Stamp] = field(default_factory=list)
    checks: list[Evidence] = field(default_factory=list)

    @property
    def best(self) -> Stamp | None:
        """The capture time to use: a taken stamp first, then digitised, file name, GPS."""
        for kind in (TAKEN, DIGITISED, NAMED, GPS_UTC):
            for s in self.stamps:
                if s.kind == kind and s.has_time:
                    return s
        return next((s for s in self.stamps if s.kind != MODIFIED), None)

    @property
    def offset(self) -> timedelta | None:
        """UTC offset stated by the file, or derived from GPS UTC time against the local capture time."""
        b = self.best
        if b is not None and b.offset is not None:
            return b.offset
        return self.gps_offset

    @property
    def gps_offset(self) -> timedelta | None:
        gps = next((s for s in self.stamps if s.kind == GPS_UTC and s.has_time), None)
        local = next((s for s in self.stamps if s.kind == TAKEN and s.has_time), None)
        if gps is None or local is None:
            return None
        diff = local.local - gps.local
        q = timedelta(minutes=15 * round(diff.total_seconds() / 900))
        return q if abs(q) <= MAX_OFFSET and abs((diff - q).total_seconds()) <= 600 else None

    @property
    def disagree(self) -> bool:
        return any(c.result == CONFLICT for c in self.checks)


def name(s: Stamp) -> str:
    """Which date and where it was read: "taken (EXIF)", "digitised (EXIF)", "file name"."""
    where = label(s.field)
    if s.kind == NAMED:
        return where
    if s.kind == GPS_UTC:
        return "GPS clock"
    return f"{s.kind} ({where.replace('camera ', '').strip('()') if where.startswith('camera') else where})"


def label(fld: str) -> str:
    """Plain name for where a date was read."""
    if fld.startswith("EXIF:GPS"):
        return "GPS clock"
    if fld.startswith("EXIF:"):
        return "camera (EXIF)"
    if fld.startswith(("XMP:", "IPTC:")):
        return fld.split(":", 1)[0]
    return fld


def _fmt(off: timedelta) -> str:
    m = int(off.total_seconds() // 60)
    return f"UTC{'+' if m >= 0 else '-'}{abs(m) // 60:02d}:{abs(m) % 60:02d}"


def parse(text: str) -> tuple[datetime, timedelta | None, bool] | None:
    m = _DT.search(str(text or ""))
    if not m:
        return None
    y, mo, d, h, mi, s, tz = m.groups()
    try:
        dt = datetime(int(y), int(mo), int(d), int(h or 0), int(mi or 0), int(s or 0))
    except ValueError:
        return None
    if dt.year < 1900:
        return None
    off = None
    if tz == "Z":
        off = timedelta(0)
    elif tz:
        sign = -1 if tz[0] == "-" else 1
        digits = tz[1:].replace(":", "")
        off = sign * timedelta(hours=int(digits[:2]), minutes=int(digits[2:]))
    return dt, off, h is not None


def _gps_time(gps: dict) -> datetime | None:
    date, tm = gps.get("GPSDateStamp"), gps.get("GPSTimeStamp")
    if not date or not tm:
        return None
    p = parse(str(date).replace(":", "-") + " 00:00")
    if not p:
        return None
    try:
        h, m, s = (float(x) for x in tm)
    except (TypeError, ValueError):
        return None
    return p[0] + timedelta(hours=h, minutes=m, seconds=int(s))


def collect(md, name: str = "") -> Timeline:
    tl = Timeline()
    ex = md.exif

    def add(kind: str, fld: str, value, offset_text=None) -> None:
        p = parse(value)
        if not p:
            return
        dt, off, has_time = p
        if off is None and offset_text:
            q = parse("2000-01-01 00:00 " + str(offset_text).strip())
            off = q[1] if q else None
        if not any(s.kind == kind and s.local == dt for s in tl.stamps):
            tl.stamps.append(Stamp(kind, fld, dt, off, has_time))

    add(TAKEN, "EXIF:DateTimeOriginal", ex.get("DateTimeOriginal"), ex.get("OffsetTimeOriginal"))
    add(DIGITISED, "EXIF:DateTimeDigitized", ex.get("DateTimeDigitized"), ex.get("OffsetTimeDigitized"))
    add(MODIFIED, "EXIF:DateTime", ex.get("DateTime"), ex.get("OffsetTime"))
    for k, kind in (("exif:DateTimeOriginal", TAKEN), ("photoshop:DateCreated", TAKEN), ("xmp:CreateDate", DIGITISED),
                    ("xmp:ModifyDate", MODIFIED), ("xmp:MetadataDate", MODIFIED)):
        for v in md.xmp.get(k, [])[:1]:
            add(kind, f"XMP:{k}", v)
    if md.iptc.get("DateCreated"):
        d = md.iptc["DateCreated"]
        t = md.iptc.get("TimeCreated", "")
        iso = f"{d[:4]}-{d[4:6]}-{d[6:8]}" + (f" {t[:2]}:{t[2:4]}:{t[4:6]}{t[6:]}" if len(t) >= 6 else "")
        add(TAKEN, "IPTC:DateCreated", iso)
    g = _gps_time(md.gps or {})
    if g is not None:
        tl.stamps.append(Stamp(GPS_UTC, "EXIF:GPSDateStamp/GPSTimeStamp", g, timedelta(0)))
    for pat in refdata.load("filename_dates.toml").get("pattern", []):
        m = re.search(pat["regex"], name or "")
        if m:
            parts = m.groupdict()
            iso = f"{parts['y']}-{parts['mo']}-{parts['d']}"
            if parts.get("h"):
                iso += f" {parts['h']}:{parts['mi']}:{parts.get('s') or '00'}"
            add(NAMED, f"file name ({pat['name']})", iso)
            break
    tl.checks = _cross_checks(tl)
    return tl


def _cross_checks(tl: Timeline) -> list[Evidence]:
    rows: list[Evidence] = []
    taken = [s for s in tl.stamps if s.kind == TAKEN and s.has_time]
    first = taken[0] if taken else tl.best
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    def row(clue: str, check: str, result: str) -> None:
        rows.append(Evidence(clue, "file dates", check, result, engine="timeline"))

    for s in tl.stamps:
        if (s.utc or s.local) > now + timedelta(days=1):
            row(f"{name(s)} {s.text()}", "date is in the future", CONFLICT)
    for s in taken[1:]:
        gap = abs((s.local - taken[0].local).total_seconds())
        row(f"{name(s)} ({s.field}) vs {name(taken[0])}", f"{s.text()} vs {taken[0].text()}" + (", agree" if gap <= AGREE_S else ", disagree"),
            MATCH if gap <= AGREE_S else CONFLICT)
    if taken:
        for s in tl.stamps:
            if s.kind in (DIGITISED, NAMED) and s.has_time:
                gap = abs((s.local - taken[0].local).total_seconds())
                if gap <= AGREE_S:
                    row(f"{name(s)} vs {name(taken[0])}", f"{s.text()} vs {taken[0].text()}, agree", MATCH)
                else:  # a scan or a renamed copy can differ; a day or more apart is a contradiction
                    row(f"{name(s)} vs {name(taken[0])}", f"{s.text()} vs {taken[0].text()}, disagree",
                        CONFLICT if gap >= 86400 else INFO)
    if first is not None and first.kind != MODIFIED:
        for s in tl.stamps:
            if s.kind == MODIFIED and s.local < first.local - timedelta(seconds=AGREE_S):
                row(f"{name(s)} {s.text()}", f"saved before it was taken ({first.text()}, {name(first)})", CONFLICT)
    gps = next((s for s in tl.stamps if s.kind == GPS_UTC), None)
    if gps is not None and taken:
        off = tl.gps_offset
        if off is None:
            row("GPS time vs camera time", f"{gps.text()} vs {taken[0].text()}: no valid time zone between them", CONFLICT)
        elif taken[0].offset is not None:
            ok = abs((off - taken[0].offset).total_seconds()) <= 900
            row("GPS time vs camera time zone", f"GPS gives {_fmt(off)}, file states {_fmt(taken[0].offset)}", MATCH if ok else CONFLICT)
        else:
            row("GPS time vs camera time", f"GPS UTC and camera clock give {_fmt(off)}", INFO)
    return rows
