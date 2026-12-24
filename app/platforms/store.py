"""Platforms' own database (platforms.db in the data folder): connected accounts and every upload.

accounts   one connected YouTube channel or Facebook Page: its id, @handle, title, picture and follower count
uploads    one file sent to an account: what was sent (title, description, tags, privacy), how far it got, the
           platform's address for the unfinished upload (so it can carry on after a restart) and the video id; the
           reel it is (Reel Generator project id) and the custom thumbnail sent with it
videos     every video of a channel or Page as the platform had it at the last sync (sync.py): title, visibility,
           views, ...; for Facebook also whether it is a reel, its address and its text
account_stats  one row a day per account: followers, videos and views after that day's last sync (growth over time)
video_stats    one row a day per video: its views, likes and comments after that day's last sync, kept KEEP_STAT_DAYS
               (what each video gained lately)
file_details  title, description, tags and thumbnail written by hand next to a video that isn't a reel (details.py)
syncs      the last syncs of each channel: when, what changed, or why it failed
settings   key/value: the channel address the user expects to connect, per platform

Login secrets (the OAuth client, the refresh token, the Meta app secret and Page tokens) are never stored here: they
live in the macOS Keychain (keychain.py).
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
    account_id    TEXT NOT NULL,           -- YouTube: the channel id (UC…); Facebook: the Page id
    handle        TEXT,                    -- @name
    title         TEXT,
    thumbnail     TEXT,
    followers     INTEGER,
    video_count   INTEGER,
    views         INTEGER,
    uploads_list  TEXT,                    -- YouTube: the channel's uploads playlist; Facebook: the Page's address
    email         TEXT,                    -- who signed in: the Google account, or the Facebook person's name
    category      TEXT,                    -- Facebook: the Page's category (e.g. "Religious organization")
    cover         TEXT,                    -- Facebook: the Page's cover photo (an address that Meta changes now and then)
    signed_in_at  REAL,                    -- the last sign-in (unknown for channels connected before this was kept)
    sign_in_ends  REAL,                    -- when Google ends that sign-in (apps in "Testing": 7 days); NULL = no end
    can_edit      INTEGER,                 -- YouTube: the sign-in lets the app change its videos (a scheduled time);
                                           -- Instagram: the Page's sign-in lets the app post to it
    link_id       INTEGER,                 -- Instagram: the Facebook Page (accounts.id) it is linked to and posts through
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
    thumbnail_next REAL,                    -- when to look again whether the video is ready for its thumbnail, or
                                            -- (set, on Facebook) whether it still shows it
    thumbnail_looks INTEGER NOT NULL DEFAULT 0,  -- how often that was looked at since it was set
    hidden         INTEGER NOT NULL DEFAULT 0,  -- 1: taken off the uploads list (still on the map of where reels are)
    publish_at     REAL,                    -- scheduled: YouTube makes the (private) video public at this time
    post_as        TEXT,                    -- NULL: a video or reel | story (Facebook and Instagram) |
                                            -- video (a wide one on a Page: not a reel) |
                                            -- post (words, photos or a link on a Page: posts.py; no video)
    post_json      TEXT,                    -- a post's {photos: [its files], link}
    ai_label       INTEGER NOT NULL DEFAULT 0,  -- 1: say it is made or changed with AI (the platform shows its label)
    created_at     REAL NOT NULL,
    updated_at     REAL NOT NULL,
    finished_at    REAL
);
CREATE INDEX IF NOT EXISTS idx_uploads_status ON uploads(status, id);
CREATE TABLE IF NOT EXISTS videos (
    account_id    INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    id            TEXT NOT NULL,            -- the platform's video id
    title         TEXT,
    published_at  TEXT,                     -- as YouTube says it (ISO time)
    thumbnail     TEXT,
    privacy       TEXT,                     -- private | unlisted | public
    publish_at    TEXT,                     -- private and scheduled to go public then (ISO time)
    upload_status TEXT,                     -- uploaded (still processing) | processed | failed | rejected
    problem       TEXT,                     -- why YouTube failed or rejected it
    views         INTEGER,
    likes         INTEGER,
    comments      INTEGER,
    duration      INTEGER,                  -- seconds
    kind          TEXT,                     -- Facebook: reel | video; NULL for YouTube
    url           TEXT,                     -- its address, when the platform gives one (Facebook)
    description   TEXT,                     -- Facebook: the post's text (reels rarely have a title)
    synced_at     REAL NOT NULL,            -- when the platform last said this
    removed_at    REAL,                     -- when a sync first found it gone from YouTube (kept for uploads from here)
    PRIMARY KEY (account_id, id)
);
CREATE INDEX IF NOT EXISTS idx_videos_published ON videos(account_id, published_at);
CREATE TABLE IF NOT EXISTS account_stats (
    account_id  INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    day         TEXT NOT NULL,              -- this Mac's date, YYYY-MM-DD
    followers   INTEGER,
    video_count INTEGER,
    views       INTEGER,                    -- YouTube: the channel's views; Facebook: its videos' views added up
    PRIMARY KEY (account_id, day)
);
CREATE TABLE IF NOT EXISTS video_stats (
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    video_id   TEXT NOT NULL,               -- videos.id
    day        TEXT NOT NULL,               -- this Mac's date, YYYY-MM-DD
    views      INTEGER,
    likes      INTEGER,
    comments   INTEGER,
    PRIMARY KEY (account_id, video_id, day)
);
CREATE INDEX IF NOT EXISTS idx_video_stats_day ON video_stats(account_id, day);
CREATE TABLE IF NOT EXISTS playlists (
    account_id   INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    id           TEXT NOT NULL,             -- the platform's playlist id
    position     INTEGER NOT NULL,          -- in the order YouTube lists them
    title        TEXT,
    description  TEXT,
    thumbnail    TEXT,
    published_at TEXT,                      -- when it was made (ISO time)
    privacy      TEXT,                      -- private | unlisted | public
    count        INTEGER,                   -- videos in it, as YouTube counts them
    items_json   TEXT NOT NULL DEFAULT '[]',  -- its videos in order: [{id, title, thumbnail, channel}]
    PRIMARY KEY (account_id, id)
);
CREATE TABLE IF NOT EXISTS file_details (
    path         TEXT PRIMARY KEY,          -- the video
    checksum     TEXT,                      -- media.fingerprint of the video: finds its copies
    text_path    TEXT,                      -- the .txt it was read from
    text_mtime   REAL,
    facebook_caption TEXT,                  -- its own words for Facebook ('' none); NULL: read before this was kept
    title        TEXT,
    titles_json  TEXT NOT NULL DEFAULT '[]',  -- other titles to pick
    description  TEXT NOT NULL DEFAULT '',
    tags_json    TEXT NOT NULL DEFAULT '[]',
    check_json   TEXT NOT NULL DEFAULT '[]',  -- to read before uploading: [{name, text}]
    notes_json   TEXT NOT NULL DEFAULT '[]',  -- the rest of the .txt: [{name, text}]
    thumb_path   TEXT,
    thumb_mtime  REAL,
    thumb_width  INTEGER,
    thumb_height INTEGER,
    read_at      REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_file_details_checksum ON file_details(checksum);
CREATE TABLE IF NOT EXISTS syncs (
    id          INTEGER PRIMARY KEY,
    account_id  INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    started_at  REAL NOT NULL,
    finished_at REAL NOT NULL,
    error       TEXT,                       -- NULL: it worked
    error_kind  TEXT,                       -- sign_in | quota | offline | other
    calls       INTEGER NOT NULL DEFAULT 0, -- requests to the platform (YouTube: 1 quota unit each)
    result_json TEXT NOT NULL DEFAULT '{}'  -- what changed (sync.compare)
);
CREATE INDEX IF NOT EXISTS idx_syncs_account ON syncs(account_id, id);
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
-- Which video file on this Mac a video on a channel or Page is: posted from here, found by match.py (same length,
-- shared words) or picked by hand. Finds the reels already on a Page that were posted some other way.
CREATE TABLE IF NOT EXISTS video_files (
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    video_id   TEXT NOT NULL,
    checksum   TEXT,                       -- exported.db files.checksum; NULL with how='none'
    project_id INTEGER,                    -- reels.db projects.id: the reel, when the file is one
    how        TEXT NOT NULL,              -- upload | match | hand | none (picked by hand: none of them)
    score      REAL,                       -- match: the words the two share
    linked_at  REAL NOT NULL,
    PRIMARY KEY (account_id, video_id)
);
CREATE INDEX IF NOT EXISTS idx_video_files_checksum ON video_files(checksum);
"""

UPLOAD_FIELDS = {"status", "bytes_sent", "session_url", "video_id", "error", "finished_at", "thumbnail_path",
                 "thumbnail_status", "thumbnail_error", "thumbnail_next", "thumbnail_looks", "project_id"}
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
        for col, kind in (("email", "TEXT"), ("signed_in_at", "REAL"), ("sign_in_ends", "REAL"),
                          ("views", "INTEGER"), ("category", "TEXT"), ("cover", "TEXT"), ("can_edit", "INTEGER"),
                          ("link_id", "INTEGER")):
            if col not in have:
                c.execute(f"ALTER TABLE accounts ADD COLUMN {col} {kind}")
        have = {r["name"] for r in c.execute("PRAGMA table_info(videos)")}
        for col in ("kind", "url", "description"):
            if col not in have:
                c.execute(f"ALTER TABLE videos ADD COLUMN {col} TEXT")
        if "facebook_caption" not in {r["name"] for r in c.execute("PRAGMA table_info(file_details)")}:
            c.execute("ALTER TABLE file_details ADD COLUMN facebook_caption TEXT")
        have = {r["name"] for r in c.execute("PRAGMA table_info(uploads)")}
        for col, kind in (("project_id", "INTEGER"), ("thumbnail_path", "TEXT"), ("thumbnail_status", "TEXT"),
                          ("thumbnail_error", "TEXT"), ("thumbnail_next", "REAL"),
                          ("hidden", "INTEGER NOT NULL DEFAULT 0"), ("publish_at", "REAL"), ("post_as", "TEXT"),
                          ("ai_label", "INTEGER NOT NULL DEFAULT 0"), ("thumbnail_looks", "INTEGER NOT NULL DEFAULT 0"),
                          ("post_json", "TEXT")):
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


# ---------- details written next to a video ----------

def _details(row) -> dict | None:
    if not row:
        return None
    d = dict(row)
    for k in ("titles", "tags", "check", "notes"):
        d[k] = json.loads(d.pop(f"{k}_json"))
    return d


def get_details(path: str) -> dict | None:
    with connect() as c:
        return _details(c.execute("SELECT * FROM file_details WHERE path=?", (path,)).fetchone())


def details_of(checksum: str) -> dict | None:
    """The ones read last for any copy of this video."""
    with connect() as c:
        return _details(c.execute("SELECT * FROM file_details WHERE checksum=? ORDER BY read_at DESC", (checksum,)).fetchone())


def save_details(d: dict) -> None:
    with connect() as c:
        c.execute(f"INSERT OR REPLACE INTO file_details({', '.join(d)}) VALUES({', '.join(f':{k}' for k in d)})", d)


# ---------- accounts ----------

def save_account(platform: str, info: dict) -> int:
    """Add or refresh a connected account from what the platform said about it."""
    now = time.time()
    with connect() as c:
        c.execute(
            """INSERT INTO accounts(platform, account_id, handle, title, thumbnail, followers, video_count, views,
                                    uploads_list, email, status, status_note, connected_at, checked_at)
               VALUES(?,?,?,?,?,?,?,?,?,?, 'connected', NULL, ?, ?)
               ON CONFLICT(platform, account_id) DO UPDATE SET handle=excluded.handle, title=excluded.title,
                 thumbnail=excluded.thumbnail, followers=excluded.followers, video_count=excluded.video_count,
                 views=excluded.views, uploads_list=excluded.uploads_list,
                 email=COALESCE(excluded.email, accounts.email), status='connected', status_note=NULL, checked_at=excluded.checked_at""",
            (platform, info["account_id"], info.get("handle"), info.get("title"), info.get("thumbnail"),
             info.get("followers"), info.get("video_count"), info.get("views"), info.get("uploads_list"), info.get("email"), now, now),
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


def set_sign_in(account_pk: int, ends_at: float | None, can_edit: bool | None = None) -> None:
    """A fresh sign-in, when Google said it ends (None: it doesn't), and whether it lets the app change videos."""
    with connect() as c:
        c.execute("UPDATE accounts SET signed_in_at=?, sign_in_ends=? WHERE id=?", (time.time(), ends_at, account_pk))
        if can_edit is not None:
            c.execute("UPDATE accounts SET can_edit=? WHERE id=?", (int(can_edit), account_pk))


def set_link(account_pk: int, link_id: int | None) -> None:
    with connect() as c:
        c.execute("UPDATE accounts SET link_id=? WHERE id=?", (link_id, account_pk))


def set_can_edit(account_pk: int, can_edit: bool) -> None:
    with connect() as c:
        c.execute("UPDATE accounts SET can_edit=? WHERE id=?", (int(can_edit), account_pk))


def set_publish_at(account_pk: int, video_id: str, iso: str, at: float) -> None:
    """A scheduled video's new time, changed from here, in the synced copy. The upload that sent it keeps the time it
    was sent with ("Sent … as scheduled for"), unless no sync has seen the video yet: then the upload is all there is."""
    with connect() as c:
        if not c.execute("UPDATE videos SET publish_at=? WHERE account_id=? AND id=?", (iso, account_pk, video_id)).rowcount:
            c.execute("UPDATE uploads SET publish_at=? WHERE account_id=? AND video_id=?", (at, account_pk, video_id))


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
    d["post"] = json.loads(d.pop("post_json") or "{}")
    return d


def add_upload(account_pk: int, item: dict) -> int:
    now = time.time()
    with connect() as c:
        cur = c.execute(
            """INSERT INTO uploads(account_id, file_path, file_name, file_size, fingerprint, title, description, tags_json,
                                   privacy, category_id, made_for_kids, reel_export_id, project_id, publish_at,
                                   post_as, ai_label, post_json, created_at, updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (account_pk, item["file_path"], item["file_name"], item["file_size"], item.get("fingerprint"), item["title"],
             item.get("description", ""), json.dumps(item.get("tags", []), ensure_ascii=False), item["privacy"],
             item.get("category_id", "22"), int(bool(item.get("made_for_kids"))), item.get("reel_export_id"),
             item.get("project_id"), item.get("publish_at"), item.get("post_as"), int(bool(item.get("ai_label"))),
             json.dumps(item["post"], ensure_ascii=False) if item.get("post") else None, now, now),
        )
        return cur.lastrowid


def uploads(account_pk: int | None = None, limit: int = 50) -> list[dict]:
    sql, args = "SELECT * FROM uploads WHERE hidden=0", []
    if account_pk is not None:
        sql += " AND account_id=?"
        args.append(account_pk)
    with connect() as c:
        return [_upload(r) for r in c.execute(sql + " ORDER BY id DESC LIMIT ?", [*args, limit])]


def page_posts(account_pk: int | None = None, limit: int = 50, hidden: bool = False) -> list[dict]:
    """The posts (words, photos, a link) sent or being sent to a Page, newest first."""
    with connect() as c:
        return [_upload(r) for r in c.execute(
            "SELECT * FROM uploads WHERE post_as='post' AND (? IS NULL OR account_id=?) AND (hidden=0 OR ?) "
            "ORDER BY id DESC LIMIT ?", (account_pk, account_pk, int(hidden), limit))]


def get_upload(upload_id: int) -> dict | None:
    with connect() as c:
        row = c.execute("SELECT * FROM uploads WHERE id=?", (upload_id,)).fetchone()
    return _upload(row) if row else None


INSTAGRAM_SEND_AHEAD = 30 * 60  # instagram.SEND_AHEAD


def claim_next_upload(now: float | None = None) -> dict | None:
    """The next queued upload, now marked uploading. Instagram can't schedule, and neither can a Page's story, so
    those wait in the queue: a scheduled Instagram post is taken INSTAGRAM_SEND_AHEAD before its time to be sent, and
    once sent (its container in session_url) again at its time, to be published; a Facebook story is taken at its time."""
    now = now or time.time()
    with connect() as c:
        row = c.execute(
            """SELECT u.* FROM uploads u JOIN accounts a ON a.id = u.account_id WHERE u.status='queued' AND (
                 (a.platform != 'instagram' AND COALESCE(u.post_as, '') != 'story') OR u.publish_at IS NULL
                 OR u.publish_at <= ? + CASE WHEN a.platform = 'instagram' AND COALESCE(u.session_url, '') = ''
                                             THEN ? ELSE 0 END)
               ORDER BY u.id LIMIT 1""", (now, INSTAGRAM_SEND_AHEAD)).fetchone()
        if not row:
            return None
        c.execute("UPDATE uploads SET status='uploading', error=NULL, updated_at=? WHERE id=?", (time.time(), row["id"]))
    up = _upload(row)
    up["status"] = "uploading"
    return up


def all_uploads() -> list[dict]:
    """Every video sent or being sent (not a Page's posts: page_posts)."""
    with connect() as c:
        return [_upload(r) for r in c.execute("SELECT * FROM uploads WHERE post_as IS NOT 'post' ORDER BY id DESC")]


def claim_due_thumbnail() -> dict | None:
    """A finished upload whose thumbnail waits for YouTube to finish processing the video, or whose cover was set on
    Facebook and may have been replaced, and is due a look."""
    with connect() as c:
        row = c.execute("SELECT * FROM uploads WHERE status='done' AND (thumbnail_status='waiting' "
                        "OR (thumbnail_status='set' AND thumbnail_next IS NOT NULL)) AND COALESCE(thumbnail_next, 0) <= ? ORDER BY thumbnail_next LIMIT 1", (time.time(),)).fetchone()
    return _upload(row) if row else None


def scheduled_uploads(account_pk: int, after: float) -> list[dict]:
    """Videos of this account scheduled to go public after `after` (not canceled or removed)."""
    with connect() as c:
        rows = c.execute("SELECT * FROM uploads WHERE account_id=? AND publish_at>? AND status!='canceled' AND post_as IS NOT 'post' "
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


# ---------- what YouTube has (sync.py) ----------

VIDEO_FIELDS = ("title", "published_at", "thumbnail", "privacy", "publish_at", "upload_status", "problem", "views",
                "likes", "comments", "duration", "kind", "url", "description")
PLAYLIST_FIELDS = ("title", "description", "thumbnail", "published_at", "privacy", "count")
KEEP_SYNCS = 20
KEEP_STAT_DAYS = 120  # daily numbers of each video; the account's own are kept for good (one row a day)


def today() -> str:
    return time.strftime("%Y-%m-%d")


def videos(account_pk: int | None = None) -> list[dict]:
    """The videos found by the last sync, newest first."""
    sql, args = "SELECT * FROM videos", []
    if account_pk is not None:
        sql += " WHERE account_id=?"
        args.append(account_pk)
    with connect() as c:
        return [dict(r) for r in c.execute(sql + " ORDER BY published_at DESC, id", args)]


def playlists(account_pk: int) -> list[dict] | None:
    """The channel's playlists as of the last sync, each with its videos. None: no sync has read playlists yet
    (the ones before the app knew about them)."""
    with connect() as c:
        rows = c.execute("SELECT * FROM playlists WHERE account_id=? ORDER BY position", (account_pk,)).fetchall()
        if not rows and not c.execute("SELECT 1 FROM syncs WHERE account_id=? AND error IS NULL AND "
                                      "json_extract(result_json, '$.playlists') IS NOT NULL", (account_pk,)).fetchone():
            return None
    out = [dict(r) for r in rows]
    for r in out:
        r["items"] = json.loads(r.pop("items_json") or "[]")
        del r["account_id"], r["position"]
    return out


def sent_videos(account_pk: int) -> dict[str, dict]:
    """Finished uploads of this account by video id, also the ones taken off the list."""
    with connect() as c:
        rows = c.execute("SELECT * FROM uploads WHERE account_id=? AND status='done' AND video_id IS NOT NULL "
                         "AND video_id != '' AND post_as IS NOT 'post' ORDER BY id", (account_pk,)).fetchall()
    return {r["video_id"]: _upload(r) for r in rows}


def save_sync(account_pk: int, channel: dict, found: list[dict], gone: list[str], keep: set[str],
              lists: list[dict], started_at: float, calls: int, result: dict) -> bool:
    """Write a finished sync in one go: the channel, its videos, the ones gone from the platform (`keep`: those
    uploaded from here stay, marked as removed; others are dropped), its playlists, today's numbers and what changed.
    False if the channel was disconnected meanwhile; nothing is written then."""
    now, day = time.time(), today()
    with connect() as c:
        cur = c.execute("UPDATE accounts SET handle=?, title=?, thumbnail=?, followers=?, video_count=?, views=?, "
                        "uploads_list=?, category=COALESCE(?, category), cover=COALESCE(?, cover), checked_at=? "
                        "WHERE id=? AND status!='disconnected'",
                        (channel["handle"], channel["title"], channel["thumbnail"], channel["followers"],
                         channel["video_count"], channel["views"], channel["uploads_list"], channel.get("category"),
                         channel.get("cover"), now, account_pk))
        if not cur.rowcount:
            return False
        c.execute("INSERT OR REPLACE INTO account_stats(account_id, day, followers, video_count, views) VALUES(?,?,?,?,?)",
                  (account_pk, day, channel["followers"], channel["video_count"], channel["views"]))
        c.executemany("INSERT OR REPLACE INTO video_stats(account_id, video_id, day, views, likes, comments) "
                      "VALUES(?,?,?,?,?,?)",
                      [(account_pk, v["id"], day, v.get("views"), v.get("likes"), v.get("comments")) for v in found
                       if v.get("views") is not None])
        c.execute("DELETE FROM video_stats WHERE account_id=? AND day < date(?, ?)",
                  (account_pk, day, f"-{KEEP_STAT_DAYS} days"))
        names = ", ".join(VIDEO_FIELDS)
        c.executemany(f"INSERT OR REPLACE INTO videos(account_id, id, {names}, synced_at) "
                      f"VALUES(?, ?, {', '.join('?' * len(VIDEO_FIELDS))}, ?)",
                      [(account_pk, v["id"], *(v.get(f) for f in VIDEO_FIELDS), now) for v in found])
        for vid in gone:
            if vid in keep:
                c.execute("INSERT INTO videos(account_id, id, synced_at, removed_at) VALUES(?,?,?,?) "
                          "ON CONFLICT(account_id, id) DO UPDATE SET synced_at=excluded.synced_at, "
                          "removed_at=COALESCE(removed_at, excluded.removed_at)", (account_pk, vid, now, now))
            else:
                c.execute("DELETE FROM videos WHERE account_id=? AND id=?", (account_pk, vid))
                c.execute("DELETE FROM video_stats WHERE account_id=? AND video_id=?", (account_pk, vid))
        c.execute("DELETE FROM playlists WHERE account_id=?", (account_pk,))
        c.executemany(f"INSERT INTO playlists(account_id, id, position, {', '.join(PLAYLIST_FIELDS)}, items_json) "
                      f"VALUES(?, ?, ?, {', '.join('?' * len(PLAYLIST_FIELDS))}, ?)",
                      [(account_pk, p["id"], i, *(p.get(f) for f in PLAYLIST_FIELDS),
                        json.dumps(p["items"], ensure_ascii=False)) for i, p in enumerate(lists)])
        _add_sync(c, account_pk, started_at, calls, result=result)
    return True


def save_failed_sync(account_pk: int, started_at: float, calls: int, error: str, kind: str) -> None:
    with connect() as c:
        _add_sync(c, account_pk, started_at, calls, error=error, kind=kind)


def _add_sync(c: sqlite3.Connection, account_pk: int, started_at: float, calls: int, result: dict | None = None,
              error: str | None = None, kind: str | None = None) -> None:
    c.execute("INSERT INTO syncs(account_id, started_at, finished_at, error, error_kind, calls, result_json) "
              "VALUES(?,?,?,?,?,?,?)", (account_pk, started_at, time.time(), error, kind, calls,
                                        json.dumps(result or {}, ensure_ascii=False)))
    # the last one that worked always stays: it says when the app's copy is from
    c.execute("DELETE FROM syncs WHERE account_id=:a AND id NOT IN "
              "(SELECT id FROM syncs WHERE account_id=:a ORDER BY id DESC LIMIT :n) "
              "AND id != COALESCE((SELECT MAX(id) FROM syncs WHERE account_id=:a AND error IS NULL), 0)",
              {"a": account_pk, "n": KEEP_SYNCS})


def syncs(account_pk: int, limit: int = KEEP_SYNCS) -> list[dict]:
    with connect() as c:
        rows = c.execute("SELECT * FROM syncs WHERE account_id=? ORDER BY id DESC LIMIT ?", (account_pk, limit)).fetchall()
    out = [dict(r) for r in rows]
    for r in out:
        r["result"] = json.loads(r.pop("result_json") or "{}")
    return out


def synced_at(account_pk: int) -> float | None:
    """When the last sync that worked finished."""
    with connect() as c:
        return c.execute("SELECT MAX(finished_at) t FROM syncs WHERE account_id=? AND error IS NULL",
                         (account_pk,)).fetchone()["t"]


def stats(account_pk: int, days: int = 90, window: int = 7) -> dict:
    """The account's daily numbers for the last `days` days (oldest first), and what each video gained in the last
    `window` days: its views now less its views on the last day before the window. A video published within the
    window gained all its views in it; one first seen in it, but older, gained what was seen since."""
    day = today()
    with connect() as c:
        rows = c.execute("SELECT day, followers, video_count, views FROM account_stats WHERE account_id=? "
                         "AND day > date(?, ?) ORDER BY day", (account_pk, day, f"-{days} days")).fetchall()
        since = c.execute("SELECT date(?, ?) d", (day, f"-{window} days")).fetchone()["d"]
        now = {r["video_id"]: dict(r) for r in c.execute(
            "SELECT s.video_id, s.views, s.likes, s.comments, s.day FROM video_stats s JOIN "
            "(SELECT video_id, MAX(day) day FROM video_stats WHERE account_id=:a GROUP BY video_id) m "
            "ON m.video_id=s.video_id AND m.day=s.day WHERE s.account_id=:a", {"a": account_pk})}
        base = {r["video_id"]: dict(r) for r in c.execute(
            "SELECT s.video_id, s.views, s.day FROM video_stats s JOIN "
            "(SELECT video_id, MAX(day) day FROM video_stats WHERE account_id=:a AND day<=:s GROUP BY video_id) m "
            "ON m.video_id=s.video_id AND m.day=s.day WHERE s.account_id=:a", {"a": account_pk, "s": since})}
        first = {r["video_id"]: dict(r) for r in c.execute(
            "SELECT s.video_id, s.views, s.day FROM video_stats s JOIN "
            "(SELECT video_id, MIN(day) day FROM video_stats WHERE account_id=:a AND day>:s GROUP BY video_id) m "
            "ON m.video_id=s.video_id AND m.day=s.day WHERE s.account_id=:a", {"a": account_pk, "s": since})}
        published = {r["id"]: r["published_at"] for r in c.execute(
            "SELECT id, published_at FROM videos WHERE account_id=?", (account_pk,))}
    gained = {}
    for vid, n in now.items():
        b = base.get(vid)
        if b:
            gained[vid] = max(0, (n["views"] or 0) - (b["views"] or 0))
        elif (published.get(vid) or "")[:10] > since:
            gained[vid] = n["views"] or 0
        elif first.get(vid) and first[vid]["day"] < n["day"]:
            gained[vid] = max(0, (n["views"] or 0) - (first[vid]["views"] or 0))
    measured = bool(base) or any(r["day"] <= since for r in rows)
    return {"days": [dict(r) for r in rows], "since": since, "window": window, "gained": gained, "measured": measured}


def forget_videos(account_pk: int) -> None:
    """Drop what was read from the platform for a channel or Page that is disconnected (the upload list stays)."""
    with connect() as c:
        c.execute("DELETE FROM video_files WHERE account_id=?", (account_pk,))
        c.execute("DELETE FROM videos WHERE account_id=?", (account_pk,))
        c.execute("DELETE FROM video_stats WHERE account_id=?", (account_pk,))
        c.execute("DELETE FROM account_stats WHERE account_id=?", (account_pk,))
        c.execute("DELETE FROM playlists WHERE account_id=?", (account_pk,))
        c.execute("DELETE FROM syncs WHERE account_id=?", (account_pk,))


# ---------- which file each video is (match.py) ----------

def video_files(account_pk: int | None = None) -> dict[tuple[int, str], dict]:
    """(account, video id) -> {checksum, project_id, how, score, linked_at}."""
    sql, args = "SELECT * FROM video_files", []
    if account_pk is not None:
        sql += " WHERE account_id=?"
        args.append(account_pk)
    with connect() as c:
        return {(r["account_id"], r["video_id"]): dict(r) for r in c.execute(sql, args)}


def link_video(account_pk: int, video_id: str, checksum: str | None, project_id: int | None, how: str,
               score: float | None = None) -> None:
    with connect() as c:
        c.execute("""INSERT INTO video_files(account_id, video_id, checksum, project_id, how, score, linked_at)
                     VALUES(?,?,?,?,?,?,?)
                     ON CONFLICT(account_id, video_id) DO UPDATE SET checksum=excluded.checksum,
                       project_id=excluded.project_id, how=excluded.how, score=excluded.score, linked_at=excluded.linked_at""",
                  (account_pk, video_id, checksum, project_id, how, score, time.time()))


def unlink_video(account_pk: int, video_id: str) -> None:
    with connect() as c:
        c.execute("DELETE FROM video_files WHERE account_id=? AND video_id=?", (account_pk, video_id))
