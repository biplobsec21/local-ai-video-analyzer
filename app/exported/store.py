"""Exported Items' own database (exported.db in the data folder).

folders   the folders the user added, or took off the list (hidden: also one the app found by itself)
files     every video found: its size, when it was changed, and its checksum, so that only new and changed files are
          read again

The checksum (media.fingerprint: the file's size and its start, middle and end) says which content it is, whatever the
file is called and wherever it is. Platforms keeps the same one with every upload.
"""

import sqlite3
import time
from contextlib import contextmanager

from .. import config

DB_PATH = config.DATA_DIR / "exported.db"
THUMBS_DIR = config.DATA_DIR / "exported-thumbs"

SCHEMA = """
CREATE TABLE IF NOT EXISTS folders (
    path     TEXT PRIMARY KEY,
    hidden   INTEGER NOT NULL DEFAULT 0,    -- 1: taken off the list, don't look in it
    added_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS files (
    path     TEXT PRIMARY KEY,
    size     INTEGER NOT NULL,
    mtime    REAL NOT NULL,
    checksum TEXT NOT NULL,
    duration REAL,
    width    INTEGER,
    height   INTEGER
);
CREATE INDEX IF NOT EXISTS idx_files_checksum ON files(checksum);
"""


@contextmanager
def connect():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init() -> None:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    with connect() as c:
        c.executescript(SCHEMA)


def folders() -> dict[str, bool]:
    """{path: hidden} of the folders the user added or took off."""
    with connect() as c:
        return {r["path"]: bool(r["hidden"]) for r in c.execute("SELECT * FROM folders ORDER BY added_at")}


def set_folder(path: str, hidden: bool) -> None:
    """Add a folder or take it off, with every folder in it: what was said about those before no longer counts."""
    with connect() as c:
        c.execute("DELETE FROM folders WHERE substr(path, 1, ?)=?", (len(path) + 1, f"{path}/"))
        c.execute("INSERT INTO folders(path, hidden, added_at) VALUES(?,?,?) "
                  "ON CONFLICT(path) DO UPDATE SET hidden=excluded.hidden", (path, int(hidden), time.time()))


def files() -> list[dict]:
    with connect() as c:
        return [dict(r) for r in c.execute("SELECT * FROM files ORDER BY mtime DESC, path")]


def files_of(checksum: str) -> list[dict]:
    with connect() as c:
        return [dict(r) for r in c.execute("SELECT * FROM files WHERE checksum=? ORDER BY path", (checksum,))]


def save_file(f: dict) -> None:
    with connect() as c:
        c.execute("INSERT OR REPLACE INTO files(path, size, mtime, checksum, duration, width, height) "
                  "VALUES(:path, :size, :mtime, :checksum, :duration, :width, :height)", f)


def forget_files(paths: list[str]) -> None:
    with connect() as c:
        c.executemany("DELETE FROM files WHERE path=?", [(p,) for p in paths])
