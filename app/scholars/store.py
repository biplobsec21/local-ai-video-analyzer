"""Talks by scholars (scholars.db in the data folder).

scholars  a speaker: name, and the language they usually speak (a hint for when Whisper is not sure)
talks     one video: its file, the post it was downloaded from, what is said (segments_json) and what it is about
          (title, topic, summary, points_json, parts_json)
quotes    passages of a talk worth sharing, copied from its transcript with their times; saved_at = marked by the user.
          With `hook` set (question, warning…) it is a hook instead: words to open a reel with
settings  the queue's pause

The footage library (library.db) is another file on purpose: everything there counts as footage.
"""

import json
import os
import sqlite3
import time
from contextlib import contextmanager

from .. import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS scholars (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL UNIQUE COLLATE NOCASE,
    language   TEXT,                              -- what they usually speak, e.g. 'en'; NULL = from their other talks
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS talks (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    scholar_id    INTEGER NOT NULL REFERENCES scholars(id),
    file_path     TEXT NOT NULL UNIQUE,
    file_name     TEXT NOT NULL,
    size_bytes    INTEGER,
    duration_sec  REAL,
    fingerprint   TEXT,
    origin_json   TEXT,                             -- the post: platform, title, url, views, published_at
    status        TEXT NOT NULL DEFAULT 'pending',  -- pending | queued | analyzing | done | failed | copy
    stage         TEXT,                             -- listening | reading, while analyzing
    copy_of       INTEGER,
    attempts      INTEGER NOT NULL DEFAULT 0,
    error         TEXT,
    speech        TEXT,                             -- speech | no_speech | no_audio
    language      TEXT,
    language_name TEXT,
    transcript    TEXT,
    segments_json TEXT,
    title         TEXT,                             -- NULL on a done talk: nothing was said to summarise
    topic         TEXT,
    summary       TEXT,
    points_json   TEXT,
    parts_json    TEXT,
    model         TEXT,
    analysis_ms   INTEGER,
    queued_at     REAL,
    analyzed_at   REAL,
    created_at    REAL NOT NULL,
    updated_at    REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS quotes (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    talk_id   INTEGER NOT NULL REFERENCES talks(id) ON DELETE CASCADE,
    pos       INTEGER NOT NULL,                     -- 0 = the strongest
    start_sec REAL NOT NULL,
    end_sec   REAL NOT NULL,
    text      TEXT NOT NULL,
    point     TEXT,                                 -- what it teaches, in English
    saved_at  REAL
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE INDEX IF NOT EXISTS talks_status  ON talks(status, queued_at, id);
CREATE INDEX IF NOT EXISTS talks_scholar ON talks(scholar_id);
CREATE INDEX IF NOT EXISTS talks_fp      ON talks(fingerprint);
CREATE INDEX IF NOT EXISTS quotes_talk   ON quotes(talk_id, pos);
CREATE INDEX IF NOT EXISTS quotes_saved  ON quotes(saved_at) WHERE saved_at IS NOT NULL;
"""

CHUNK = 900  # SQLite caps bound parameters

SORTS = {
    "newest": "t.id DESC",
    "oldest": "t.id",
    "longest": "t.duration_sec IS NULL, t.duration_sec DESC, t.id DESC",
    "shortest": "t.duration_sec IS NULL, t.duration_sec, t.id DESC",
    "views": "json_extract(t.origin_json, '$.views') IS NULL, json_extract(t.origin_json, '$.views') DESC, t.id DESC",
}
LENGTHS = {"short": (0, 90), "medium": (90, 600), "long": (600, 10**9)}  # seconds


def db_path():
    return config.DATA_DIR / "scholars.db"


@contextmanager
def connect():
    conn = sqlite3.connect(db_path(), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        with conn:
            yield conn
    finally:
        conn.close()


# Columns added later: (table, column, type)
ADDED = (
    ("talks", "hooks_at", "REAL"),       # when its hooks were looked for; NULL = not yet
    ("quotes", "hook", "TEXT"),          # the kind of hook (hooks.KINDS); NULL = a quote
    ("quotes", "part_start", "REAL"),    # a long talk: the part around the hook, to play after it
    ("quotes", "part_end", "REAL"),
)


def init() -> None:
    with connect() as c:
        c.execute("PRAGMA journal_mode = WAL")
        c.executescript(SCHEMA)
        for table, column, kind in ADDED:
            if column not in {r["name"] for r in c.execute(f"PRAGMA table_info({table})")}:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
        c.execute("UPDATE talks SET status='queued', stage=NULL WHERE status='analyzing'")  # cut off by quitting


def _parts(values: list) -> list[list]:
    return [values[i:i + CHUNK] for i in range(0, len(values), CHUNK)]


def get_setting(key: str) -> str | None:
    with connect() as c:
        r = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return r["value"] if r else None


def set_setting(key: str, value: str | None) -> None:
    with connect() as c:
        c.execute("DELETE FROM settings WHERE key=?", (key,))
        if value is not None:
            c.execute("INSERT INTO settings (key, value) VALUES (?, ?)", (key, value))


# ---------- scholars ----------

def scholar_id(name: str, language: str | None = None) -> int:
    """The scholar with this name, made when new. A language given here only fills in a new one."""
    with connect() as c:
        c.execute("INSERT OR IGNORE INTO scholars (name, language, created_at) VALUES (?, ?, ?)",
                  (name, language or None, time.time()))
        return c.execute("SELECT id FROM scholars WHERE name=?", (name,)).fetchone()["id"]


def scholars() -> list[dict]:
    with connect() as c:
        return [dict(r) for r in c.execute(
            """SELECT s.id, s.name, s.language, COUNT(t.id) AS talks, COALESCE(SUM(t.status='done'), 0) AS done,
                      COALESCE(SUM(t.status='pending'), 0) AS pending, COALESCE(SUM(t.status='failed'), 0) AS failed,
                      COALESCE(SUM(CASE WHEN t.status='pending' THEN COALESCE(t.duration_sec, 120) END), 0) AS pending_sec
               FROM scholars s LEFT JOIN talks t ON t.scholar_id=s.id AND t.status<>'copy'
               GROUP BY s.id ORDER BY s.name COLLATE NOCASE""")]


def usual_language(sid: int) -> str | None:
    """The language most of a scholar's talks so far are in."""
    with connect() as c:
        rows = c.execute("SELECT language, COUNT(*) AS n FROM talks WHERE scholar_id=? AND status='done' AND title IS NOT NULL "
                         "AND language IS NOT NULL GROUP BY language ORDER BY n DESC", (sid,)).fetchall()
    total = sum(r["n"] for r in rows)
    return rows[0]["language"] if total >= 3 and rows[0]["n"] >= total * 0.6 else None


def update_scholar(sid: int, name: str, language: str | None) -> bool:
    """False when another scholar already has that name."""
    try:
        with connect() as c:
            c.execute("UPDATE scholars SET name=?, language=? WHERE id=?", (name, language or None, sid))
        return True
    except sqlite3.IntegrityError:
        return False


def delete_scholar(sid: int) -> bool:
    """Only a scholar without talks can go."""
    with connect() as c:
        return c.execute("DELETE FROM scholars WHERE id=? AND NOT EXISTS (SELECT 1 FROM talks WHERE scholar_id=?)",
                         (sid, sid)).rowcount > 0


# ---------- adding and removing ----------

def known_paths(paths: list[str]) -> set[str]:
    """Which of these files are talks. The footage library leaves them out."""
    if not paths or not db_path().exists():
        return set()
    out: set[str] = set()
    with connect() as c:
        for part in _parts(paths):
            out |= {r[0] for r in c.execute(f"SELECT file_path FROM talks WHERE file_path IN ({','.join('?' * len(part))})", part)}
    return out


def all_paths() -> set[str]:
    if not db_path().exists():
        return set()
    with connect() as c:
        return {r[0] for r in c.execute("SELECT file_path FROM talks")}


def add_talks(rows: list[dict], sid: int, analyze: bool) -> int:
    """rows: {"path", "size_bytes", "duration_sec", "fingerprint", "origin"}. Returns how many were new."""
    now = time.time()
    with connect() as c:
        before = c.total_changes
        c.executemany(
            """INSERT OR IGNORE INTO talks (scholar_id, file_path, file_name, size_bytes, duration_sec, fingerprint,
                   origin_json, status, queued_at, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            [(sid, r["path"], os.path.basename(r["path"]), r.get("size_bytes"), r.get("duration_sec"),
              r.get("fingerprint"), json.dumps(r["origin"], ensure_ascii=False) if r.get("origin") else None,
              "queued" if analyze else "pending", now if analyze else None, now, now) for r in rows])
        return c.total_changes - before


def remove(ids: list[int]) -> list[dict]:
    """Forget talks; their files stay. Returns the removed rows (not those being analyzed)."""
    out = []
    with connect() as c:
        for part in _parts(ids):
            marks = ",".join("?" * len(part))
            rows = c.execute(f"SELECT * FROM talks WHERE id IN ({marks}) AND status<>'analyzing'", part).fetchall()
            c.executemany("DELETE FROM talks WHERE id=?", [(r["id"],) for r in rows])
            out += [dict(r) for r in rows]
    return out


# ---------- reading ----------

LIST = """t.id, t.scholar_id, s.name AS scholar, t.file_name, t.duration_sec, t.status, t.stage, t.error, t.speech,
 t.language, t.language_name, t.title, t.topic, t.summary, t.origin_json, t.copy_of, t.analyzed_at"""
FROM = "talks t JOIN scholars s ON s.id=t.scholar_id"


def _like(q: str) -> str:
    safe = q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{safe}%"


def _filters(scholar: int | list[int] = 0, topic: str = "", language: str = "", length: str = "", status: str = "",
             q: str = "") -> tuple[str, list]:
    where, args = [], []
    if status == "active":
        where.append("t.status IN ('queued','analyzing')")
    elif status == "silent":
        where.append("t.status='done' AND t.title IS NULL")
    elif status:
        where.append("t.status=?")
        args.append(status)
    else:
        where.append("t.status<>'copy'")
    if isinstance(scholar, list):
        if scholar:
            where.append(f"t.scholar_id IN ({','.join('?' * len(scholar))})")
            args += scholar
        scholar = 0
    for column, value in (("t.scholar_id", scholar), ("t.topic", topic), ("t.language", language)):
        if value:
            where.append(f"{column}=?")
            args.append(value)
    if length in LENGTHS:
        where.append("t.duration_sec>=? AND t.duration_sec<?")
        args += LENGTHS[length]
    if q.strip():
        fields = ("t.title", "t.summary", "t.points_json", "t.transcript", "s.name", "t.origin_json", "t.file_name")
        where.append("(" + " OR ".join(f"{f} LIKE ? ESCAPE '\\'" for f in fields) + ")")
        args += [_like(q)] * len(fields)
    return " WHERE " + " AND ".join(where), args


def _origin(row: dict) -> dict:
    row["origin"] = json.loads(row.pop("origin_json") or "null")
    return row


def _snippet(segments: list[dict], q: str) -> dict | None:
    """The first place a word is said: {"start", "text"}. A phrase may run over two pieces of the transcript."""
    want = " ".join(q.lower().split())
    for i, s in enumerate(segments):
        nxt = segments[i + 1]["text"] if i + 1 < len(segments) else ""
        if want in s["text"].lower():
            return {"start": s["start"], "text": s["text"]}
        if want in f"{s['text']} {nxt}".lower() and want not in nxt.lower():
            return {"start": s["start"], "text": f"{s['text']} {nxt}"}
    return None


def talks(sort: str = "newest", limit: int = 30, offset: int = 0, **filters) -> tuple[list[dict], int]:
    where, args = _filters(**filters)
    q = filters.get("q", "").strip()
    with connect() as c:
        total = c.execute(f"SELECT COUNT(*) FROM {FROM}{where}", args).fetchone()[0]
        rows = [_origin(dict(r)) for r in c.execute(
            f"SELECT {LIST}{', t.segments_json' if q else ''} FROM {FROM}{where} "
            f"ORDER BY {SORTS.get(sort, SORTS['newest'])} LIMIT ? OFFSET ?", [*args, limit, offset])]
        best = {r["talk_id"]: dict(r) for r in c.execute(
            f"SELECT * FROM quotes WHERE talk_id IN ({','.join('?' * len(rows))}) AND hook IS NULL ORDER BY pos DESC",
            [r["id"] for r in rows])} if rows else {}
    for r in rows:
        r["quote"] = best.get(r["id"])
        if q:
            r["found"] = _snippet(json.loads(r.pop("segments_json") or "[]"), q)
    return rows, total


READ = "t.status='done' AND t.title IS NOT NULL"  # a talk with something said in it, ready to make a reel of


def speakers() -> list[dict]:
    """The scholars with talks to make reels of, the most talks first: {"id", "name", "talks"}."""
    with connect() as c:
        return [dict(r) for r in c.execute(f"SELECT s.id, s.name, COUNT(*) AS talks FROM {FROM} WHERE {READ} "
                                           "GROUP BY s.id ORDER BY talks DESC, s.name COLLATE NOCASE")]


def scholars_of(paths: list[str], fingerprints: list[str]) -> dict[str, int]:
    """Whose talks these files are: {path or fingerprint: scholar id}."""
    out: dict[str, int] = {}
    with connect() as c:
        for column, values in (("file_path", paths), ("fingerprint", fingerprints)):
            for part in _parts(values):
                out.update((r[0], r[1]) for r in c.execute(
                    f"SELECT {column}, scholar_id FROM talks WHERE {column} IN ({','.join('?' * len(part))})", part))
    return out


def for_reels(sort: str = "newest", **filters) -> list[dict]:
    """Every talk that can become a reel, in short: to count, leave out and page before the rest is read."""
    where, args = _filters(**filters)
    with connect() as c:
        return [dict(r) for r in c.execute(f"SELECT t.id, t.scholar_id, t.topic, t.file_path, t.fingerprint FROM {FROM}{where} AND {READ} "
                                           f"ORDER BY {SORTS.get(sort, SORTS['newest'])}", args)]


def with_hooks(ids: list[int]) -> list[dict]:
    """These talks, in this order, with their transcript and hooks (the ones the user saved first, then the strongest)."""
    if not ids:
        return []
    marks = ",".join("?" * len(ids))
    with connect() as c:
        rows = {r["id"]: {**dict(r), "hooks": []} for r in c.execute(
            f"SELECT t.id, t.scholar_id, s.name AS scholar, t.title, t.topic, t.language, t.duration_sec, t.file_path, t.fingerprint, "
            f"t.segments_json FROM {FROM} WHERE t.id IN ({marks})", ids)}
        for h in c.execute(f"SELECT * FROM quotes WHERE talk_id IN ({marks}) AND hook IS NOT NULL ORDER BY saved_at IS NULL, pos", ids):
            rows[h["talk_id"]]["hooks"].append(dict(h))
    return [rows[i] for i in ids if i in rows]


def talk(talk_id: int) -> dict | None:
    with connect() as c:
        r = c.execute(f"SELECT t.*, s.name AS scholar, s.language AS scholar_language FROM {FROM} WHERE t.id=?",
                      (talk_id,)).fetchone()
        if not r:
            return None
        out = _origin(dict(r))
        for key in ("segments", "points", "parts"):
            out[key] = json.loads(out.pop(f"{key}_json") or "[]")
        said = [dict(x) for x in c.execute("SELECT * FROM quotes WHERE talk_id=? ORDER BY pos", (talk_id,))]
        out["quotes"] = [x for x in said if not x["hook"]]
        out["hooks"] = [x for x in said if x["hook"]]
        return out


def quotes(saved: bool = False, hooks: bool = False, limit: int = 40, offset: int = 0, q: str = "",
           **filters) -> tuple[list[dict], int]:
    """Quotes (or hooks) of every talk that matches, the strongest of each talk first; saved: the ones the user marked,
    of both kinds, newest first."""
    where, args = _filters(**filters)
    where += " AND x.saved_at IS NOT NULL" if saved else f" AND x.hook IS {'NOT ' if hooks else ''}NULL"
    if q.strip():
        where += " AND (x.text LIKE ? ESCAPE '\\' OR x.point LIKE ? ESCAPE '\\' OR t.file_name LIKE ? ESCAPE '\\')"
        args += [_like(q)] * 3
    tables = f"quotes x JOIN talks t ON t.id=x.talk_id JOIN scholars s ON s.id=t.scholar_id{where}"
    with connect() as c:
        total = c.execute(f"SELECT COUNT(*) FROM {tables}", args).fetchone()[0]
        rows = [dict(r) for r in c.execute(
            f"SELECT x.*, t.title, t.topic, t.language, s.name AS scholar FROM {tables} "
            f"ORDER BY {'x.saved_at DESC' if saved else 'x.pos, t.id DESC'} LIMIT ? OFFSET ?", [*args, limit, offset])]
    return rows, total


def save_quote(quote_id: int, on: bool) -> bool:
    with connect() as c:
        return c.execute("UPDATE quotes SET saved_at=? WHERE id=?", (time.time() if on else None, quote_id)).rowcount > 0


def summary() -> dict:
    with connect() as c:
        counts = dict.fromkeys(("pending", "queued", "analyzing", "done", "failed", "copy"), 0)
        counts |= {r[0]: r[1] for r in c.execute("SELECT status, COUNT(*) FROM talks GROUP BY status")}
        waiting = c.execute("SELECT COUNT(*), COALESCE(SUM(COALESCE(duration_sec, 120)), 0) FROM talks "
                            "WHERE status IN ('queued','analyzing')").fetchone()
        return {
            "counts": counts,
            "total": sum(n for k, n in counts.items() if k != "copy"),
            "silent": c.execute("SELECT COUNT(*) FROM talks WHERE status='done' AND title IS NULL").fetchone()[0],
            "topics": [dict(r) for r in c.execute("SELECT topic AS id, COUNT(*) AS count FROM talks WHERE status='done' "
                                                  "AND topic IS NOT NULL GROUP BY topic ORDER BY count DESC")],
            "languages": [dict(r) for r in c.execute(
                "SELECT language AS id, MAX(language_name) AS name, COUNT(*) AS count FROM talks WHERE status='done' "
                "AND language IS NOT NULL GROUP BY language ORDER BY count DESC")],
            "quotes": c.execute("SELECT COUNT(*) FROM quotes WHERE hook IS NULL").fetchone()[0],
            "hooks": c.execute("SELECT COUNT(*) FROM quotes WHERE hook IS NOT NULL").fetchone()[0],
            "without_hooks": c.execute(f"SELECT COUNT(*) FROM talks WHERE {NO_HOOKS}").fetchone()[0],
            "saved": c.execute("SELECT COUNT(*) FROM quotes WHERE saved_at IS NOT NULL").fetchone()[0],
            "waiting": {"talks": waiting[0], "seconds": waiting[1]},
            "last_change": c.execute("SELECT MAX(updated_at) FROM talks").fetchone()[0],
        }


# ---------- changing ----------

def update_talk(talk_id: int, **fields) -> bool:
    sets = {k: v for k, v in fields.items() if k in ("title", "topic", "scholar_id") and v is not None}
    if not sets:
        return False
    with connect() as c:
        return c.execute(f"UPDATE talks SET {', '.join(f'{k}=?' for k in sets)}, updated_at=? WHERE id=?",
                         (*sets.values(), time.time(), talk_id)).rowcount > 0


def queue(ids: list[int] | None = None, scholar: int = 0, status: str = "", listen: bool = False) -> int:
    """Put talks in line: these ids, or every talk with this status (of one scholar). listen: transcribe again too."""
    now = time.time()
    sets = "status='queued', stage=NULL, error=NULL, attempts=0, queued_at=?, updated_at=?"
    if listen:
        sets += ", segments_json=NULL"
    with connect() as c:
        if ids:
            return sum(c.execute(f"UPDATE talks SET {sets} WHERE id IN ({','.join('?' * len(p))}) "
                                 "AND status NOT IN ('queued','analyzing')", [now, now, *p]).rowcount for p in _parts(ids))
        sql, args = f"UPDATE talks SET {sets} WHERE status=?", [now, now, status]
        if scholar:
            sql, args = sql + " AND scholar_id=?", [*args, scholar]
        return c.execute(sql, args).rowcount


def cancel() -> int:
    """Take the waiting talks out of the line. A talk read before goes back to done."""
    with connect() as c:
        return c.execute("UPDATE talks SET status=CASE WHEN analyzed_at IS NULL THEN 'pending' ELSE 'done' END, "
                         "queued_at=NULL, updated_at=? WHERE status='queued'", (time.time(),)).rowcount


# ---------- the queue ----------

def claim_next() -> dict | None:
    with connect() as c:
        c.execute("BEGIN IMMEDIATE")
        r = c.execute("SELECT t.*, s.language AS scholar_language, s.name AS scholar FROM talks t "
                      "JOIN scholars s ON s.id=t.scholar_id WHERE t.status='queued' ORDER BY t.queued_at, t.id LIMIT 1").fetchone()
        if not r:
            return None
        c.execute("UPDATE talks SET status='analyzing', stage='listening', updated_at=? WHERE id=?", (time.time(), r["id"]))
        return dict(r)


NO_HOOKS = "status='done' AND title IS NOT NULL AND hooks_at IS NULL"  # read before hooks were looked for


def next_without_hooks() -> dict | None:
    with connect() as c:
        r = c.execute(f"SELECT t.*, s.name AS scholar FROM {FROM} WHERE {NO_HOOKS.replace('status', 't.status')} "
                      "ORDER BY t.id LIMIT 1").fetchone()
        return dict(r) if r else None


def set_fields(talk_id: int, **fields) -> None:
    """For the worker: any columns, by name."""
    with connect() as c:
        c.execute(f"UPDATE talks SET {', '.join(f'{k}=?' for k in fields)}, updated_at=? WHERE id=?",
                  (*fields.values(), time.time(), talk_id))


def original_of(talk_id: int, fingerprint: str) -> int | None:
    """An earlier talk with the same file content."""
    with connect() as c:
        r = c.execute("SELECT id FROM talks WHERE fingerprint=? AND id<>? AND status<>'copy' AND (status='done' OR id<?) "
                      "ORDER BY id LIMIT 1", (fingerprint, talk_id, talk_id)).fetchone()
        return r["id"] if r else None


def save_speech(talk_id: int, speech: dict) -> None:
    set_fields(talk_id, speech=speech["status"], language=speech.get("language"), language_name=speech.get("language_name"),
               transcript=speech.get("text") or None, segments_json=json.dumps(speech.get("segments") or [], ensure_ascii=False))


def _save_passages(c: sqlite3.Connection, talk_id: int, quotes_: list[dict], hooks: list[dict]) -> None:
    """Replace a talk's quotes and hooks. The ones the user saved stay, even when they aren't picked again."""
    kept = {(r["text"], r["hook"] is None): dict(r) for r in
            c.execute("SELECT * FROM quotes WHERE talk_id=? AND saved_at IS NOT NULL", (talk_id,))}
    c.execute("DELETE FROM quotes WHERE talk_id=?", (talk_id,))
    rows = []
    for found, is_quote in ((quotes_, True), (hooks, False)):
        for n, q in enumerate(found):
            saved = (kept.pop((q["text"], is_quote), None) or {}).get("saved_at")
            rows.append((talk_id, n, q["start"], q["end"], q["text"], q.get("point"), None if is_quote else q["kind"],
                         q.get("part_start"), q.get("part_end"), saved))
    rows += [(talk_id, len(rows) + n, *(q[k] for k in ("start_sec", "end_sec", "text", "point", "hook", "part_start", "part_end", "saved_at")))
             for n, q in enumerate(kept.values())]
    c.executemany("INSERT INTO quotes (talk_id, pos, start_sec, end_sec, text, point, hook, part_start, part_end, saved_at) "
                  "VALUES (?,?,?,?,?,?,?,?,?,?)", rows)


def save_insight(talk_id: int, got: dict | None, model: str, ms: int) -> None:
    """What the talk is about (None: nothing was said to summarise), with its quotes and hooks."""
    got = got or {}
    now = time.time()
    with connect() as c:
        _save_passages(c, talk_id, got.get("quotes") or [], got.get("hooks") or [])
        c.execute("""UPDATE talks SET status='done', stage=NULL, error=NULL, attempts=0, title=?, topic=?, summary=?, points_json=?,
                         parts_json=?, model=?, analysis_ms=?, analyzed_at=?, hooks_at=?, updated_at=? WHERE id=?""",
                  (got.get("title"), got.get("topic"), got.get("summary"), json.dumps(got.get("points") or [], ensure_ascii=False),
                   json.dumps(got.get("parts") or [], ensure_ascii=False), model, ms, now, now, now, talk_id))


def save_hooks(talk_id: int, hooks: list[dict]) -> None:
    """Hooks of a talk that was read before; its quotes stay as they are."""
    now = time.time()
    with connect() as c:
        if not c.execute("UPDATE talks SET hooks_at=?, updated_at=? WHERE id=?", (now, now, talk_id)).rowcount:
            return  # removed meanwhile
        c.execute("DELETE FROM quotes WHERE talk_id=? AND hook IS NOT NULL AND saved_at IS NULL", (talk_id,))
        c.executemany("INSERT INTO quotes (talk_id, pos, start_sec, end_sec, text, hook, part_start, part_end) VALUES (?,?,?,?,?,?,?,?)",
                      [(talk_id, n, h["start"], h["end"], h["text"], h["kind"], h.get("part_start"), h.get("part_end"))
                       for n, h in enumerate(hooks)])


def fail(talk_id: int, error: str) -> bool:
    """Count a failed try. True if the talk goes back in line for another."""
    with connect() as c:
        tries = c.execute("SELECT attempts FROM talks WHERE id=?", (talk_id,)).fetchone()["attempts"] + 1
        again = tries < config.MAX_ATTEMPTS
        c.execute("UPDATE talks SET status=?, stage=NULL, attempts=?, error=?, queued_at=?, updated_at=? WHERE id=?",
                  ("queued" if again else "failed", tries, error[:1000], time.time() if again else None, time.time(), talk_id))
        return again
