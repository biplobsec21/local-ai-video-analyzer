"""A reel's content as rows in reels.db, and the frozen record of each export.

segments        one row per sentence: times, text, edited flag, word timings, AI keywords and category
clips           one row per timeline clip, with the library video's fingerprint, category and tags
exports         one row per exported file (kept when the reel is deleted)
export_segments the sentences as they were exported
export_clips    the clips as they were exported, with the library details they had then

The rest of the Reel Generator still works with the dict shapes it always had (transcript, keywords,
timeline): these helpers turn rows into those shapes and back. Every function takes an open connection, so
the store and the schema upgrade can use them inside their own transactions. library.db is only read.
"""

import json
import logging
import sqlite3
import subprocess
import time
from collections.abc import Iterable
from pathlib import Path

from .. import db, media
from . import framing

log = logging.getLogger("reelgen.rows")


def _dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False)


# ---------- the library (read only) ----------

def library_rows(video_ids: Iterable[int]) -> dict[int, dict]:
    """Library details for these video ids: file, status, fingerprint, category, subcategory, description and
    the suggested tags. Videos that are not in the library are left out."""
    ids = sorted({int(v) for v in video_ids})
    out: dict[int, dict] = {}
    if not ids:
        return out
    try:
        with db.connect() as c:
            for start in range(0, len(ids), 900):  # SQLite caps bound parameters
                part = ids[start:start + 900]
                marks = ",".join("?" * len(part))
                for r in c.execute(
                    "SELECT id, file_path, file_name, duration_sec, status, fingerprint, category, subcategory, "
                    f"description FROM videos WHERE id IN ({marks})", part,
                ):
                    out[r["id"]] = {**dict(r), "tags": []}
                for t in c.execute(
                    f"SELECT video_id, tag FROM video_tags WHERE kind='suggested' AND video_id IN ({marks}) "
                    "ORDER BY video_id, pos", part,
                ):
                    if t["video_id"] in out:
                        out[t["video_id"]]["tags"].append(t["tag"])
    except sqlite3.Error as e:
        log.warning("could not read the library: %s", e)
    return out


def fingerprints(video_ids: Iterable[int], library: dict[int, dict], known: dict[int, str | None]) -> dict:
    """video_id -> fingerprint: the library's, else the one this reel already kept, else worked out from the
    file (the library itself is not written). None when the file can't be read."""
    out: dict[int, str | None] = {}
    for vid in set(video_ids):
        lib = library.get(vid) or {}
        fp = lib.get("fingerprint") or known.get(vid)
        if not fp and lib.get("file_path"):
            try:
                fp = media.fingerprint(Path(lib["file_path"]))
            except OSError:
                fp = None
        out[vid] = fp
    return out


# ---------- writing a reel's content ----------

def write_transcript(c: sqlite3.Connection, project_id: int, transcript: dict | None) -> dict:
    """Store the sentences of a transcript dict. Keywords stay with their sentence number, as before.
    Returns the project columns that follow from the transcript."""
    if transcript is None:
        c.execute("DELETE FROM segments WHERE project_id=?", (project_id,))
        return {"speech_status": None, "transcript_model": None}
    segments = transcript.get("segments") or []
    c.executemany(
        "INSERT INTO segments(project_id, idx, start_sec, end_sec, text, edited, words_json) VALUES(?,?,?,?,?,?,?) "
        "ON CONFLICT(project_id, idx) DO UPDATE SET start_sec=excluded.start_sec, end_sec=excluded.end_sec, "
        "text=excluded.text, edited=excluded.edited, words_json=excluded.words_json",
        [(project_id, i, float(s.get("start") or 0), float(s.get("end") or 0), s.get("text") or "",
          int(bool(s.get("edited"))), _dumps(s.get("words") or [])) for i, s in enumerate(segments)],
    )
    c.execute("DELETE FROM segments WHERE project_id=? AND idx>=?", (project_id, len(segments)))
    cols = {"speech_status": transcript.get("status") or "no_speech", "transcript_model": transcript.get("model")}
    if "language" in transcript:
        cols["language"] = transcript.get("language")
        cols["language_name"] = transcript.get("language_name")
    return cols


def write_keywords(c: sqlite3.Connection, project_id: int, keywords: list | None) -> None:
    """Keywords per sentence ({keywords, category, mood, tone} or None), by position."""
    c.execute("UPDATE segments SET keywords_json=NULL, category=NULL, mood=NULL, tone=NULL WHERE project_id=?", (project_id,))
    c.executemany(
        "UPDATE segments SET keywords_json=?, category=?, mood=?, tone=? WHERE project_id=? AND idx=?",
        [(_dumps(info.get("keywords") or []), info.get("category"), info.get("mood"), info.get("tone"), project_id, i)
         for i, info in enumerate(keywords or []) if info],
    )


FRAME_COLS = ", ".join(framing.KEYS)  # where a clip sits in the frame (schema v9), same names as the clip's keys
FRAME_MARKS = ",".join("?" * len(framing.KEYS))


def _has_frame(c: sqlite3.Connection, table: str) -> bool:
    """The frame columns are there (not while the schema upgrade runs its earlier steps)."""
    return any(r[1] == "crop_w" for r in c.execute(f"PRAGMA table_info({table})"))


def _frame(r: sqlite3.Row) -> dict:
    keys = r.keys()
    return framing.clean({k: r[k] for k in framing.KEYS if k in keys})


def write_clips(c: sqlite3.Connection, project_id: int, clips: list[dict] | None, library: dict[int, dict]) -> None:
    """Replace the reel's clips. Each keeps its library video's fingerprint, category and tags; for a video
    that has left the library, what the clip had before is kept."""
    before = {r["video_id"]: dict(r) for r in c.execute(
        "SELECT video_id, video_fingerprint, category, tags_json FROM clips WHERE project_id=?", (project_id,))}
    clips = clips or []
    fps = fingerprints((cl["video_id"] for cl in clips), library,
                       {v: r["video_fingerprint"] for v, r in before.items()})
    c.execute("DELETE FROM clips WHERE project_id=?", (project_id,))
    rows = []
    for pos, cl in enumerate(clips):
        vid = int(cl["video_id"])
        lib = library.get(vid)
        old = before.get(vid) or {}
        category = lib["category"] if lib else old.get("category")
        tags = _dumps(lib["tags"]) if lib else old.get("tags_json")
        f = framing.clean(cl)
        rows.append((project_id, pos, float(cl["start"]), float(cl["end"]), float(cl.get("in_point") or 0),
                     cl.get("segment"), int(bool(cl.get("manual"))), vid, fps.get(vid), category, tags,
                     *(f[k] for k in framing.KEYS)))
    if not _has_frame(c, "clips"):
        rows = [r[:11] for r in rows]
    cols, marks = (f", {FRAME_COLS}", f",{FRAME_MARKS}") if rows and len(rows[0]) > 11 else ("", "")
    c.executemany(
        "INSERT INTO clips(project_id, position, start_sec, end_sec, in_point, segment_idx, manual, video_id, "
        f"video_fingerprint, category, tags_json{cols}) VALUES(?,?,?,?,?,?,?,?,?,?,?{marks})", rows)


# ---------- reading a reel back ----------

def _segment(r: sqlite3.Row) -> dict:
    return {"start": r["start_sec"], "end": r["end_sec"], "text": r["text"], "edited": bool(r["edited"]),
            "words": json.loads(r["words_json"] or "[]")}


def read_project(c: sqlite3.Connection, project_id: int) -> dict | None:
    """The project as the rest of the app knows it: transcript, keywords, timeline and settings as values."""
    row = c.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
    if row is None:
        return None
    p = dict(row)
    for old in ("transcript_json", "keywords_json", "timeline_json"):  # only during the upgrade
        p.pop(old, None)
    p["settings"] = json.loads(p.pop("settings_json") or "null")
    segs = c.execute("SELECT * FROM segments WHERE project_id=? ORDER BY idx", (project_id,)).fetchall()
    status = p.pop("speech_status")
    model = p.pop("transcript_model")
    p["transcript"] = None if status is None and not segs else {
        "status": status or "no_speech", "language": p["language"], "language_name": p["language_name"],
        "model": model, "segments": [_segment(s) for s in segs],
    }
    keywords = [None if s["keywords_json"] is None
                else {"keywords": json.loads(s["keywords_json"]), "category": s["category"], "mood": s["mood"],
                      "tone": s["tone"]} for s in segs]
    p["keywords"] = keywords if any(keywords) else None
    p["timeline"] = [
        {"video_id": r["video_id"], "start": r["start_sec"], "end": r["end_sec"], "in_point": r["in_point"],
         "segment": r["segment_idx"], "manual": bool(r["manual"]), **_frame(r)}
        for r in c.execute("SELECT * FROM clips WHERE project_id=? ORDER BY position", (project_id,))
    ]
    return p


# ---------- export records ----------

def probe_output(path: Path) -> dict:
    """Duration, size and frame rate of an exported file (empty values if ffprobe can't read it)."""
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
             "stream=width,height,r_frame_rate:format=duration", "-of", "json", str(path)],
            capture_output=True, text=True, timeout=60, check=False,
        ).stdout
        data = json.loads(out or "{}")
    except (OSError, subprocess.SubprocessError, ValueError):
        data = {}
    stream = (data.get("streams") or [{}])[0]
    fps = None
    try:
        num, _, den = str(stream.get("r_frame_rate") or "").partition("/")
        fps = round(float(num) / float(den or 1), 3)
    except (ValueError, ZeroDivisionError):
        pass
    try:
        duration = round(float((data.get("format") or {}).get("duration")), 3)
    except (TypeError, ValueError):
        duration = None
    return {"duration": duration, "width": stream.get("width"), "height": stream.get("height"), "fps": fps}


def insert_export(c: sqlite3.Connection, project: dict, clips: list[dict], path: Path, probe: dict,
                  library: dict[int, dict], *, job_id: int | None = None, backfilled: bool = False,
                  created_at: float | None = None) -> int:
    """Record an exported file with a frozen copy of the sentences and clips that went into it."""
    segments = (project.get("transcript") or {}).get("segments") or []
    keywords = project.get("keywords") or []
    stat = path.stat()
    file_fp = media.fingerprint(path)
    clip_fps = fingerprints((cl["video_id"] for cl in clips), library, {})
    alive = c.execute("SELECT 1 FROM projects WHERE id=?", (project.get("id"),)).fetchone()
    cur = c.execute(
        "INSERT INTO exports(project_id, job_id, project_name, project_version, source_name, file_path, file_name, "
        "fingerprint, size_bytes, duration, width, height, fps, language, language_name, text, settings_json, "
        "segment_count, clip_count, backfilled, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (project["id"] if alive else None, job_id, project.get("name"), project.get("version"),
         project.get("source_name"), str(path), path.name, file_fp, stat.st_size, probe.get("duration"),
         probe.get("width"), probe.get("height"), probe.get("fps"), project.get("language"),
         project.get("language_name"), " ".join(s["text"] for s in segments),
         _dumps(project.get("settings")), len(segments), len(clips), int(backfilled), created_at or time.time()),
    )
    export_id = cur.lastrowid
    c.executemany(
        "INSERT INTO export_segments(export_id, idx, start_sec, end_sec, text, edited, words_json, keywords_json, "
        "category) VALUES(?,?,?,?,?,?,?,?,?)",
        [(export_id, i, s["start"], s["end"], s["text"], int(bool(s.get("edited"))), _dumps(s.get("words") or []),
          _dumps(kw.get("keywords") or []) if kw else None, kw.get("category") if kw else None)
         for i, (s, kw) in enumerate(zip(segments, keywords + [None] * len(segments), strict=False))],
    )
    rows = []
    for pos, cl in enumerate(clips):
        vid = int(cl["video_id"])
        lib = library.get(vid) or {}
        rows.append((export_id, pos, cl["start"], cl["end"], cl.get("in_point") or 0, cl.get("segment"),
                     int(bool(cl.get("manual"))), vid, clip_fps.get(vid), lib.get("file_name"), lib.get("file_path"),
                     lib.get("duration_sec"), lib.get("category"), lib.get("subcategory"),
                     _dumps(lib["tags"]) if lib else None, lib.get("description"),
                     *(framing.clean(cl)[k] for k in framing.KEYS)))
    frame = _has_frame(c, "export_clips")
    if not frame:
        rows = [r[:16] for r in rows]
    cols, marks = (f", {FRAME_COLS}", f",{FRAME_MARKS}") if frame else ("", "")
    c.executemany(
        "INSERT INTO export_clips(export_id, position, start_sec, end_sec, in_point, segment_idx, manual, video_id, "
        "video_fingerprint, file_name, file_path, video_duration, category, subcategory, tags_json, description"
        f"{cols}) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?{marks})", rows)
    return export_id


def _export(r: sqlite3.Row) -> dict:
    e = dict(r)
    e["settings"] = json.loads(e.pop("settings_json") or "null")
    e["backfilled"] = bool(e["backfilled"])
    e["file_exists"] = Path(e["file_path"]).exists()
    return e


def list_exports(c: sqlite3.Connection, project_id: int | None, limit: int, offset: int) -> tuple[list[dict], int]:
    where, args = ("WHERE project_id=?", [project_id]) if project_id is not None else ("", [])
    total = c.execute(f"SELECT COUNT(*) FROM exports {where}", args).fetchone()[0]
    rows = c.execute(f"SELECT * FROM exports {where} ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
                     [*args, limit, offset]).fetchall()
    return [_export(r) for r in rows], total


def get_export(c: sqlite3.Connection, export_id: int) -> dict | None:
    row = c.execute("SELECT * FROM exports WHERE id=?", (export_id,)).fetchone()
    if row is None:
        return None
    e = _export(row)
    e["segments"] = [
        {**_segment(s), "keywords": json.loads(s["keywords_json"]) if s["keywords_json"] else None,
         "category": s["category"]}
        for s in c.execute("SELECT * FROM export_segments WHERE export_id=? ORDER BY idx", (export_id,))
    ]
    e["clips"] = []
    for r in c.execute("SELECT * FROM export_clips WHERE export_id=? ORDER BY position", (export_id,)):
        clip = dict(r)
        clip.pop("export_id")
        clip["tags"] = json.loads(clip.pop("tags_json") or "[]")
        clip["manual"] = bool(clip["manual"])
        e["clips"].append(clip)
    return e
