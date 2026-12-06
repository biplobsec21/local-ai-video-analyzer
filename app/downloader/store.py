"""The downloader's own database (downloads.db in the data folder): what was imported and what is saved where.

sources    a page or profile content comes from, with the folder name (alias) and location last used for it
batches    one imported file (e.g. the JSON from the Chrome extension) and the folder it downloads into
items      one video in a batch: queued, downloading, done, skipped or failed, and the saved file
locations  folders picked as download destinations, each with an optional friendly name

Login cookies that an imported file may contain are never stored.
"""

import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from .. import config

DB_PATH = config.DATA_DIR / "downloads.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS locations (
    id INTEGER PRIMARY KEY,
    path TEXT NOT NULL UNIQUE,
    label TEXT,
    created_at REAL NOT NULL,
    last_used_at REAL
);
CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY,
    platform TEXT NOT NULL,
    slug TEXT NOT NULL,
    name TEXT,
    url TEXT,
    followers TEXT,
    folder_alias TEXT,
    location TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    UNIQUE (platform, slug)
);
CREATE TABLE IF NOT EXISTS batches (
    id INTEGER PRIMARY KEY,
    source_id INTEGER NOT NULL REFERENCES sources(id),
    file_name TEXT,
    collected_at TEXT,
    location TEXT,
    folder TEXT,
    created_at REAL NOT NULL,
    started_at REAL,
    finished_at REAL
);
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY,
    batch_id INTEGER NOT NULL REFERENCES batches(id) ON DELETE CASCADE,
    platform TEXT NOT NULL,
    media_id TEXT NOT NULL,
    page_url TEXT,
    views TEXT,
    status TEXT NOT NULL DEFAULT 'new',
    quality TEXT,
    file_path TEXT,
    file_size INTEGER,
    duration_ms INTEGER,
    title TEXT,
    note TEXT,
    error TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    queued_at REAL,
    done_at REAL,
    UNIQUE (batch_id, media_id)
);
CREATE INDEX IF NOT EXISTS items_status ON items(status, queued_at);
CREATE INDEX IF NOT EXISTS items_media ON items(platform, media_id, status);
"""

STATUSES = ("new", "queued", "downloading", "done", "skipped", "failed", "cancelled")


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=30)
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


def init() -> None:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    with connect() as c:
        c.execute("PRAGMA journal_mode = WAL")
        c.executescript(SCHEMA)
        # a download cut off by quitting the app starts again
        c.execute("UPDATE items SET status='queued' WHERE status='downloading'")


# ---------- sources and batches ----------

def upsert_source(platform: str, slug: str, name: str, url: str, followers: str, folder_alias: str | None = None) -> dict:
    """folder_alias: the folder name a new source starts with (an existing source keeps its own)."""
    now = time.time()
    with connect() as c:
        c.execute(
            "INSERT INTO sources (platform, slug, name, url, followers, folder_alias, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?) "
            "ON CONFLICT (platform, slug) DO UPDATE SET name=COALESCE(excluded.name, name), "
            "url=COALESCE(excluded.url, url), followers=COALESCE(excluded.followers, followers), updated_at=excluded.updated_at",
            (platform, slug, name or None, url or None, followers or None, folder_alias, now, now),
        )
        return dict(c.execute("SELECT * FROM sources WHERE platform=? AND slug=?", (platform, slug)).fetchone())


def create_batch(source_id: int, file_name: str, collected_at: str, items: list[dict], platform: str) -> int:
    with connect() as c:
        cur = c.execute(
            "INSERT INTO batches (source_id, file_name, collected_at, created_at) VALUES (?,?,?,?)",
            (source_id, file_name, collected_at, time.time()),
        )
        batch_id = cur.lastrowid
        c.executemany(
            "INSERT OR IGNORE INTO items (batch_id, platform, media_id, page_url, views) VALUES (?,?,?,?,?)",
            [(batch_id, platform, it["media_id"], it["page_url"], it.get("views")) for it in items],
        )
        return batch_id


def saved_copy(c: sqlite3.Connection, platform: str, media_id: str) -> str | None:
    """Where this video was saved before, if that file is still there."""
    for r in c.execute(
        "SELECT file_path FROM items WHERE platform=? AND media_id=? AND status IN ('done','skipped') AND file_path IS NOT NULL "
        "ORDER BY done_at DESC",
        (platform, media_id),
    ):
        if Path(r["file_path"]).is_file():
            return r["file_path"]
    return None


def batch(batch_id: int) -> dict | None:
    with connect() as c:
        row = c.execute(
            "SELECT b.*, s.platform, s.slug, s.name AS source_name, s.url AS source_url, s.followers, "
            "s.folder_alias, s.location AS source_location FROM batches b JOIN sources s ON s.id=b.source_id WHERE b.id=?",
            (batch_id,),
        ).fetchone()
        if not row:
            return None
        out = dict(row)
        out["counts"] = _counts(c, batch_id)
        if not out["started_at"]:
            out["already_saved"] = sum(
                1 for r in c.execute("SELECT platform, media_id FROM items WHERE batch_id=?", (batch_id,))
                if saved_copy(c, r["platform"], r["media_id"])
            )
        return out


def _counts(c: sqlite3.Connection, batch_id: int) -> dict:
    counts = dict.fromkeys(STATUSES, 0)
    for r in c.execute("SELECT status, COUNT(*) n FROM items WHERE batch_id=? GROUP BY status", (batch_id,)):
        counts[r["status"]] = r["n"]
    counts["total"] = sum(counts[s] for s in STATUSES)
    return counts


def batches(limit: int = 50) -> list[dict]:
    with connect() as c:
        rows = [dict(r) for r in c.execute(
            "SELECT b.*, s.platform, s.slug, s.name AS source_name, s.folder_alias FROM batches b "
            "JOIN sources s ON s.id=b.source_id ORDER BY b.id DESC LIMIT ?",
            (limit,),
        )]
        for r in rows:
            r["counts"] = _counts(c, r["id"])
        return rows


def items(batch_id: int) -> list[dict]:
    with connect() as c:
        return [dict(r) for r in c.execute(
            "SELECT id, media_id, page_url, views, status, quality, file_path, file_size, duration_ms, title, note, error "
            "FROM items WHERE batch_id=? ORDER BY id",
            (batch_id,),
        )]


def start_batch(batch_id: int, location: str, folder: str, alias: str) -> dict:
    """Point the batch at its folder and queue every video that isn't saved yet. Returns the counts."""
    now = time.time()
    queued = skipped = 0
    with connect() as c:
        b = c.execute("SELECT * FROM batches WHERE id=?", (batch_id,)).fetchone()
        c.execute("UPDATE batches SET location=?, folder=?, started_at=COALESCE(started_at, ?), finished_at=NULL WHERE id=?",
                  (location, folder, now, batch_id))
        c.execute("UPDATE sources SET folder_alias=?, location=?, updated_at=? WHERE id=?", (alias, location, now, b["source_id"]))
        for r in c.execute("SELECT id, platform, media_id FROM items WHERE batch_id=? AND status IN ('new','cancelled')",
                           (batch_id,)).fetchall():
            existing = saved_copy(c, r["platform"], r["media_id"])
            if existing:
                c.execute("UPDATE items SET status='skipped', file_path=?, note='Saved before', done_at=? WHERE id=?",
                          (existing, now, r["id"]))
                skipped += 1
            else:
                c.execute("UPDATE items SET status='queued', queued_at=?, error=NULL WHERE id=?", (now, r["id"]))
                queued += 1
    touch_location(location)
    return {"queued": queued, "skipped": skipped}


def retry_failed(batch_id: int) -> int:
    with connect() as c:
        return c.execute(
            "UPDATE items SET status='queued', queued_at=?, error=NULL WHERE batch_id=? AND status='failed'",
            (time.time(), batch_id),
        ).rowcount


def cancel(batch_id: int) -> int:
    with connect() as c:
        n = c.execute("UPDATE items SET status='cancelled' WHERE batch_id=? AND status='queued'", (batch_id,)).rowcount
        _finish_if_done(c, batch_id)
        return n


def delete_batch(batch_id: int) -> bool:
    """Forget a batch and its records. Downloaded files stay where they are."""
    with connect() as c:
        if c.execute("SELECT 1 FROM items WHERE batch_id=? AND status='downloading'", (batch_id,)).fetchone():
            return False
        c.execute("DELETE FROM batches WHERE id=?", (batch_id,))
        return True


# ---------- the queue ----------

def claim_next() -> dict | None:
    """Take the next queued video (oldest first) and mark it as downloading."""
    with connect() as c:
        row = c.execute(
            "SELECT i.*, b.folder, b.location FROM items i JOIN batches b ON b.id=i.batch_id "
            "WHERE i.status='queued' ORDER BY i.queued_at, i.id LIMIT 1"
        ).fetchone()
        if not row:
            return None
        c.execute("UPDATE items SET status='downloading', attempts=attempts+1 WHERE id=?", (row["id"],))
        return dict(row)


def saved_elsewhere(platform: str, media_id: str) -> str | None:
    """A saved copy of this video that still exists (for a video queued in two lists at once)."""
    with connect() as c:
        return saved_copy(c, platform, media_id)


def requeue(item_id: int) -> None:
    with connect() as c:
        c.execute("UPDATE items SET status='queued' WHERE id=? AND status='downloading'", (item_id,))


def finish_item(item_id: int, status: str, **fields) -> None:
    allowed = {"quality", "file_path", "file_size", "duration_ms", "title", "note", "error"}
    sets = {k: v for k, v in fields.items() if k in allowed}
    cols = ", ".join(f"{k}=?" for k in sets)
    with connect() as c:
        c.execute(f"UPDATE items SET status=?, done_at=?{', ' + cols if cols else ''} WHERE id=?",
                  (status, time.time(), *sets.values(), item_id))
        batch_id = c.execute("SELECT batch_id FROM items WHERE id=?", (item_id,)).fetchone()["batch_id"]
        _finish_if_done(c, batch_id)


def _finish_if_done(c: sqlite3.Connection, batch_id: int) -> None:
    if not c.execute("SELECT 1 FROM items WHERE batch_id=? AND status IN ('queued','downloading')", (batch_id,)).fetchone():
        c.execute("UPDATE batches SET finished_at=? WHERE id=? AND started_at IS NOT NULL AND finished_at IS NULL",
                  (time.time(), batch_id))


def queue_counts() -> dict:
    with connect() as c:
        r = c.execute("SELECT SUM(status='queued') q, SUM(status='downloading') d FROM items").fetchone()
        return {"queued": r["q"] or 0, "downloading": r["d"] or 0}


# ---------- locations ----------

def touch_location(path: str, label: str | None = None) -> None:
    now = time.time()
    with connect() as c:
        c.execute(
            "INSERT INTO locations (path, label, created_at, last_used_at) VALUES (?,?,?,?) "
            "ON CONFLICT (path) DO UPDATE SET last_used_at=excluded.last_used_at, label=COALESCE(excluded.label, label)",
            (path, label, now, now),
        )


def locations() -> list[dict]:
    with connect() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM locations ORDER BY COALESCE(last_used_at, created_at) DESC")]
    for r in rows:
        r["available"] = Path(r["path"]).is_dir()
    return rows


def set_location_label(location_id: int, label: str) -> bool:
    with connect() as c:
        return c.execute("UPDATE locations SET label=? WHERE id=?", (label or None, location_id)).rowcount > 0


def forget_location(location_id: int) -> bool:
    with connect() as c:
        return c.execute("DELETE FROM locations WHERE id=?", (location_id,)).rowcount > 0
