"""A series: a folder of finished shorts with a list in it (index.csv) that gives each one its number, title, theme,
the day and time to post it, and the description, tags and hashtags to upload it with.

    No,Suggested date,Day,Time (Bangladesh),Theme,Title,Video file,Thumbnail file,Length (s),Description,Tags,Hashtags
    1,2026-12-19,Sat,20:00,Repentance,Keep Falling Into the Same Sin?,001-tawbah.mp4,001-tawbah.jpg,61,"You sin…",…

Exported Items shows such a folder as a plan and a calendar; Platforms fills the upload form from its line. Only the
columns with a video file and a title are needed; the rest is used when it is there. The list is read again when it
changes, and never written."""

import csv
import io
import logging
import re
import threading
import unicodedata
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

log = logging.getLogger("series")

LIST_NAMES = ("index.csv", "plan.csv", "series.csv", "posting-plan.csv")
LONGEST = 2_000_000  # bytes: a list of a few hundred shorts is a few hundred KB

# a heading as written (lowercase, without what is in brackets) -> what it is
COLUMNS = {
    "no": "number", "#": "number", "number": "number", "nr": "number",
    "title": "title",
    "theme": "theme", "topic": "theme", "category": "theme",
    "suggested date": "date", "date": "date", "post date": "date", "publish date": "date",
    "time": "time", "suggested time": "time", "post time": "time", "publish time": "time",
    "video file": "video", "video": "video", "file": "video", "filename": "video", "file name": "video",
    "thumbnail file": "thumbnail", "thumbnail": "thumbnail",
    "length (s)": "seconds", "length": "seconds", "seconds": "seconds", "duration": "seconds",
    "description": "description", "tags": "tags", "hashtags": "hashtags",
}
# "Time (Bangladesh)": places that aren't the name of a time zone
PLACES = {"bangladesh": "Asia/Dhaka", "pakistan": "Asia/Karachi", "india": "Asia/Kolkata", "uk": "Europe/London",
          "london": "Europe/London", "saudi": "Asia/Riyadh", "saudi arabia": "Asia/Riyadh", "makkah": "Asia/Riyadh",
          "uae": "Asia/Dubai", "dubai": "Asia/Dubai", "new york": "America/New_York", "us eastern": "America/New_York",
          "eastern": "America/New_York", "est": "America/New_York", "pacific": "America/Los_Angeles",
          "pst": "America/Los_Angeles", "gmt": "UTC", "utc": "UTC"}

_cache: dict[str, tuple[tuple, dict | None]] = {}
_lock = threading.Lock()


def _name(s: str) -> str:
    return unicodedata.normalize("NFC", s).casefold()  # é can be written in two ways in a file's name


def _zone(heading: str) -> tuple[ZoneInfo | None, str]:
    """The time zone a "Time (…)" heading names, and how to say it. None: the Mac's own."""
    m = re.search(r"\(([^)]+)\)", heading)
    said = m[1].strip() if m else ""
    key = said.lower()
    name = PLACES.get(key) or next((z for z in sorted(available_timezones())
                                    if z.lower() == key or z.lower().rsplit("/", 1)[-1] == key.replace(" ", "_")), None)
    try:
        return (ZoneInfo(name) if name else None), said
    except ZoneInfoNotFoundError:
        return None, said


def _when(date: str, time: str, zone: ZoneInfo | None) -> float | None:
    """The moment to post it, in seconds; None without a date that can be read."""
    date, time = date.strip(), (time.strip() or "00:00")
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H.%M", "%d/%m/%Y %H:%M", "%d.%m.%Y %H:%M", "%Y-%m-%d %I:%M %p", "%Y-%m-%d %I %p"):
        try:
            at = datetime.strptime(f"{date} {time.upper()}", fmt)
        except ValueError:
            continue
        return (at.replace(tzinfo=zone) if zone else at).timestamp()
    return None


def _words(text: str) -> list[str]:
    return [t for t in (t.strip().lstrip("#").strip() for t in re.split(r"[,\n]", text or "")) if t]


def parse(text: str, folder: Path) -> dict | None:
    """What a list says -> {zone, rows: [...]}; None when it isn't one (no video file or title column)."""
    reader = csv.reader(io.StringIO(text.lstrip("﻿")))
    try:
        head = next(reader)
    except (StopIteration, csv.Error):
        return None
    cols: dict[str, int] = {}
    zone, zone_name = None, ""
    for i, h in enumerate(head):
        plain = re.sub(r"\s+", " ", h).strip().lower()
        what = COLUMNS.get(plain) or COLUMNS.get(re.sub(r"\s*\([^)]*\)", "", plain))
        if what and what not in cols:
            cols[what] = i
            if what == "time":
                zone, zone_name = _zone(h)
    if "video" not in cols or "title" not in cols:
        return None
    rows = []
    try:
        for n, line in enumerate(reader, 1):
            cell = {k: (line[i].strip() if i < len(line) else "") for k, i in cols.items()}
            if not cell["video"] or not cell["title"]:
                continue
            number = cell.get("number", "")
            secs = cell.get("seconds", "")
            hashtags = " ".join(f"#{h.lstrip('#')}" for h in re.split(r"[\s,]+", cell.get("hashtags", "")) if h.strip("#"))
            rows.append({
                "number": int(number) if number.isdigit() else n, "title": cell["title"], "theme": cell.get("theme") or None,
                "at": _when(cell["date"], cell.get("time", ""), zone) if cell.get("date") else None,
                "date": cell.get("date") or None, "time": cell.get("time") or None,
                "video": str(folder / cell["video"]),
                "thumbnail": str(folder / cell["thumbnail"]) if cell.get("thumbnail") else None,
                "seconds": float(secs) if re.fullmatch(r"\d+(\.\d+)?", secs) else None,
                "description": cell.get("description", ""), "tags": list(dict.fromkeys(_words(cell.get("tags", "")))),
                "hashtags": hashtags,
            })
    except csv.Error as e:
        log.warning("could not read the list in %s: %s", folder.name, e)
    if not rows:
        return None
    rows.sort(key=lambda r: r["number"])
    return {"zone": zone_name or None, "rows": rows}


def list_file(folder: Path) -> Path | None:
    for name in LIST_NAMES:
        p = folder / name
        if p.is_file():
            return p
    return None


def plan(folder: Path) -> dict | None:
    """The series in this folder: {file, zone, rows}; None when it has no list. Read again when the list changes."""
    p = list_file(folder)
    if not p:
        return None
    try:
        st = p.stat()
    except OSError:
        return None
    stamp = (st.st_mtime_ns, st.st_size)
    with _lock:
        known = _cache.get(str(p))
    if known and known[0] == stamp:
        return known[1]
    found = None
    if st.st_size <= LONGEST:
        try:
            got = parse(p.read_bytes().decode("utf-8-sig", errors="replace"), folder)
            found = got and {"file": str(p), **got}
        except OSError as e:
            log.warning("could not read %s: %s", p, e)
    with _lock:
        _cache[str(p)] = (stamp, found)
    return found


def row_for(video: Path) -> dict | None:
    """The line of its folder's list that is about this video: {...the row, file, zone}."""
    p = plan(video.parent)
    if not p:
        return None
    me = _name(video.name)
    row = next((r for r in p["rows"] if _name(Path(r["video"]).name) == me), None)
    return row and {**row, "file": p["file"], "zone": p["zone"]}


def upload_text(row: dict) -> dict:
    """The row as an upload text reads (platforms/details.py): {title, titles, description, tags, check, notes}."""
    description = "\n\n".join(t for t in (row["description"].strip(), row["hashtags"]) if t)
    plan_said = ", ".join(x for x in (f"No. {row['number']}", row["theme"],
                                       " ".join(x for x in (row["date"], row["time"]) if x) + (f" ({row['zone']} time)" if row.get("zone") and row["time"] else "")) if x)
    return {"title": row["title"], "titles": [], "description": description, "tags": row["tags"], "check": [],
            "notes": [{"name": "In the series plan", "text": plan_said}]}
