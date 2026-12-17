"""The downloader's own database (downloads.db in the data folder): what was imported, what each post is, and
every file saved for it. Built to be joined with Footage Analyzer's library.db later:

locations    folders picked as download destinations, each with an optional friendly name
sources      a page, account or file content comes from, with the folder name (alias) and location last used
batches      one import (an extension file or pasted links), the folder it downloads into and what to save
items        one post in a batch and what happened to it; points at its media row
authors      who posted (platform, id, username, name, followers, verified …)
media        one row per post on a platform (shared by every batch it appears in): title, caption, post time,
             size, length, counts, sound, thumbnail address, and the details as JSON (meta_json, raw_json)
media_tags   hashtags, keywords, mentions and tagged people of a post
media_stats  views, likes, comments, shares and saves each time a post was seen (history)
files        every file saved: video, audio, thumbnail or image, with its size, length, codecs and the same
             fingerprint Footage Analyzer uses (videos.fingerprint), so files.path = videos.file_path or
             files.fingerprint = videos.fingerprint links the two databases
v_downloads  a view: each saved video or image with its post, author and source in one row

Login cookies that an imported file may contain are never stored.
"""

import json
import re
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from .. import config
from .common import parse_count

DB_PATH = config.DATA_DIR / "downloads.db"

FIND_FROM = 5  # characters a search by number needs: fewer match far too much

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
CREATE TABLE IF NOT EXISTS authors (
    id INTEGER PRIMARY KEY,
    platform TEXT NOT NULL,
    author_key TEXT NOT NULL,          -- the platform's id for the account, else its username
    username TEXT,
    name TEXT,
    url TEXT,
    avatar_url TEXT,
    verified INTEGER,
    followers INTEGER,
    following INTEGER,
    likes_total INTEGER,
    posts_count INTEGER,
    bio TEXT,
    raw_json TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    UNIQUE (platform, author_key)
);
CREATE TABLE IF NOT EXISTS media (
    id INTEGER PRIMARY KEY,
    platform TEXT NOT NULL,
    media_id TEXT NOT NULL,            -- the post's id on the platform (reel id, shortcode, pin id …)
    author_id INTEGER REFERENCES authors(id),
    kind TEXT,                         -- video | image
    product TEXT,                      -- reel | short | clip | pin | video …
    page_url TEXT,
    canonical_url TEXT,
    title TEXT,
    description TEXT,
    language TEXT,
    published_at REAL,                 -- unix time
    duration_ms INTEGER,
    width INTEGER,
    height INTEGER,
    view_count INTEGER,
    like_count INTEGER,
    comment_count INTEGER,
    share_count INTEGER,
    save_count INTEGER,
    music_id TEXT,
    music_title TEXT,
    music_artist TEXT,
    music_original INTEGER,
    location TEXT,
    category TEXT,
    link_url TEXT,                     -- where the post links to (Pinterest)
    thumbnail_url TEXT,
    meta_json TEXT,                    -- everything above and more, as one JSON object
    raw_json TEXT,                     -- the platform's own data for the post (trimmed of huge parts)
    details_at REAL,                   -- when the details were last read from the platform
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    UNIQUE (platform, media_id)
);
CREATE INDEX IF NOT EXISTS media_author ON media(author_id);
CREATE TABLE IF NOT EXISTS media_tags (
    media_ref INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,                -- hashtag | keyword | mention | tagged | category
    tag TEXT NOT NULL,
    PRIMARY KEY (media_ref, kind, tag)
);
CREATE INDEX IF NOT EXISTS media_tags_tag ON media_tags(tag);
CREATE TABLE IF NOT EXISTS media_stats (
    id INTEGER PRIMARY KEY,
    media_ref INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
    captured_at REAL NOT NULL,
    origin TEXT NOT NULL,              -- page (read from the platform) | export (the extension's file)
    view_count INTEGER,
    like_count INTEGER,
    comment_count INTEGER,
    share_count INTEGER,
    save_count INTEGER,
    views_text TEXT                    -- as shown, e.g. "3.5K"
);
CREATE INDEX IF NOT EXISTS media_stats_media ON media_stats(media_ref, captured_at);
CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY,
    media_ref INTEGER REFERENCES media(id) ON DELETE SET NULL,
    item_id INTEGER REFERENCES items(id) ON DELETE SET NULL,
    kind TEXT NOT NULL,                -- video | audio | thumbnail | image
    path TEXT NOT NULL UNIQUE,
    file_name TEXT NOT NULL,
    folder TEXT NOT NULL,
    ext TEXT,
    size_bytes INTEGER,
    fingerprint TEXT,                  -- same as Footage Analyzer's videos.fingerprint
    width INTEGER,
    height INTEGER,
    duration_ms INTEGER,
    fps REAL,
    video_codec TEXT,
    audio_codec TEXT,
    bitrate INTEGER,
    sample_rate INTEGER,
    channels INTEGER,
    quality TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS files_media ON files(media_ref, kind);
CREATE INDEX IF NOT EXISTS files_fingerprint ON files(fingerprint);
DROP VIEW IF EXISTS v_downloads;
CREATE VIEW v_downloads AS
SELECT f.id AS file_id, f.kind, f.path, f.fingerprint, f.size_bytes, f.width, f.height, f.duration_ms,
       f.video_codec, f.audio_codec, m.id AS media_ref, m.platform, m.media_id, m.product, m.page_url, m.title,
       m.description, m.published_at, m.view_count, m.like_count, m.comment_count, m.share_count, m.music_title,
       a.username AS author_username, a.name AS author_name, a.url AS author_url, s.slug AS source_slug,
       s.name AS source_name, b.id AS batch_id, b.folder AS batch_folder
FROM files f
LEFT JOIN media m ON m.id = f.media_ref
LEFT JOIN authors a ON a.id = m.author_id
LEFT JOIN items i ON i.id = f.item_id
LEFT JOIN batches b ON b.id = i.batch_id
LEFT JOIN sources s ON s.id = b.source_id
WHERE f.kind IN ('video', 'image');
"""

# Columns added after the first version; older databases get them on startup.
MIGRATIONS = {
    "batches": {
        "want_video": "ALTER TABLE batches ADD COLUMN want_video INTEGER NOT NULL DEFAULT 1",
        "want_audio": "ALTER TABLE batches ADD COLUMN want_audio INTEGER NOT NULL DEFAULT 0",
        "want_thumbnail": "ALTER TABLE batches ADD COLUMN want_thumbnail INTEGER NOT NULL DEFAULT 1",
    },
    "items": {
        "media_ref": "ALTER TABLE items ADD COLUMN media_ref INTEGER REFERENCES media(id)",
        "views_text": "ALTER TABLE items ADD COLUMN views_text TEXT",
        # the post's data as the extension saw it (Pinterest), so its page needn't be opened
        "given_json": "ALTER TABLE items ADD COLUMN given_json TEXT",
    },
}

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
        for table, cols in MIGRATIONS.items():
            have = {r["name"] for r in c.execute(f"PRAGMA table_info({table})")}
            for col, sql in cols.items():
                if col not in have:
                    c.execute(sql)
        c.execute("CREATE INDEX IF NOT EXISTS items_media_ref ON items(media_ref)")
        # a download cut off by quitting the app starts again
        c.execute("UPDATE items SET status='queued' WHERE status='downloading'")
        # items from before the media table: give each its media row, and record files already saved
        for r in c.execute("SELECT id, platform, media_id, page_url, views, status, file_path, file_size, quality, "
                           "duration_ms, title FROM items WHERE media_ref IS NULL").fetchall():
            ref = _media_ref(c, r["platform"], r["media_id"], r["page_url"])
            c.execute("UPDATE items SET media_ref=?, views_text=COALESCE(views_text, views) WHERE id=?", (ref, r["id"]))
            if r["title"] or r["duration_ms"]:
                c.execute("UPDATE media SET title=COALESCE(title, ?), duration_ms=COALESCE(duration_ms, ?) WHERE id=?",
                          (r["title"], r["duration_ms"], ref))
            if r["status"] == "done" and r["file_path"] and Path(r["file_path"]).is_file():
                kind = "video" if Path(r["file_path"]).suffix.lower() == ".mp4" else "image"
                _file_row(c, ref, r["id"], kind, Path(r["file_path"]), {"size_bytes": r["file_size"],
                                                                         "quality": r["quality"]})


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
        now = time.time()
        for it in items:
            ref = _media_ref(c, platform, it["media_id"], it["page_url"])
            c.execute("INSERT OR IGNORE INTO items (batch_id, platform, media_id, page_url, views, views_text, media_ref, "
                      "given_json) VALUES (?,?,?,?,?,?,?,?)",
                      (batch_id, platform, it["media_id"], it["page_url"], it.get("views"), it.get("views"), ref,
                       json.dumps(it["given"], ensure_ascii=False) if it.get("given") else None))
            if it.get("views"):  # what the extension saw: a stats snapshot
                c.execute("INSERT INTO media_stats (media_ref, captured_at, origin, view_count, views_text) "
                          "VALUES (?,?,?,?,?)", (ref, now, "export", parse_count(it["views"]), it["views"]))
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
            # a few pictures for the list's row, and how much it saved
            r["previews"] = [x["id"] for x in c.execute(
                "SELECT f.id FROM items i JOIN files f ON f.media_ref=i.media_ref AND f.kind IN ('thumbnail','image') "
                "WHERE i.batch_id=? GROUP BY i.id ORDER BY i.id LIMIT 6", (r["id"],))]
            r["bytes"] = c.execute(
                "SELECT COALESCE(SUM(f.size_bytes), 0) FROM files f WHERE f.item_id IN "
                "(SELECT id FROM items WHERE batch_id=?)", (r["id"],)).fetchone()[0]
        return rows


def summary() -> dict:
    """Totals for the page header: posts saved, files by kind, space used, accounts."""
    with connect() as c:
        files = {r["kind"]: {"count": r["n"], "bytes": r["b"] or 0} for r in c.execute(
            "SELECT kind, COUNT(*) n, SUM(size_bytes) b FROM files GROUP BY kind")}
        posts = c.execute("SELECT COUNT(DISTINCT media_ref) FROM files WHERE kind IN ('video','image','audio')").fetchone()[0]
        authors = c.execute("SELECT COUNT(*) FROM authors").fetchone()[0]
    return {"posts": posts, "authors": authors, "files": files,
            "bytes": sum(f["bytes"] for f in files.values())}


def items(batch_id: int) -> list[dict]:
    """The batch's posts with their details and saved files."""
    return _items("i.batch_id=? ORDER BY i.id", (batch_id,))


def find(q: str, limit: int = 60) -> list[dict]:
    """Posts of every list by their number (the post's id on its site) or the name of a saved file: a part of it, the
    whole number, or the file's name as Finder shows it, like "[1628040185583066].mp4"."""
    inside = re.search(r"\[([^\[\]]+)\]", q)
    name = (inside[1] if inside else re.sub(r"\.[A-Za-z0-9]{2,4}$", "", q.strip())).strip()
    if len(name) < FIND_FROM:
        return []
    like = "%" + re.sub(r"([\\%_])", r"\\\1", name) + "%"
    return _items("i.media_id LIKE ? ESCAPE '\\' OR i.media_ref IN (SELECT media_ref FROM files WHERE file_name LIKE ? "
                  "ESCAPE '\\') ORDER BY i.id DESC LIMIT ?", (like, like, limit))


def _items(where: str, args: tuple) -> list[dict]:
    with connect() as c:
        rows = [dict(r) for r in c.execute(
            "SELECT i.id, i.batch_id, i.media_id, i.page_url, i.views, i.status, i.quality, i.file_path, i.file_size, i.duration_ms, "
            "i.title, i.note, i.error, i.media_ref, m.title AS m_title, m.description, m.published_at, m.view_count, "
            "m.like_count, m.comment_count, m.share_count, m.kind, m.product, m.music_title, a.username AS author_username, "
            "a.name AS author_name FROM items i LEFT JOIN media m ON m.id=i.media_ref "
            "LEFT JOIN authors a ON a.id=m.author_id WHERE " + where,
            args,
        )]
        refs = [r["media_ref"] for r in rows if r["media_ref"]]
        files: dict[int, list] = {}
        for i in range(0, len(refs), 500):
            chunk = refs[i:i + 500]
            for f in c.execute(f"SELECT id, media_ref, kind, path, size_bytes, quality FROM files WHERE media_ref IN "
                               f"({','.join('?' * len(chunk))}) ORDER BY id", chunk):
                files.setdefault(f["media_ref"], []).append(dict(f))
    for r in rows:
        r["files"] = [f for f in files.get(r["media_ref"], []) if Path(f["path"]).is_file()]
    return rows


def start_batch(batch_id: int, location: str, folder: str, alias: str, want: dict | None = None) -> dict:
    """Point the batch at its folder, set what to save (video, audio, thumbnail) and queue its posts.
    Returns the counts."""
    want = {"video": True, "audio": False, "thumbnail": True, **(want or {})}
    now = time.time()
    skipped = 0
    with connect() as c:
        b = c.execute("SELECT * FROM batches WHERE id=?", (batch_id,)).fetchone()
        c.execute("UPDATE batches SET location=?, folder=?, started_at=COALESCE(started_at, ?), finished_at=NULL, "
                  "want_video=?, want_audio=?, want_thumbnail=? WHERE id=?",
                  (location, folder, now, int(want["video"]), int(want["audio"]), int(want["thumbnail"]), batch_id))
        c.execute("UPDATE sources SET folder_alias=?, location=?, updated_at=? WHERE id=?", (alias, location, now, b["source_id"]))
        # every post is queued: the downloader skips what is saved already and reads the details of the rest
        queued = c.execute("UPDATE items SET status='queued', queued_at=?, error=NULL WHERE batch_id=? "
                           "AND status IN ('new','cancelled')", (now, batch_id)).rowcount
    touch_location(location)
    return {"queued": queued, "skipped": skipped}


def fill_in(batch_id: int, want: dict) -> int:
    """Go over a started batch again: read every post's details and save the audio or thumbnails now asked for.
    Videos already saved aren't downloaded again. Returns how many posts were queued."""
    now = time.time()
    with connect() as c:
        c.execute("UPDATE batches SET want_audio=?, want_thumbnail=?, finished_at=NULL WHERE id=? AND started_at IS NOT NULL",
                  (int(want.get("audio", False)), int(want.get("thumbnail", True)), batch_id))
        # read the details again: counts change, and each read keeps a snapshot
        c.execute("UPDATE media SET details_at=NULL WHERE id IN (SELECT media_ref FROM items WHERE batch_id=? "
                  "AND status IN ('done','skipped','failed'))", (batch_id,))
        return c.execute("UPDATE items SET status='queued', queued_at=?, error=NULL WHERE batch_id=? "
                         "AND status IN ('done','skipped','failed')", (now, batch_id)).rowcount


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
            "SELECT i.*, b.folder, b.location, b.want_video, b.want_audio, b.want_thumbnail FROM items i "
            "JOIN batches b ON b.id=i.batch_id "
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


# ---------- posts, authors and files ----------

def _media_ref(c: sqlite3.Connection, platform: str, media_id: str, page_url: str | None) -> int:
    now = time.time()
    c.execute("INSERT INTO media (platform, media_id, page_url, created_at, updated_at) VALUES (?,?,?,?,?) "
              "ON CONFLICT (platform, media_id) DO UPDATE SET page_url=COALESCE(media.page_url, excluded.page_url)",
              (platform, media_id, page_url, now, now))
    return c.execute("SELECT id FROM media WHERE platform=? AND media_id=?", (platform, media_id)).fetchone()["id"]


def media_row(ref: int) -> dict | None:
    with connect() as c:
        r = c.execute("SELECT * FROM media WHERE id=?", (ref,)).fetchone()
        return dict(r) if r else None


AUTHOR_COLS = ("username", "name", "url", "avatar_url", "verified", "followers", "following", "likes_total",
               "posts_count", "bio")
MEDIA_COLS = ("kind", "product", "canonical_url", "title", "description", "language", "published_at", "duration_ms",
              "width", "height", "view_count", "like_count", "comment_count", "share_count", "save_count", "music_id",
              "music_title", "music_artist", "music_original", "location", "category", "link_url", "thumbnail_url")
STAT_COLS = ("view_count", "like_count", "comment_count", "share_count", "save_count")


def _json(value: object) -> str | None:
    return json.dumps(value, ensure_ascii=False, default=str) if value not in (None, {}, []) else None


def save_details(ref: int, details: dict) -> None:
    """Store what a platform said about a post: author, the post's fields, tags and a stats snapshot.
    Fields it didn't give keep their earlier value."""
    now = time.time()
    with connect() as c:
        author_id = None
        a = details.get("author") or {}
        key = str(a.get("id") or a.get("username") or "").strip()
        if key:
            vals = [a.get(k) for k in AUTHOR_COLS]
            c.execute(
                f"INSERT INTO authors (platform, author_key, {', '.join(AUTHOR_COLS)}, raw_json, created_at, updated_at) "
                f"VALUES (?,?,{','.join('?' * len(AUTHOR_COLS))},?,?,?) ON CONFLICT (platform, author_key) DO UPDATE SET "
                + ", ".join(f"{k}=COALESCE(excluded.{k}, {k})" for k in (*AUTHOR_COLS, "raw_json"))
                + ", updated_at=excluded.updated_at",
                (details["platform"], key, *vals, _json(a.get("raw")), now, now))
            author_id = c.execute("SELECT id FROM authors WHERE platform=? AND author_key=?",
                                  (details["platform"], key)).fetchone()["id"]
        fields = {k: details.get(k) for k in MEDIA_COLS}
        meta = {k: v for k, v in details.items() if k not in ("raw",) and v not in (None, "", [], {})}
        c.execute(
            "UPDATE media SET " + ", ".join(f"{k}=COALESCE(?, {k})" for k in MEDIA_COLS)
            + ", author_id=COALESCE(?, author_id), meta_json=COALESCE(?, meta_json), raw_json=COALESCE(?, raw_json), "
              "details_at=?, updated_at=? WHERE id=?",
            (*fields.values(), author_id, _json(meta), _json(details.get("raw")), now, now, ref))
        if "tags" in details:  # a fresh read replaces the post's tags
            c.execute("DELETE FROM media_tags WHERE media_ref=?", (ref,))
        for kind, tags in (details.get("tags") or {}).items():
            c.executemany("INSERT OR IGNORE INTO media_tags (media_ref, kind, tag) VALUES (?,?,?)",
                          [(ref, kind, str(t).strip()[:200]) for t in tags if str(t).strip()])
        if any(details.get(k) is not None for k in STAT_COLS):
            c.execute(f"INSERT INTO media_stats (media_ref, captured_at, origin, {', '.join(STAT_COLS)}) "
                      f"VALUES (?,?,?,{','.join('?' * len(STAT_COLS))})",
                      (ref, now, "page", *(details.get(k) for k in STAT_COLS)))


FILE_COLS = ("ext", "size_bytes", "fingerprint", "width", "height", "duration_ms", "fps", "video_codec", "audio_codec",
             "bitrate", "sample_rate", "channels", "quality")


def _file_row(c: sqlite3.Connection, ref: int | None, item_id: int | None, kind: str, path: Path, info: dict) -> None:
    now = time.time()
    vals = {k: info.get(k) for k in FILE_COLS}
    vals["ext"] = vals["ext"] or path.suffix.lower().lstrip(".")
    c.execute(
        f"INSERT INTO files (media_ref, item_id, kind, path, file_name, folder, {', '.join(FILE_COLS)}, created_at, updated_at) "
        f"VALUES (?,?,?,?,?,?,{','.join('?' * len(FILE_COLS))},?,?) ON CONFLICT (path) DO UPDATE SET "
        "media_ref=COALESCE(excluded.media_ref, media_ref), item_id=COALESCE(excluded.item_id, item_id), kind=excluded.kind, "
        + ", ".join(f"{k}=COALESCE(excluded.{k}, {k})" for k in FILE_COLS) + ", updated_at=excluded.updated_at",
        (ref, item_id, kind, str(path), path.name, str(path.parent), *vals.values(), now, now))


def save_file(ref: int | None, item_id: int | None, kind: str, path: Path, info: dict) -> None:
    with connect() as c:
        _file_row(c, ref, item_id, kind, path, info)


def file_of(ref: int, kind: str) -> str | None:
    """A saved file of this kind for the post that still exists (any folder)."""
    with connect() as c:
        for r in c.execute("SELECT path FROM files WHERE media_ref=? AND kind=? ORDER BY updated_at DESC", (ref, kind)):
            if Path(r["path"]).is_file():
                return r["path"]
    return None


def file_by_id(file_id: int) -> dict | None:
    with connect() as c:
        r = c.execute("SELECT * FROM files WHERE id=?", (file_id,)).fetchone()
        return dict(r) if r else None


def media_detail(ref: int) -> dict | None:
    """Everything stored about one post, for the details panel and for checking."""
    with connect() as c:
        m = c.execute("SELECT * FROM media WHERE id=?", (ref,)).fetchone()
        if not m:
            return None
        out = dict(m)
        out["meta"] = json.loads(out.pop("meta_json") or "{}")
        out.pop("raw_json", None)
        out["author"] = dict(a) if (a := c.execute("SELECT id, platform, author_key, username, name, url, avatar_url, "
                                                   "verified, followers, following, likes_total, posts_count, bio "
                                                   "FROM authors WHERE id=?", (m["author_id"],)).fetchone()) else None
        out["tags"] = [dict(t) for t in c.execute("SELECT kind, tag FROM media_tags WHERE media_ref=? ORDER BY kind, tag", (ref,))]
        out["stats"] = [dict(t) for t in c.execute("SELECT * FROM media_stats WHERE media_ref=? ORDER BY captured_at", (ref,))]
        out["files"] = [dict(f) for f in c.execute("SELECT * FROM files WHERE media_ref=? ORDER BY id", (ref,))]
        return out


def needs_probe(path: Path) -> bool:
    """True for a file not recorded yet, or recorded before its fingerprint was taken."""
    with connect() as c:
        r = c.execute("SELECT fingerprint FROM files WHERE path=?", (str(path),)).fetchone()
        return r is None or not r["fingerprint"]


def fill_media(ref: int, info: dict) -> None:
    """Frame size and length from the saved video, where the site didn't say."""
    with connect() as c:
        c.execute("UPDATE media SET width=COALESCE(width, ?), height=COALESCE(height, ?), "
                  "duration_ms=COALESCE(duration_ms, ?), kind=COALESCE(kind, ?) WHERE id=?",
                  (info.get("width"), info.get("height"), info.get("duration_ms"), info.get("kind"), ref))
