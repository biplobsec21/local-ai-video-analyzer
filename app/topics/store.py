"""Topic Search's own database (topics.db in the data folder): what the user marks and keeps here.

marks        things marked as used by hand: a video can be made elsewhere, where no tool here sees it
collections  lists of things to make reels of, and what is in them (kept)
heard        what is said in a download (listen.py)
vectors      what things mean, as numbers (meaning.py); made again when lost

Everything is kept by a key that outlives its row in the other databases (index.key_of), because a talk that is removed
and added again, or read again, gets new numbers."""

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from .. import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS marks (
    key      TEXT PRIMARY KEY,
    added_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS collections (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL UNIQUE COLLATE NOCASE,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS kept (
    collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
    key           TEXT NOT NULL,
    kind          TEXT NOT NULL,
    title         TEXT,                 -- to say what it was when it isn't in the library any more
    added_at      REAL NOT NULL,
    PRIMARY KEY (collection_id, key)
);
CREATE TABLE IF NOT EXISTS heard (
    path          TEXT PRIMARY KEY,
    language      TEXT,
    text          TEXT NOT NULL,        -- empty: nobody speaks in it
    segments_json TEXT NOT NULL,
    seconds       REAL,                 -- of the video
    took          REAL,                 -- seconds of work
    error         TEXT,
    at            REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS vectors (name TEXT PRIMARY KEY, vector BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
"""
_made: set[Path] = set()
_lock = threading.Lock()


@contextmanager
def connect():
    path = config.DATA_DIR / "topics.db"
    with _lock:
        new = path not in _made or not path.exists()
        conn = sqlite3.connect(path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        if new:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(SCHEMA)
            _made.add(path)
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def marks() -> set[str]:
    with connect() as c:
        return {r[0] for r in c.execute("SELECT key FROM marks")}


def mark(key: str, on: bool) -> None:
    with connect() as c:
        if on:
            c.execute("INSERT OR IGNORE INTO marks VALUES (?, ?)", (key, time.time()))
        else:
            c.execute("DELETE FROM marks WHERE key=?", (key,))


# ---------- collections ----------

def collections() -> list[dict]:
    """The newest first, with how many things are in each."""
    with connect() as c:
        return [dict(r) for r in c.execute("SELECT c.id, c.name, c.created_at, COUNT(k.key) AS items FROM collections c "
                                           "LEFT JOIN kept k ON k.collection_id=c.id GROUP BY c.id ORDER BY c.id DESC")]


def collection(cid: int) -> dict | None:
    with connect() as c:
        row = c.execute("SELECT id, name FROM collections WHERE id=?", (cid,)).fetchone()
        return row and {**dict(row), "kept": [dict(r) for r in c.execute(
            "SELECT key, kind, title FROM kept WHERE collection_id=? ORDER BY added_at DESC, rowid DESC", (cid,))]}


def add_collection(name: str) -> int | None:
    """Its id, or None when there is one with this name."""
    with connect() as c:
        row = c.execute("INSERT OR IGNORE INTO collections (name, created_at) VALUES (?, ?) RETURNING id", (name, time.time())).fetchone()
        return row and row[0]


def rename_collection(cid: int, name: str) -> bool:
    """False when another one has this name."""
    with connect() as c:
        try:
            c.execute("UPDATE collections SET name=? WHERE id=?", (name, cid))
        except sqlite3.IntegrityError:
            return False
    return True


def delete_collection(cid: int) -> None:
    with connect() as c:
        c.execute("DELETE FROM collections WHERE id=?", (cid,))


def keep(cid: int, key: str, kind: str, title: str, on: bool) -> None:
    with connect() as c:
        if on:
            c.execute("INSERT OR IGNORE INTO kept VALUES (?, ?, ?, ?, ?)", (cid, key, kind, title, time.time()))
        else:
            c.execute("DELETE FROM kept WHERE collection_id=? AND key=?", (cid, key))


def kept() -> dict[str, list[int]]:
    """{key: the collections it is in}"""
    out: dict[str, list[int]] = {}
    with connect() as c:
        for key, cid in c.execute("SELECT key, collection_id FROM kept"):
            out.setdefault(key, []).append(cid)
    return out


# ---------- what is said in the downloads ----------

def save_heard(path: str, segments: list[dict], language: str | None, seconds: float | None, took: float, error: str | None = None) -> None:
    text = " ".join(str(s.get("text") or "").strip() for s in segments).strip()
    parts = [{"start": s["start"], "end": s["end"], "text": s["text"]} for s in segments] if text else []
    with connect() as c:
        c.execute("INSERT OR REPLACE INTO heard VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                  (path, language, text, json.dumps(parts, ensure_ascii=False), seconds, took, error, time.time()))


def heard_paths() -> set[str]:
    with connect() as c:
        return {r[0] for r in c.execute("SELECT path FROM heard")}


def heard_counts() -> dict:
    with connect() as c:
        return dict(c.execute("SELECT COALESCE(SUM(error IS NULL), 0) AS videos, COALESCE(SUM(text <> ''), 0) AS speech, "
                              "COALESCE(SUM(error IS NOT NULL), 0) AS failed, COALESCE(SUM(CASE WHEN error IS NULL THEN took END), 0) AS took, "
                              "COALESCE(SUM(CASE WHEN error IS NULL THEN seconds END), 0) AS seconds FROM heard").fetchone())


def forget_failed() -> None:
    """Switched on again: what could not be read gets another try."""
    with connect() as c:
        c.execute("DELETE FROM heard WHERE error IS NOT NULL")


def setting(key: str) -> str | None:
    with connect() as c:
        row = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row and row[0]


def set_setting(key: str, value: str | None) -> None:
    with connect() as c:
        c.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", (key, value))


# ---------- what things mean ----------

def vectors() -> dict[str, bytes]:
    with connect() as c:
        return dict(c.execute("SELECT name, vector FROM vectors").fetchall())


def save_vectors(new: dict[str, bytes]) -> None:
    with connect() as c:
        c.executemany("INSERT OR REPLACE INTO vectors VALUES (?, ?)", new.items())
