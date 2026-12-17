"""SQLite library: one row per video, tags in their own table for fast search."""

import json
import os
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS videos (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    file_path     TEXT NOT NULL UNIQUE,
    file_name     TEXT NOT NULL,
    folder        TEXT,                             -- the folder the file is in
    source        TEXT NOT NULL DEFAULT 'folder',   -- 'folder' (left in place) or 'upload' (copied into data/uploads)
    size_bytes    INTEGER,
    duration_sec  REAL,
    width         INTEGER,
    height        INTEGER,
    fingerprint   TEXT,                             -- size + hash of the start/middle/end bytes, finds copies
    duplicate_of  INTEGER,                          -- id of the video this file is a copy of
    status        TEXT NOT NULL DEFAULT 'pending',  -- pending | queued | analyzing | done | failed | discarded
    stage         TEXT,                             -- frames | vision while analyzing
    attempts      INTEGER NOT NULL DEFAULT 0,       -- failed tries since it was last queued by hand
    error         TEXT,
    category      TEXT,
    subcategory   TEXT,
    scene         TEXT,
    description   TEXT,
    analysis_json TEXT,
    model         TEXT,
    frame_count   INTEGER,
    analysis_ms   INTEGER,
    queued_at     REAL,
    analyzed_at   REAL,
    created_at    REAL NOT NULL,
    updated_at    REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS video_tags (
    video_id INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
    kind     TEXT NOT NULL,      -- suggested | object | atmosphere
    tag      TEXT NOT NULL,
    pos      INTEGER NOT NULL,
    PRIMARY KEY (video_id, kind, tag)
);

-- Text on screen (captions, titles, subtitles, watermarks): one row per checked video, a checkpoint so
-- a check only reads videos it hasn't seen. The text found is kept per frame (frames_json) so the rule can
-- change without reading the frames again. Videos with text are discarded with discard_reason='text'.
CREATE TABLE IF NOT EXISTS video_text (
    video_id    INTEGER PRIMARY KEY REFERENCES videos(id) ON DELETE CASCADE,
    has_text    INTEGER NOT NULL,      -- 1: text stays on screen
    found       TEXT,                  -- JSON list of the distinct text read (up to 12 lines)
    frames_json TEXT,                  -- JSON per frame: {"boxes", "lines": [{text, conf, x, y, w, h}]}
    frame_count INTEGER,
    rule        INTEGER NOT NULL,      -- screentext.RULE when checked
    decision    TEXT,                  -- NULL, or 'kept': the user moved it back to the library
    checked_at  REAL NOT NULL
);

-- Categories made by hand ("My categories"). They sit next to the AI's category: a video can be in several,
-- and analyzing it again leaves them alone. Everywhere a category is a filter, one of these is "custom:<id>".
-- AUTOINCREMENT: ids are never reused, so a reel's footage focus can't end up on another category.
CREATE TABLE IF NOT EXISTS custom_categories (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL UNIQUE COLLATE NOCASE,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS custom_category_videos (
    category_id INTEGER NOT NULL REFERENCES custom_categories(id) ON DELETE CASCADE,
    video_id    INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
    added_at    REAL NOT NULL,
    PRIMARY KEY (category_id, video_id)
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""

# Columns added after Phase 1; older databases get them on startup.
MIGRATIONS = {
    "folder": "ALTER TABLE videos ADD COLUMN folder TEXT",
    "fingerprint": "ALTER TABLE videos ADD COLUMN fingerprint TEXT",
    "duplicate_of": "ALTER TABLE videos ADD COLUMN duplicate_of INTEGER",
    "attempts": "ALTER TABLE videos ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0",
    # Phase 4: captions per platform, and where the video was last exported to
    "seo_json": "ALTER TABLE videos ADD COLUMN seo_json TEXT",
    "seo_status": "ALTER TABLE videos ADD COLUMN seo_status TEXT",  # NULL | queued | writing | done | failed
    "seo_error": "ALTER TABLE videos ADD COLUMN seo_error TEXT",
    "seo_queued_at": "ALTER TABLE videos ADD COLUMN seo_queued_at REAL",
    "seo_at": "ALTER TABLE videos ADD COLUMN seo_at REAL",
    "exported_path": "ALTER TABLE videos ADD COLUMN exported_path TEXT",
    "exported_at": "ALTER TABLE videos ADD COLUMN exported_at REAL",
    # Phase 5: speech (whisper.cpp)
    "audio_status": "ALTER TABLE videos ADD COLUMN audio_status TEXT",  # NULL | speech | no_speech | no_audio | failed
    "audio_lang": "ALTER TABLE videos ADD COLUMN audio_lang TEXT",
    "transcript": "ALTER TABLE videos ADD COLUMN transcript TEXT",
    "transcript_json": "ALTER TABLE videos ADD COLUMN transcript_json TEXT",
    # "Transcribe again" jobs (speech only, no new analysis): NULL | queued | running
    "audio_job": "ALTER TABLE videos ADD COLUMN audio_job TEXT",
    "audio_queued_at": "ALTER TABLE videos ADD COLUMN audio_queued_at REAL",
    # Discarded videos (not analyzed): 'duplicate' (copy of another video)
    "discard_reason": "ALTER TABLE videos ADD COLUMN discard_reason TEXT",
    # "Analyze anyway": skip the copy check for this video
    "keep_anyway": "ALTER TABLE videos ADD COLUMN keep_anyway INTEGER NOT NULL DEFAULT 0",
    # When the user marked it as a favourite (the heart); NULL = not one
    "favourite_at": "ALTER TABLE videos ADD COLUMN favourite_at REAL",
}

INDEXES = """
CREATE INDEX IF NOT EXISTS idx_videos_status   ON videos(status);
CREATE INDEX IF NOT EXISTS idx_videos_queue    ON videos(status, queued_at, id);
CREATE INDEX IF NOT EXISTS idx_videos_category ON videos(category);
CREATE INDEX IF NOT EXISTS idx_videos_folder   ON videos(folder);
CREATE INDEX IF NOT EXISTS idx_videos_fp       ON videos(fingerprint);
CREATE INDEX IF NOT EXISTS idx_videos_updated  ON videos(updated_at);
CREATE INDEX IF NOT EXISTS idx_tags_tag        ON video_tags(tag);
CREATE INDEX IF NOT EXISTS idx_videos_seo      ON videos(seo_status, seo_queued_at, id);
CREATE INDEX IF NOT EXISTS idx_videos_discard  ON videos(status, discard_reason);
CREATE INDEX IF NOT EXISTS idx_text_has        ON video_text(has_text, decision);
CREATE INDEX IF NOT EXISTS idx_videos_fav      ON videos(favourite_at) WHERE favourite_at IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_custom_video    ON custom_category_videos(video_id);
"""

LIST_COLUMNS = (
    "id, file_path, file_name, folder, source, size_bytes, duration_sec, width, height, status, stage, "
    "attempts, error, duplicate_of, discard_reason, category, subcategory, scene, model, analysis_ms, "
    "analyzed_at, updated_at, "
    "favourite_at IS NOT NULL AS favourite, seo_status, exported_path, audio_status, audio_lang, audio_job, "
    "CASE WHEN seo_status='done' THEN json_extract(seo_json, '$.title') END AS caption_title, "
    "CASE WHEN seo_status='done' THEN json_extract(seo_json, '$.title_language') END AS title_language, "
    "(SELECT t.found FROM video_text t WHERE t.video_id=videos.id AND t.has_text=1) AS screen_text"
)

SORTS = {
    "newest": "id DESC",
    "oldest": "id ASC",
    "name": "file_name COLLATE NOCASE ASC, id DESC",
    "category": "category IS NULL, category, subcategory, id DESC",
    "longest": "duration_sec IS NULL, duration_sec DESC, id DESC",
}


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(config.DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def connect():
    conn = _connect()
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init_db() -> None:
    with connect() as c:
        c.execute("PRAGMA journal_mode = WAL")
        c.executescript(SCHEMA)
        have = {r["name"] for r in c.execute("PRAGMA table_info(videos)")}
        for column, sql in MIGRATIONS.items():
            if column not in have:
                c.execute(sql)
        c.executescript(INDEXES)
        missing = c.execute("SELECT id, file_path FROM videos WHERE folder IS NULL").fetchall()
        c.executemany(
            "UPDATE videos SET folder=? WHERE id=?",
            [(os.path.dirname(r["file_path"]), r["id"]) for r in missing],
        )
        # Copies used to get the original's results; now they are discarded (not analyzed, not exported).
        c.execute(
            "UPDATE videos SET status='discarded', discard_reason='duplicate', "
            "seo_status=CASE WHEN seo_status IN ('queued','writing') THEN NULL ELSE seo_status END "
            "WHERE status='done' AND duplicate_of IS NOT NULL AND keep_anyway=0"
        )


def requeue_interrupted() -> None:
    """Videos that were mid-analysis when the app stopped go back to the front of the queue."""
    with connect() as c:
        c.execute(
            "UPDATE videos SET status='queued', stage=NULL, updated_at=? WHERE status='analyzing'",
            (time.time(),),
        )
        c.execute("UPDATE videos SET seo_status='queued' WHERE seo_status='writing'")
        c.execute("UPDATE videos SET audio_job='queued' WHERE audio_job='running'")


# ---------- settings ----------

def get_setting(key: str, default: str | None = None) -> str | None:
    with connect() as c:
        row = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default


def set_setting(key: str, value: str | None) -> None:
    with connect() as c:
        if value is None:
            c.execute("DELETE FROM settings WHERE key=?", (key,))
        else:
            c.execute("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                      (key, value))


# ---------- adding ----------

def exists(file_path: str) -> bool:
    with connect() as c:
        return c.execute("SELECT 1 FROM videos WHERE file_path=?", (file_path,)).fetchone() is not None


def add_video(file_path: str, file_name: str, source: str, size_bytes: int | None, info: dict) -> int | None:
    """Insert one video. Returns its id, or None if the path is already in the library."""
    now = time.time()
    with connect() as c:
        cur = c.execute(
            """INSERT OR IGNORE INTO videos
               (file_path, file_name, folder, source, size_bytes, duration_sec, width, height, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (file_path, file_name, os.path.dirname(file_path), source, size_bytes, info.get("duration_sec"),
             info.get("width"), info.get("height"), now, now),
        )
        return cur.lastrowid if cur.rowcount else None


def add_videos_bulk(rows: list[tuple[str, int | None]], queue_them: bool) -> int:
    """Insert many (file_path, size_bytes) rows at once. Returns how many were new.

    Duration and resolution are read later by the worker, so importing stays fast on slow drives.
    """
    if not rows:
        return 0
    now = time.time()
    status = "queued" if queue_them else "pending"
    with connect() as c:
        before = c.total_changes
        c.executemany(
            """INSERT OR IGNORE INTO videos
               (file_path, file_name, folder, source, size_bytes, status, queued_at, created_at, updated_at)
               VALUES (?, ?, ?, 'folder', ?, ?, ?, ?, ?)""",
            [
                (path, os.path.basename(path), os.path.dirname(path), size, status,
                 now if queue_them else None, now, now)
                for path, size in rows
            ],
        )
        return c.total_changes - before


def set_fingerprints_by_path(rows: list[tuple[str, str]]) -> None:
    """Save (fingerprint, file_path) pairs that are already known, for videos that have none yet."""
    if rows:
        with connect() as c:
            c.executemany("UPDATE videos SET fingerprint=? WHERE file_path=? AND fingerprint IS NULL", rows)


def paths_under(folder: str) -> set[str]:
    """Every library path inside a folder (any depth), to skip known files quickly during an import."""
    prefix = folder.rstrip("/") + "/"
    with connect() as c:
        return {
            r[0] for r in c.execute(
                "SELECT file_path FROM videos WHERE substr(file_path, 1, ?) = ?", (len(prefix), prefix)
            )
        }


def update_probe(video_id: int, info: dict) -> None:
    with connect() as c:
        c.execute(
            "UPDATE videos SET duration_sec=?, width=?, height=?, updated_at=? WHERE id=?",
            (info.get("duration_sec"), info.get("width"), info.get("height"), time.time(), video_id),
        )


# ---------- reading ----------

def _attach_tags(c: sqlite3.Connection, rows: list[dict]) -> list[dict]:
    if not rows:
        return rows
    ids = [r["id"] for r in rows]
    tags: dict[int, list[str]] = {i: [] for i in ids}
    mine: dict[int, list[dict]] = {i: [] for i in ids}
    for chunk in range(0, len(ids), 900):  # SQLite caps bound parameters
        part = ids[chunk:chunk + 900]
        marks = ",".join("?" * len(part))
        for t in c.execute(
            f"SELECT video_id, tag FROM video_tags WHERE kind='suggested' AND video_id IN ({marks}) "
            "ORDER BY video_id, pos",
            part,
        ):
            tags[t["video_id"]].append(t["tag"])
        for m in c.execute(
            "SELECT m.video_id, g.id, g.name FROM custom_category_videos m "
            f"JOIN custom_categories g ON g.id = m.category_id WHERE m.video_id IN ({marks}) "
            "ORDER BY g.name COLLATE NOCASE",
            part,
        ):
            mine[m["video_id"]].append({"id": m["id"], "name": m["name"]})
    for r in rows:
        r["tags"] = tags[r["id"]]
        r["custom_categories"] = mine[r["id"]]
    return rows


def _filters(status: str, category: str, folder: str, q: str) -> tuple[str, list]:
    where, args = [], []
    if status == "active":
        where.append("status IN ('queued','analyzing')")
    elif status.startswith("discarded:"):  # one reason: discarded:text, discarded:duplicate
        where.append("status = 'discarded' AND discard_reason = ?")
        args.append(status.split(":", 1)[1])
    elif status and status != "all":
        where.append("status = ?")
        args.append(status)
    if category == FAVOURITES:
        where.append("favourite_at IS NOT NULL")
    elif category.startswith(CUSTOM_PREFIX):
        where.append("id IN (SELECT video_id FROM custom_category_videos WHERE category_id = ?)")
        args.append(custom_id(category))
    elif category:
        where.append("category = ?")
        args.append(category)
    if folder:
        where.append("folder = ?")
        args.append(folder)
    if q:
        like = f"%{q.strip().lower().lstrip('#')}%"
        where.append(
            "(lower(file_name) LIKE ? OR lower(folder) LIKE ? OR category LIKE ? OR subcategory LIKE ? "
            "OR scene LIKE ? OR lower(description) LIKE ? OR lower(transcript) LIKE ? "
            "OR id IN (SELECT video_id FROM video_tags WHERE tag LIKE ?) "
            "OR id IN (SELECT m.video_id FROM custom_category_videos m "
            "JOIN custom_categories g ON g.id = m.category_id WHERE g.name LIKE ?))"
        )
        args += [like] * 9
    return (" WHERE " + " AND ".join(where)) if where else "", args


def list_videos(
    status: str = "all", category: str = "", folder: str = "", q: str = "",
    sort: str = "newest", limit: int = 120, offset: int = 0,
) -> tuple[list[dict], int]:
    """One page of videos plus the total number that match the filters."""
    where, args = _filters(status, category, folder, q)
    order = SORTS.get(sort, SORTS["newest"])
    with connect() as c:
        total = c.execute(f"SELECT COUNT(*) FROM videos{where}", args).fetchone()[0]
        rows = [
            dict(r) for r in c.execute(
                f"SELECT {LIST_COLUMNS} FROM videos{where} ORDER BY {order} LIMIT ? OFFSET ?",
                [*args, limit, offset],
            )
        ]
        return _attach_tags(c, rows), total


def videos_by_id(ids: list[int]) -> list[dict]:
    """These videos as list_videos() gives them, in this order."""
    with connect() as c:
        rows = {r["id"]: dict(r) for r in c.execute(
            f"SELECT {LIST_COLUMNS} FROM videos WHERE id IN ({','.join('?' * len(ids))})", ids)}
        return _attach_tags(c, [rows[i] for i in ids if i in rows])


def list_ids(status: str = "all", category: str = "", folder: str = "", q: str = "") -> list[int]:
    """Every id that matches the filters (for "select all")."""
    where, args = _filters(status, category, folder, q)
    with connect() as c:
        return [r[0] for r in c.execute(f"SELECT id FROM videos{where}", args)]


def get_video(video_id: int) -> dict | None:
    with connect() as c:
        row = c.execute("SELECT * FROM videos WHERE id=?", (video_id,)).fetchone()
        if not row:
            return None
        video = dict(row)
        video["favourite"] = int(video["favourite_at"] is not None)
        video["analysis"] = json.loads(video.pop("analysis_json") or "null")
        video["captions"] = json.loads(video.pop("seo_json") or "null")
        video["speech"] = json.loads(video.pop("transcript_json") or "null")
        text = c.execute("SELECT has_text, found, decision, checked_at FROM video_text WHERE video_id=?",
                         (video_id,)).fetchone()
        video["text_check"] = ({"has_text": bool(text["has_text"]), "found": json.loads(text["found"] or "[]"),
                                "decision": text["decision"], "checked_at": text["checked_at"]} if text else None)
        return _attach_tags(c, [video])[0]


def save_transcript(video_id: int, result: dict) -> None:
    with connect() as c:
        c.execute(
            "UPDATE videos SET audio_status=?, audio_lang=?, transcript=?, transcript_json=?, updated_at=? WHERE id=?",
            (result["status"], result.get("language"), result.get("text") or None,
             json.dumps(result, ensure_ascii=False), time.time(), video_id),
        )


def queue_transcription(video_id: int) -> bool:
    """Queue "Transcribe again" for one video (speech only; the analysis is not redone)."""
    with connect() as c:
        return c.execute(
            "UPDATE videos SET audio_job='queued', audio_queued_at=?, updated_at=? "
            "WHERE id=? AND COALESCE(audio_job,'') NOT IN ('queued','running') AND status<>'analyzing'",
            (time.time(), time.time(), video_id),
        ).rowcount > 0


def claim_next_transcription() -> dict | None:
    with connect() as c:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute(
            "SELECT * FROM videos WHERE audio_job='queued' ORDER BY audio_queued_at, id LIMIT 1"
        ).fetchone()
        if not row:
            return None
        c.execute("UPDATE videos SET audio_job='running', updated_at=? WHERE id=?", (time.time(), row["id"]))
        return dict(row)


def finish_transcription(video_id: int, result: dict | None) -> None:
    """Save a "Transcribe again" result (None = put it back in the queue, e.g. drive unplugged)."""
    if result is None:
        with connect() as c:
            c.execute("UPDATE videos SET audio_job='queued' WHERE id=?", (video_id,))
        return
    save_transcript(video_id, result)
    with connect() as c:
        c.execute("UPDATE videos SET audio_job=NULL, audio_queued_at=NULL WHERE id=?", (video_id,))


def edited_transcript(video_id: int) -> dict | None:
    """The transcript if the user edited it by hand (re-analysis keeps it instead of transcribing)."""
    with connect() as c:
        row = c.execute("SELECT transcript_json FROM videos WHERE id=?", (video_id,)).fetchone()
    data = json.loads(row["transcript_json"]) if row and row["transcript_json"] else None
    return data if data and data.get("edited") else None


def copy_transcript(from_id: int, to_id: int) -> None:
    with connect() as c:
        c.execute(
            """UPDATE videos SET (audio_status, audio_lang, transcript, transcript_json) =
                 (SELECT audio_status, audio_lang, transcript, transcript_json FROM videos WHERE id=?)
               WHERE id=?""",
            (from_id, to_id),
        )


def count_in_folder(folder: str) -> int:
    """How many library videos sit directly in this folder (not in subfolders)."""
    with connect() as c:
        return c.execute("SELECT COUNT(*) FROM videos WHERE folder=?", (folder.rstrip("/"),)).fetchone()[0]


def folder_stats() -> list[dict]:
    with connect() as c:
        return [
            dict(r) for r in c.execute(
                """SELECT folder,
                          COUNT(*) AS total,
                          SUM(status='done') AS done,
                          SUM(status='failed') AS failed,
                          SUM(status IN ('queued','analyzing')) AS active,
                          SUM(status='pending') AS pending,
                          SUM(status='discarded') AS discarded
                   FROM videos GROUP BY folder ORDER BY folder COLLATE NOCASE"""
            )
        ]


def summary() -> dict:
    with connect() as c:
        counts = {s: 0 for s in ("pending", "queued", "analyzing", "done", "failed", "discarded")}
        for r in c.execute("SELECT status, COUNT(*) n FROM videos GROUP BY status"):
            counts[r["status"]] = r["n"]
        counts["total"] = sum(counts.values())
        for r in c.execute("SELECT discard_reason, COUNT(*) n FROM videos WHERE status='discarded' GROUP BY 1"):
            counts[f"discarded_{r['discard_reason']}"] = r["n"]
        counts["folders"] = c.execute("SELECT COUNT(DISTINCT folder) FROM videos").fetchone()[0]
        categories = [
            {"name": r["category"], "count": r["n"]}
            for r in c.execute(
                "SELECT category, COUNT(*) n FROM videos WHERE status='done' GROUP BY category ORDER BY n DESC"
            )
        ]
        # Average of the latest model runs only, so older slower settings don't skew the time estimate.
        avg = c.execute(
            """SELECT AVG(analysis_ms) FROM (
                 SELECT analysis_ms FROM videos
                 WHERE status='done' AND duplicate_of IS NULL AND analysis_ms IS NOT NULL
                 ORDER BY analyzed_at DESC LIMIT 50)"""
        ).fetchone()[0]
        last_change = c.execute("SELECT MAX(updated_at) FROM videos").fetchone()[0]
        captions = {s: 0 for s in ("queued", "writing", "done", "failed")}
        for r in c.execute("SELECT seo_status, COUNT(*) n FROM videos WHERE seo_status IS NOT NULL GROUP BY seo_status"):
            captions[r["seo_status"]] = r["n"]
        captions["missing"] = c.execute(
            "SELECT COUNT(*) FROM videos WHERE status='done' AND seo_status IS NULL").fetchone()[0]
        transcriptions = {s: 0 for s in ("queued", "running")}
        for r in c.execute("SELECT audio_job, COUNT(*) n FROM videos WHERE audio_job IS NOT NULL GROUP BY audio_job"):
            transcriptions[r["audio_job"]] = r["n"]
        return {
            "captions": captions,
            "transcriptions": transcriptions,
            "counts": counts,
            "categories": categories,
            "custom_categories": _custom_categories(c),
            "favourites": c.execute("SELECT COUNT(*) FROM videos WHERE favourite_at IS NOT NULL").fetchone()[0],
            "avg_ms": round(avg) if avg else None,
            "last_change": last_change,
        }


# ---------- favourites and categories made by hand ----------

FAVOURITES = "favourites"  # the favourites, wherever a category is a filter
CUSTOM_PREFIX = "custom:"


def set_favourite(ids: list[int], on: bool) -> int:
    """Mark or unmark favourites. Returns how many changed."""
    now = time.time()
    with connect() as c:
        before = c.total_changes
        if on:
            c.executemany("UPDATE videos SET favourite_at=? WHERE id=? AND favourite_at IS NULL", [(now, i) for i in ids])
        else:
            c.executemany("UPDATE videos SET favourite_at=NULL WHERE id=? AND favourite_at IS NOT NULL", [(i,) for i in ids])
        return c.total_changes - before


def custom_id(category: str) -> int:
    """The id in "custom:<id>"; 0 (no such category, so no videos) when it isn't a number."""
    digits = category[len(CUSTOM_PREFIX):]
    return int(digits) if digits.isascii() and digits.isdigit() and len(digits) < 16 else 0


def _custom_categories(c: sqlite3.Connection) -> list[dict]:
    return [
        {"id": r["id"], "key": f"{CUSTOM_PREFIX}{r['id']}", "name": r["name"], "count": r["n"]}
        for r in c.execute(
            """SELECT g.id, g.name, COUNT(m.video_id) AS n FROM custom_categories g
               LEFT JOIN custom_category_videos m ON m.category_id = g.id
               GROUP BY g.id ORDER BY g.name COLLATE NOCASE"""
        )
    ]


def custom_categories() -> list[dict]:
    with connect() as c:
        return _custom_categories(c)


def custom_category(category_id: int) -> dict | None:
    return next((g for g in custom_categories() if g["id"] == category_id), None)


def create_custom_category(name: str) -> int | None:
    """The new category's id, or None if there is already one with that name."""
    with connect() as c:
        cur = c.execute("INSERT OR IGNORE INTO custom_categories (name, created_at) VALUES (?, ?)", (name, time.time()))
        return cur.lastrowid if cur.rowcount else None


def rename_custom_category(category_id: int, name: str) -> bool:
    """False if another category already has that name."""
    try:
        with connect() as c:
            c.execute("UPDATE custom_categories SET name=? WHERE id=?", (name, category_id))
        return True
    except sqlite3.IntegrityError:
        return False


def delete_custom_category(category_id: int) -> None:
    """Delete the category only: its videos stay in the library."""
    with connect() as c:
        c.execute("DELETE FROM custom_categories WHERE id=?", (category_id,))


def add_to_custom_category(category_id: int, ids: list[int]) -> int:
    """Put videos in a category. Returns how many weren't in it yet."""
    now = time.time()
    with connect() as c:
        before = c.total_changes
        c.executemany(
            "INSERT OR IGNORE INTO custom_category_videos (category_id, video_id, added_at) "
            "SELECT ?, id, ? FROM videos WHERE id=?",
            [(category_id, now, i) for i in ids],
        )
        return c.total_changes - before


def remove_from_custom_category(category_id: int, ids: list[int]) -> int:
    with connect() as c:
        before = c.total_changes
        c.executemany("DELETE FROM custom_category_videos WHERE category_id=? AND video_id=?",
                      [(category_id, i) for i in ids])
        return c.total_changes - before


# ---------- queue ----------

def has_work() -> bool:
    """Is any video waiting to be analyzed, transcribed again or captioned?"""
    with connect() as c:
        return c.execute(
            "SELECT EXISTS(SELECT 1 FROM videos WHERE status='queued' OR audio_job='queued' OR seo_status='queued')"
        ).fetchone()[0] == 1


def claim_next() -> dict | None:
    """Take the oldest queued video and mark it as analyzing."""
    with connect() as c:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute(
            "SELECT * FROM videos WHERE status='queued' ORDER BY queued_at, id LIMIT 1"
        ).fetchone()
        if not row:
            return None
        c.execute(
            "UPDATE videos SET status='analyzing', stage='frames', updated_at=? WHERE id=?",
            (time.time(), row["id"]),
        )
        return dict(row)


def set_stage(video_id: int, stage: str) -> None:
    with connect() as c:
        c.execute("UPDATE videos SET stage=?, updated_at=? WHERE id=?", (stage, time.time(), video_id))


def set_fingerprint(video_id: int, fingerprint: str) -> None:
    with connect() as c:
        c.execute("UPDATE videos SET fingerprint=? WHERE id=?", (fingerprint, video_id))


def missing_fingerprints() -> list[tuple[int, str]]:
    with connect() as c:
        return [
            (r["id"], r["file_path"]) for r in c.execute(
                "SELECT id, file_path FROM videos WHERE status='done' AND fingerprint IS NULL ORDER BY id"
            )
        ]


def find_by_fingerprint(fingerprint: str) -> dict | None:
    """Any video in the library with this fingerprint (used to skip uploads that are already there)."""
    with connect() as c:
        row = c.execute("SELECT id, file_name FROM videos WHERE fingerprint=? ORDER BY id LIMIT 1",
                        (fingerprint,)).fetchone()
        return dict(row) if row else None


def find_original(fingerprint: str, exclude_id: int) -> dict | None:
    """An already-analyzed video with the same fingerprint, if there is one."""
    with connect() as c:
        row = c.execute(
            "SELECT * FROM videos WHERE fingerprint=? AND id<>? AND status='done' AND duplicate_of IS NULL "
            "ORDER BY id LIMIT 1",
            (fingerprint, exclude_id),
        ).fetchone()
        return dict(row) if row else None


def _write_tags(c: sqlite3.Connection, video_id: int, result: dict) -> None:
    c.execute("DELETE FROM video_tags WHERE video_id=?", (video_id,))
    for kind, key in (("suggested", "suggested_tags"), ("object", "objects"), ("atmosphere", "atmosphere")):
        c.executemany(
            "INSERT OR IGNORE INTO video_tags (video_id, kind, tag, pos) VALUES (?, ?, ?, ?)",
            [(video_id, kind, tag, i) for i, tag in enumerate(result.get(key) or [])],
        )


def save_analysis(video_id: int, result: dict, model: str, frame_count: int, ms: int,
                  duplicate_of: int | None = None) -> None:
    now = time.time()
    with connect() as c:
        c.execute(
            """UPDATE videos SET status='done', stage=NULL, error=NULL, attempts=0, duplicate_of=?,
                   discard_reason=NULL, category=?, subcategory=?, scene=?, description=?, analysis_json=?,
                   model=?, frame_count=?, analysis_ms=?, analyzed_at=?, updated_at=?
               WHERE id=?""",
            (duplicate_of, result["category"], result["subcategory"], result["scene"], result["description"],
             json.dumps(result, ensure_ascii=False), model, frame_count, ms, now, now, video_id),
        )
        _write_tags(c, video_id, result)


def discard(video_id: int, reason: str, duplicate_of: int | None = None) -> None:
    """Set a video aside without analyzing it (a copy of another video)."""
    now = time.time()
    with connect() as c:
        c.execute(
            """UPDATE videos SET status='discarded', stage=NULL, error=NULL, attempts=0, discard_reason=?,
                   duplicate_of=?, analyzed_at=?, updated_at=?,
                   seo_status=CASE WHEN seo_status IN ('queued','writing') THEN NULL ELSE seo_status END
               WHERE id=?""",
            (reason, duplicate_of, now, now, video_id),
        )


# ---------- text on screen ----------

def save_text_check(video_id: int, result: dict, rule: int, discard_it: bool) -> bool:
    """Record a text check. With discard_it, a video with text that the user hasn't kept is discarded.
    Returns True when the video was discarded now."""
    now = time.time()
    with connect() as c:
        kept = c.execute("SELECT decision FROM video_text WHERE video_id=?", (video_id,)).fetchone()
        decision = kept["decision"] if kept else None
        c.execute(
            """INSERT INTO video_text(video_id, has_text, found, frames_json, frame_count, rule, decision, checked_at)
               VALUES(?,?,?,?,?,?,?,?)
               ON CONFLICT(video_id) DO UPDATE SET has_text=excluded.has_text, found=excluded.found,
                   frames_json=excluded.frames_json, frame_count=excluded.frame_count, rule=excluded.rule,
                   checked_at=excluded.checked_at""",
            (video_id, int(result["has_text"]), json.dumps(result["found"], ensure_ascii=False),
             json.dumps(result["frames"], ensure_ascii=False, separators=(",", ":")), len(result["frames"]),
             rule, decision, now),
        )
        if not result["has_text"]:
            # Checked again with a newer rule and no longer counts as text: back to the library.
            c.execute(
                """UPDATE videos SET status=CASE WHEN analysis_json IS NOT NULL THEN 'done' ELSE 'pending' END,
                       discard_reason=NULL, updated_at=? WHERE id=? AND status='discarded' AND discard_reason='text'""",
                (now, video_id),
            )
            return False
        if not discard_it or decision == "kept":
            return False
        # Analyzed videos keep their results: "Move back to library" restores them without analyzing again.
        return c.execute(
            """UPDATE videos SET status='discarded', discard_reason='text', stage=NULL, error=NULL, updated_at=?,
                   seo_status=CASE WHEN seo_status IN ('queued','writing') THEN NULL ELSE seo_status END
               WHERE id=? AND status IN ('done','queued','analyzing','pending','failed')""",
            (now, video_id),
        ).rowcount > 0


def text_kept(video_id: int) -> bool:
    with connect() as c:
        row = c.execute("SELECT decision FROM video_text WHERE video_id=?", (video_id,)).fetchone()
        return bool(row and row["decision"] == "kept")


# Videos the text check covers: analyzed ones, and those it set aside.
_TEXT_SCOPE = "(v.status='done' OR (v.status='discarded' AND v.discard_reason='text'))"


def text_unchecked(rule: int, limit: int | None = None) -> list[int]:
    """Analyzed videos not checked for text yet, and any checked with an older rule (set-aside ones too),
    oldest first."""
    sql = f"""SELECT v.id FROM videos v LEFT JOIN video_text t ON t.video_id=v.id
              WHERE {_TEXT_SCOPE} AND (t.video_id IS NULL OR t.rule < ?) ORDER BY v.id"""
    with connect() as c:
        return [r[0] for r in c.execute(sql + (f" LIMIT {int(limit)}" if limit else ""), (rule,))]


def text_counts(rule: int) -> dict:
    with connect() as c:
        row = c.execute(
            f"""SELECT
                 (SELECT COUNT(*) FROM videos v WHERE {_TEXT_SCOPE}) AS analyzed,
                 (SELECT COUNT(*) FROM videos v JOIN video_text t ON t.video_id=v.id
                    WHERE {_TEXT_SCOPE} AND t.rule>=?) AS checked,
                 (SELECT COUNT(*) FROM videos WHERE status='discarded' AND discard_reason='text') AS discarded,
                 (SELECT COUNT(*) FROM video_text WHERE has_text=1 AND decision='kept') AS kept,
                 (SELECT COUNT(*) FROM videos v LEFT JOIN video_text t ON t.video_id=v.id
                    WHERE {_TEXT_SCOPE} AND (t.video_id IS NULL OR t.rule < ?)) AS unchecked""",
            (rule, rule),
        ).fetchone()
        return dict(row)


def keep_discarded(ids: list[int]) -> dict:
    """Move discarded videos back. Text: back to Analyzed (or the queue if never analyzed), and never
    discarded for text again. Copies: analyzed after all."""
    now = time.time()
    restored = queued = 0
    with connect() as c:
        for chunk in range(0, len(ids), 900):
            part = ids[chunk:chunk + 900]
            marks = ",".join("?" * len(part))
            text_ids = [r[0] for r in c.execute(
                f"SELECT id FROM videos WHERE id IN ({marks}) AND status='discarded' AND discard_reason='text'", part)]
            if text_ids:
                tm = ",".join("?" * len(text_ids))
                c.execute(f"UPDATE video_text SET decision='kept' WHERE video_id IN ({tm})", text_ids)
                restored += c.execute(
                    f"UPDATE videos SET status='done', discard_reason=NULL, updated_at=? "
                    f"WHERE id IN ({tm}) AND analysis_json IS NOT NULL", [now, *text_ids]).rowcount
                queued += c.execute(
                    f"UPDATE videos SET status='queued', discard_reason=NULL, stage=NULL, attempts=0, queued_at=?, "
                    f"updated_at=? WHERE id IN ({tm}) AND status='discarded'", [now, now, *text_ids]).rowcount
            queued += c.execute(
                f"UPDATE videos SET keep_anyway=1, status='queued', stage=NULL, attempts=0, queued_at=?, updated_at=? "
                f"WHERE id IN ({marks}) AND status='discarded' AND discard_reason='duplicate'",
                [now, now, *part]).rowcount
    return {"restored": restored, "queued": queued}


def analyze_anyway(ids: list[int]) -> int:
    """Queue discarded copies for a full analysis after all."""
    now = time.time()
    total = 0
    with connect() as c:
        for chunk in range(0, len(ids), 900):
            part = ids[chunk:chunk + 900]
            marks = ",".join("?" * len(part))
            total += c.execute(
                f"UPDATE videos SET keep_anyway=1, status='queued', stage=NULL, attempts=0, queued_at=?, "
                f"updated_at=? WHERE id IN ({marks}) AND status='discarded'",
                [now, now, *part],
            ).rowcount
    return total


def record_failure(video_id: int, error: str, max_attempts: int) -> bool:
    """Count a failed try. Returns True if the video was put back in the queue for another try."""
    now = time.time()
    with connect() as c:
        row = c.execute("SELECT attempts FROM videos WHERE id=?", (video_id,)).fetchone()
        attempts = (row["attempts"] if row else 0) + 1
        retry = attempts < max_attempts
        c.execute(
            "UPDATE videos SET status=?, stage=NULL, attempts=?, error=?, queued_at=?, updated_at=? WHERE id=?",
            ("queued" if retry else "failed", attempts, error[:1000], now if retry else None, now, video_id),
        )
        return retry


def put_back(video_id: int) -> None:
    """Return a video to the front of the queue without counting a failure (used when auto-pausing)."""
    with connect() as c:
        c.execute("UPDATE videos SET status='queued', stage=NULL, updated_at=? WHERE id=?", (time.time(), video_id))


def queue(ids: list[int] | None = None, scope: str = "pending", folder: str = "",
          category: str = "", q: str = "") -> int:
    """Put videos in the queue. Queuing by hand resets the retry counter."""
    now = time.time()
    with connect() as c:
        if ids:
            total = 0
            for chunk in range(0, len(ids), 900):
                part = ids[chunk:chunk + 900]
                marks = ",".join("?" * len(part))
                total += c.execute(
                    f"UPDATE videos SET status='queued', stage=NULL, attempts=0, queued_at=?, updated_at=? "
                    f"WHERE id IN ({marks}) AND status NOT IN ('queued','analyzing')",
                    [now, now, *part],
                ).rowcount
            return total
        if scope == "needs_audio":
            # Analyzed before speech was transcribed: analyze again so the transcript is used.
            where, args = _filters("done", category, folder, q)
            return c.execute(
                f"UPDATE videos SET status='queued', stage=NULL, attempts=0, queued_at=?, updated_at=?{where} "
                "AND audio_status IS NULL",
                [now, now, *args],
            ).rowcount
        statuses = {
            "pending": ("pending",), "failed": ("failed",),
            "unfinished": ("pending", "failed"), "all": ("pending", "failed", "done"),
        }.get(scope, ("pending",))
        marks = ",".join("?" * len(statuses))
        sql = (f"UPDATE videos SET status='queued', stage=NULL, attempts=0, queued_at=?, updated_at=? "
               f"WHERE status IN ({marks})")
        args: list = [now, now, *statuses]
        if folder:
            sql += " AND folder=?"
            args.append(folder)
        return c.execute(sql, args).rowcount


def cancel_queue() -> int:
    """Take every waiting video out of the queue (the one being analyzed finishes)."""
    with connect() as c:
        return c.execute(
            "UPDATE videos SET status='pending', stage=NULL, queued_at=NULL, updated_at=? WHERE status='queued'",
            (time.time(),),
        ).rowcount


def files_by_folder() -> dict[str, list[dict]]:
    """Every video's file, grouped by the folder it is in."""
    with connect() as c:
        rows = c.execute("SELECT id, file_path, source, status, audio_job FROM videos").fetchall()
    out: dict[str, list[dict]] = {}
    for r in rows:
        out.setdefault(os.path.dirname(r["file_path"]), []).append(dict(r))
    return out


def delete_video(video_id: int) -> dict | None:
    with connect() as c:
        row = c.execute("SELECT * FROM videos WHERE id=?", (video_id,)).fetchone()
        if not row:
            return None
        c.execute("DELETE FROM videos WHERE id=?", (video_id,))
        return dict(row)


# ---------- captions ----------

def queue_captions(ids: list[int] | None = None, rewrite: bool = False,
                   category: str = "", folder: str = "", q: str = "") -> int:
    """Queue caption writing for analyzed videos (by id, or everything matching the filters)."""
    now = time.time()
    with connect() as c:
        if ids:
            total = 0
            for chunk in range(0, len(ids), 900):
                part = ids[chunk:chunk + 900]
                marks = ",".join("?" * len(part))
                total += c.execute(
                    f"UPDATE videos SET seo_status='queued', seo_error=NULL, seo_queued_at=? "
                    f"WHERE id IN ({marks}) AND status='done' AND COALESCE(seo_status,'') NOT IN ('queued','writing')",
                    [now, *part],
                ).rowcount
            return total
        where, args = _filters("done", category, folder, q)
        cond = "COALESCE(seo_status,'') NOT IN ('queued','writing')" if rewrite else "(seo_status IS NULL OR seo_status='failed')"
        return c.execute(
            f"UPDATE videos SET seo_status='queued', seo_error=NULL, seo_queued_at=?{where} AND {cond}",
            [now, *args],
        ).rowcount


def claim_next_caption() -> dict | None:
    with connect() as c:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute(
            "SELECT * FROM videos WHERE seo_status='queued' ORDER BY seo_queued_at, id LIMIT 1"
        ).fetchone()
        if not row:
            return None
        c.execute("UPDATE videos SET seo_status='writing', updated_at=? WHERE id=?", (time.time(), row["id"]))
        return dict(row)


def save_captions(video_id: int, captions: dict) -> None:
    now = time.time()
    with connect() as c:
        c.execute(
            "UPDATE videos SET seo_json=?, seo_status='done', seo_error=NULL, seo_at=?, updated_at=? WHERE id=?",
            (json.dumps(captions, ensure_ascii=False), now, now, video_id),
        )


def caption_failure(video_id: int, error: str) -> None:
    with connect() as c:
        c.execute("UPDATE videos SET seo_status='failed', seo_error=?, updated_at=? WHERE id=?",
                  (error[:1000], time.time(), video_id))


def put_back_caption(video_id: int) -> None:
    with connect() as c:
        c.execute("UPDATE videos SET seo_status='queued' WHERE id=?", (video_id,))


def captions_of(video_id: int) -> dict | None:
    with connect() as c:
        row = c.execute("SELECT seo_json FROM videos WHERE id=? AND seo_status='done'", (video_id,)).fetchone()
        return json.loads(row["seo_json"]) if row and row["seo_json"] else None


def cancel_captions() -> int:
    with connect() as c:
        return c.execute("UPDATE videos SET seo_status=NULL, seo_queued_at=NULL WHERE seo_status='queued'").rowcount


# ---------- export with metadata ----------

def export_candidates(ids: list[int] | None = None, category: str = "", folder: str = "", q: str = "",
                      skip_copies: bool = True) -> list[dict]:
    """Analyzed videos to export as renamed copies (newest analysis first is not needed: folder order)."""
    with connect() as c:
        if ids:
            rows = []
            for chunk in range(0, len(ids), 900):
                part = ids[chunk:chunk + 900]
                marks = ",".join("?" * len(part))
                rows += c.execute(f"SELECT * FROM videos WHERE status='done' AND id IN ({marks})", part).fetchall()
        else:
            where, args = _filters("done", category, folder, q)
            rows = c.execute(f"SELECT * FROM videos{where} ORDER BY folder, file_name", args).fetchall()
        out = [dict(r) for r in rows]
        if skip_copies:
            out = [r for r in out if not r["duplicate_of"]]
        return out


def set_exported(video_id: int, path: str) -> None:
    with connect() as c:
        c.execute("UPDATE videos SET exported_path=?, exported_at=? WHERE id=?", (path, time.time(), video_id))


# ---------- export (spreadsheet) ----------

EXPORT_FIELDS = [
    "id", "file_path", "file_name", "folder", "duration_sec", "width", "height",
    "category", "subcategory", "scene", "footage_type", "description",
    "environment", "time_of_day", "camera_movement", "visual_style",
    "suggested_tags", "objects", "atmosphere", "duplicate_of", "model", "analyzed_at",
    "title", "youtube_title", "youtube_description", "youtube_hashtags",
    "instagram_caption", "instagram_hashtags", "tiktok_caption", "tiktok_hashtags",
    "facebook_caption", "facebook_hashtags", "exported_path",
    "speech_language", "speech_summary", "transcript",
]


def export_rows(category: str = "", folder: str = "", q: str = "") -> Iterator[dict]:
    """Every analyzed video matching the filters, flattened for CSV / JSON export."""
    where, args = _filters("done", category, folder, q)
    with connect() as c:
        for r in c.execute(f"SELECT * FROM videos{where} ORDER BY folder, file_name", args):
            a = json.loads(r["analysis_json"] or "{}")
            s = json.loads(r["seo_json"] or "{}") if r["seo_status"] == "done" else {}
            yt, ig, tt, fb = (s.get(k) or {} for k in ("youtube", "instagram", "tiktok", "facebook"))
            yield {
                "title": s.get("title"), "youtube_title": yt.get("title"), "youtube_description": yt.get("description"),
                "youtube_hashtags": yt.get("hashtags") or [], "instagram_caption": ig.get("caption"),
                "instagram_hashtags": ig.get("hashtags") or [], "tiktok_caption": tt.get("caption"),
                "tiktok_hashtags": tt.get("hashtags") or [], "facebook_caption": fb.get("caption"),
                "facebook_hashtags": fb.get("hashtags") or [], "exported_path": r["exported_path"],
                "speech_language": r["audio_lang"], "speech_summary": a.get("speech_summary"),
                "transcript": (r["transcript"] or "")[:3000],
                "id": r["id"], "file_path": r["file_path"], "file_name": r["file_name"], "folder": r["folder"],
                "duration_sec": r["duration_sec"], "width": r["width"], "height": r["height"],
                "category": r["category"], "subcategory": r["subcategory"], "scene": r["scene"],
                "footage_type": a.get("footage_type"), "description": r["description"],
                "environment": a.get("environment"), "time_of_day": a.get("time_of_day"),
                "camera_movement": a.get("camera_movement"), "visual_style": a.get("visual_style"),
                "suggested_tags": a.get("suggested_tags") or [], "objects": a.get("objects") or [],
                "atmosphere": a.get("atmosphere") or [], "duplicate_of": r["duplicate_of"],
                "model": r["model"],
                "analyzed_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(r["analyzed_at"])) if r["analyzed_at"] else None,
            }
