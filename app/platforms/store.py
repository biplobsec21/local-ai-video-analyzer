"""Platforms' own database (platforms.db in the data folder): connected accounts and every upload.

accounts   one connected channel or page per platform: its id, @handle, title, picture and follower count
uploads    one file sent to an account: what was sent (title, description, tags, privacy), how far it got, the
           platform's address for the unfinished upload (so it can carry on after a restart) and the video id; the
           reel it is (Reel Generator project id) and the custom thumbnail sent with it
settings   key/value: the channel address the user expects to connect, per platform

Login secrets (the OAuth client and the refresh token) are never stored here: they live in the macOS Keychain
(keychain.py).
"""

import json
import sqlite3
import time
from contextlib import contextmanager

from .. import config

DB_PATH = config.DATA_DIR / "platforms.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id            INTEGER PRIMARY KEY,
    platform      TEXT NOT NULL,
    account_id    TEXT NOT NULL,           -- YouTube: the channel id (UC…)
    handle        TEXT,                    -- @name
    title         TEXT,
    thumbnail     TEXT,
    followers     INTEGER,
    video_count   INTEGER,
    uploads_list  TEXT,                    -- YouTube: the channel's uploads playlist
    email         TEXT,                    -- the Google account that signed in for this channel
    signed_in_at  REAL,                    -- the last sign-in (unknown for channels connected before this was kept)
    sign_in_ends  REAL,                    -- when Google ends that sign-in (apps in "Testing": 7 days); NULL = no end
    status        TEXT NOT NULL DEFAULT 'connected',  -- connected | expired (sign in again)
    status_note   TEXT,
    connected_at  REAL NOT NULL,
    checked_at    REAL,
    UNIQUE(platform, account_id)
);
CREATE TABLE IF NOT EXISTS uploads (
    id             INTEGER PRIMARY KEY,
    account_id     INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    file_path      TEXT NOT NULL,
    file_name      TEXT NOT NULL,
    file_size      INTEGER NOT NULL,
    fingerprint    TEXT,
    title          TEXT NOT NULL,
    description    TEXT NOT NULL DEFAULT '',
    tags_json      TEXT NOT NULL DEFAULT '[]',
    privacy        TEXT NOT NULL DEFAULT 'private',   -- private | unlisted | public
    category_id    TEXT NOT NULL DEFAULT '22',
    made_for_kids  INTEGER NOT NULL DEFAULT 0,
    status         TEXT NOT NULL DEFAULT 'queued',    -- queued | uploading | done | failed | canceled
    bytes_sent     INTEGER NOT NULL DEFAULT 0,
    session_url    TEXT,                    -- the platform's address for this unfinished upload
    video_id       TEXT,
    error          TEXT,
    reel_export_id INTEGER,                 -- reels.db exports.id when the file came from the Reel Generator
    project_id     INTEGER,                 -- reels.db projects.id: the reel this file is (wherever it was saved)
    thumbnail_path TEXT,                    -- a copy of the custom thumbnail to set once the video is processed
    thumbnail_status TEXT,                  -- NULL (none) | waiting | set | failed
    thumbnail_error TEXT,
    thumbnail_next REAL,                    -- when to look again whether the video is ready for its thumbnail
    hidden         INTEGER NOT NULL DEFAULT 0,  -- 1: taken off the uploads list (still on the map of where reels are)
    publish_at     REAL,                    -- scheduled: YouTube makes the (private) video public at this time
    created_at     REAL NOT NULL,
    updated_at     REAL NOT NULL,
    finished_at    REAL
);
CREATE INDEX IF NOT EXISTS idx_uploads_status ON uploads(status, id);
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

UPLOAD_FIELDS = {"status", "bytes_sent", "session_url", "video_id", "error", "finished_at", "thumbnail_path",
                 "thumbnail_status", "thumbnail_error", "thumbnail_next", "project_id"}
THUMBS_DIR = config.DATA_DIR / "platform-thumbnails"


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
        c.executescript(SCHEMA)
        have = {r["name"] for r in c.execute("PRAGMA table_info(accounts)")}
        for col, kind in (("email", "TEXT"), ("signed_in_at", "REAL"), ("sign_in_ends", "REAL")):
            if col not in have:
                c.execute(f"ALTER TABLE accounts ADD COLUMN {col} {kind}")
        have = {r["name"] for r in c.execute("PRAGMA table_info(uploads)")}
        for col, kind in (("project_id", "INTEGER"), ("thumbnail_path", "TEXT"), ("thumbnail_status", "TEXT"),
                          ("thumbnail_error", "TEXT"), ("thumbnail_next", "REAL"),
                          ("hidden", "INTEGER NOT NULL DEFAULT 0"), ("publish_at", "REAL")):
            if col not in have:
                c.execute(f"ALTER TABLE uploads ADD COLUMN {col} {kind}")
        # an upload cut off by quitting the app carries on from where the platform says it got to
        c.execute("UPDATE uploads SET status='queued' WHERE status='uploading'")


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
            c.execute("INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                      (key, value))


# ---------- accounts ----------

def save_account(platform: str, info: dict) -> int:
    """Add or refresh a connected account from what the platform said about it."""
    now = time.time()
    with connect() as c:
        c.execute(
            """INSERT INTO accounts(platform, account_id, handle, title, thumbnail, followers, video_count, uploads_list,
                                    email, status, status_note, connected_at, checked_at)
               VALUES(?,?,?,?,?,?,?,?,?, 'connected', NULL, ?, ?)
               ON CONFLICT(platform, account_id) DO UPDATE SET handle=excluded.handle, title=excluded.title,
                 thumbnail=excluded.thumbnail, followers=excluded.followers, video_count=excluded.video_count,
                 uploads_list=excluded.uploads_list,
                 email=COALESCE(excluded.email, accounts.email), status='connected', status_note=NULL, checked_at=excluded.checked_at""",
            (platform, info["account_id"], info.get("handle"), info.get("title"), info.get("thumbnail"),
             info.get("followers"), info.get("video_count"), info.get("uploads_list"), info.get("email"), now, now),
        )
        return c.execute("SELECT id FROM accounts WHERE platform=? AND account_id=?",
                         (platform, info["account_id"])).fetchone()["id"]


def accounts(platform: str | None = None) -> list[dict]:
    sql, args = "SELECT * FROM accounts", []
    if platform:
        sql += " WHERE platform=?"
        args.append(platform)
    with connect() as c:
        return [dict(r) for r in c.execute(sql + " ORDER BY connected_at DESC", args)]


def get_account(account_pk: int) -> dict | None:
    with connect() as c:
        row = c.execute("SELECT * FROM accounts WHERE id=?", (account_pk,)).fetchone()
    return dict(row) if row else None


def set_sign_in(account_pk: int, ends_at: float | None) -> None:
    """A fresh sign-in, and when Google said it ends (None: it doesn't)."""
    with connect() as c:
        c.execute("UPDATE accounts SET signed_in_at=?, sign_in_ends=? WHERE id=?", (time.time(), ends_at, account_pk))


def set_account_status(account_pk: int, status: str, note: str | None = None) -> None:
    with connect() as c:
        c.execute("UPDATE accounts SET status=?, status_note=?, checked_at=? WHERE id=?",
                  (status, note, time.time(), account_pk))


def delete_account(account_pk: int) -> None:
    with connect() as c:
        c.execute("DELETE FROM accounts WHERE id=?", (account_pk,))


# ---------- uploads ----------

def _upload(row: sqlite3.Row) -> dict:
    d = dict(row)
    d["tags"] = json.loads(d.pop("tags_json") or "[]")
    return d


def add_upload(account_pk: int, item: dict) -> int:
    now = time.time()
    with connect() as c:
        cur = c.execute(
            """INSERT INTO uploads(account_id, file_path, file_name, file_size, fingerprint, title, description, tags_json,
                                   privacy, category_id, made_for_kids, reel_export_id, project_id, publish_at,
                                   created_at, updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (account_pk, item["file_path"], item["file_name"], item["file_size"], item.get("fingerprint"), item["title"],
             item.get("description", ""), json.dumps(item.get("tags", []), ensure_ascii=False), item["privacy"],
             item.get("category_id", "22"), int(bool(item.get("made_for_kids"))), item.get("reel_export_id"),
             item.get("project_id"), item.get("publish_at"), now, now),
        )
        return cur.lastrowid


def uploads(account_pk: int | None = None, limit: int = 50) -> list[dict]:
    sql, args = "SELECT * FROM uploads WHERE hidden=0", []
    if account_pk is not None:
        sql += " AND account_id=?"
        args.append(account_pk)
    with connect() as c:
        return [_upload(r) for r in c.execute(sql + " ORDER BY id DESC LIMIT ?", [*args, limit])]


def get_upload(upload_id: int) -> dict | None:
    with connect() as c:
        row = c.execute("SELECT * FROM uploads WHERE id=?", (upload_id,)).fetchone()
    return _upload(row) if row else None


def claim_next_upload() -> dict | None:
    with connect() as c:
        row = c.execute("SELECT * FROM uploads WHERE status='queued' ORDER BY id LIMIT 1").fetchone()
        if not row:
            return None
        c.execute("UPDATE uploads SET status='uploading', error=NULL, updated_at=? WHERE id=?", (time.time(), row["id"]))
    up = _upload(row)
    up["status"] = "uploading"
    return up


def all_uploads() -> list[dict]:
    with connect() as c:
        return [_upload(r) for r in c.execute("SELECT * FROM uploads ORDER BY id DESC")]


def claim_due_thumbnail() -> dict | None:
    """A finished upload whose thumbnail waits for YouTube to finish processing the video, and is due a look."""
    with connect() as c:
        row = c.execute("SELECT * FROM uploads WHERE status='done' AND thumbnail_status='waiting' "
                        "AND COALESCE(thumbnail_next, 0) <= ? ORDER BY thumbnail_next LIMIT 1", (time.time(),)).fetchone()
    return _upload(row) if row else None


def scheduled_uploads(account_pk: int, after: float) -> list[dict]:
    """Uploads of this account scheduled to go public after `after` (not canceled or removed)."""
    with connect() as c:
        rows = c.execute("SELECT * FROM uploads WHERE account_id=? AND publish_at>? AND status!='canceled' "
                         "ORDER BY publish_at", (account_pk, after)).fetchall()
    return [_upload(r) for r in rows]


def update_upload(upload_id: int, **fields) -> None:
    bad = set(fields) - UPLOAD_FIELDS
    if bad:
        raise ValueError(f"unknown upload fields: {bad}")
    fields["updated_at"] = time.time()
    cols = ", ".join(f"{k}=?" for k in fields)
    with connect() as c:
        c.execute(f"UPDATE uploads SET {cols} WHERE id=?", [*fields.values(), upload_id])


def requeue_upload(upload_id: int) -> bool:
    with connect() as c:
        cur = c.execute("UPDATE uploads SET status='queued', error=NULL, updated_at=? "
                        "WHERE id=? AND status IN ('failed', 'canceled')", (time.time(), upload_id))
        return cur.rowcount > 0


def cancel_queued(upload_id: int) -> bool:
    with connect() as c:
        cur = c.execute("UPDATE uploads SET status='canceled', session_url=NULL, updated_at=? "
                        "WHERE id=? AND status='queued'", (time.time(), upload_id))
        return cur.rowcount > 0


def delete_upload(upload_id: int) -> bool:
    """Take an upload off the list: a finished one stays on the map of where each reel is (it is on the platform),
    a failed or canceled one is deleted."""
    with connect() as c:
        if c.execute("UPDATE uploads SET hidden=1 WHERE id=? AND status='done'", (upload_id,)).rowcount:
            return True
        cur = c.execute("DELETE FROM uploads WHERE id=? AND status IN ('failed', 'canceled')", (upload_id,))
        if cur.rowcount:
            (THUMBS_DIR / f"{upload_id}.jpg").unlink(missing_ok=True)
        return cur.rowcount > 0
