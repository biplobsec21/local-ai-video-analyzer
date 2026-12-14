"""The Image Generation library: data/images.db and the pictures in data/imagegen/.

images      every picture: made here (kind "made"), or added as a reference or a thumbnail to start from
            (kind "added"). A made picture keeps how it was made (mode, prompt, the references, the seed), so it can
            be made again or changed. status: queued, running, done, failed, canceled (added pictures: done).
settings    the ComfyUI address, if set on the page
"""

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from .. import config

DB_PATH = config.DATA_DIR / "images.db"
FILES = config.DATA_DIR / "imagegen"
MODES = ("create", "reference", "style", "thumbnail")

SCHEMA = """
CREATE TABLE IF NOT EXISTS images (
    id           INTEGER PRIMARY KEY,
    kind         TEXT NOT NULL,                 -- made | added
    mode         TEXT,                          -- create | reference | style | thumbnail (made pictures)
    status       TEXT NOT NULL DEFAULT 'done',  -- queued | running | done | failed | canceled
    step         TEXT,                          -- what it is doing now, while running
    error        TEXT,
    title        TEXT,                          -- the file name of an added picture, a short name of a made one
    prompt       TEXT,                          -- what the model was told (in full)
    request_json TEXT,                          -- what was asked on the page: text, tone, vibe, shape, references
    refs_json    TEXT,                          -- ids of the reference pictures it was made from
    design_json  TEXT,                          -- the picture's design as the vision model read it (cached)
    shape        TEXT,
    width        INTEGER,
    height       INTEGER,
    seed         INTEGER,
    model        TEXT,
    batch        TEXT,                          -- pictures asked for together share it
    file         TEXT,                          -- the PNG or JPEG, in data/imagegen/
    size_bytes   INTEGER,
    favourite    INTEGER NOT NULL DEFAULT 0,
    seconds      REAL,                          -- how long ComfyUI took
    created_at   REAL NOT NULL,
    finished_at  REAL
);
CREATE INDEX IF NOT EXISTS idx_images_status ON images(status);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
"""
JSON = ("request", "refs", "design")
_lock = threading.Lock()


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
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
    FILES.mkdir(parents=True, exist_ok=True)
    with connect() as c:
        c.executescript(SCHEMA)
        # work cut off by quitting the app runs again
        c.execute("UPDATE images SET status='queued', step=NULL WHERE status='running'")


def get_setting(key: str, default=None):
    try:
        with connect() as c:
            r = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    except sqlite3.Error:
        return default
    return json.loads(r["value"]) if r else default


def set_setting(key: str, value) -> None:
    with connect() as c:
        c.execute("INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                  (key, json.dumps(value)))


def _row(r: sqlite3.Row | None) -> dict | None:
    if r is None:
        return None
    out = dict(r)
    for k in JSON:
        out[k] = json.loads(out.pop(f"{k}_json") or "null")
    out["favourite"] = bool(out["favourite"])
    return out


def add(kind: str, **fields) -> int:
    cols = {"kind": kind, "created_at": time.time(), **fields}
    for k in JSON:
        if k in cols:
            cols[f"{k}_json"] = json.dumps(cols.pop(k), ensure_ascii=False)
    with connect() as c:
        return c.execute(f"INSERT INTO images({', '.join(cols)}) VALUES({', '.join('?' * len(cols))})",
                         list(cols.values())).lastrowid


def update(image_id: int, only_if: str | None = None, **fields) -> bool:
    """Change a picture's fields. only_if: only while its status is still this (so a picture stopped meanwhile stays
    stopped). Returns whether it was changed."""
    for k in JSON:
        if k in fields:
            fields[f"{k}_json"] = json.dumps(fields.pop(k), ensure_ascii=False)
    if not fields:
        return False
    sql = f"UPDATE images SET {', '.join(f'{k}=?' for k in fields)} WHERE id=?"
    args = [*fields.values(), image_id]
    if only_if:
        sql += " AND status=?"
        args.append(only_if)
    with connect() as c:
        return c.execute(sql, args).rowcount > 0


def get(image_id: int) -> dict | None:
    with connect() as c:
        return _row(c.execute("SELECT * FROM images WHERE id=?", (image_id,)).fetchone())


def listing(show: str = "all", limit: int = 300) -> list[dict]:
    """The library, newest first. show: all, made, added, thumbnails, favourites."""
    where = {"made": "kind='made'", "added": "kind='added'", "thumbnails": "mode='thumbnail'",
             "favourites": "favourite=1"}.get(show, "1=1")
    with connect() as c:
        return [_row(r) for r in c.execute(
            f"SELECT * FROM images WHERE {where} AND status != 'canceled' ORDER BY id DESC LIMIT ?", (limit,))]


def claim_next() -> dict | None:
    """The oldest queued picture, marked running (one at a time)."""
    with _lock, connect() as c:
        r = c.execute("SELECT * FROM images WHERE status='queued' ORDER BY id LIMIT 1").fetchone()
        if not r:
            return None
        c.execute("UPDATE images SET status='running', step='Starting' WHERE id=?", (r["id"],))
        return _row(r)


def counts() -> dict:
    with connect() as c:
        r = c.execute("SELECT SUM(status='queued') AS queued, SUM(status='running') AS running, "
                      "AVG(CASE WHEN seconds IS NOT NULL THEN seconds END) AS seconds FROM "
                      "(SELECT * FROM images WHERE kind='made' ORDER BY id DESC LIMIT 200)").fetchone()
    return {"queued": r["queued"] or 0, "running": r["running"] or 0, "typical_seconds": r["seconds"]}


def cancel_queued(batch: str | None = None) -> int:
    with connect() as c:
        if batch:
            return c.execute("UPDATE images SET status='canceled' WHERE status='queued' AND batch=?", (batch,)).rowcount
        return c.execute("UPDATE images SET status='canceled' WHERE status='queued'").rowcount


def delete(image_id: int) -> bool:
    im = get(image_id)
    if not im:
        return False
    with connect() as c:
        c.execute("DELETE FROM images WHERE id=?", (image_id,))
    for name in (im.get("file"), f"{image_id}-small.jpg"):
        if name:
            path = FILES / name
            if path.is_file() and path.resolve().parent == FILES.resolve():
                path.unlink()
    return True


def path_of(im: dict) -> Path | None:
    p = FILES / im["file"] if im and im.get("file") else None
    return p if p and p.is_file() else None
