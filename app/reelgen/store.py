"""Reel Generator's own database (reels.db in the data folder). The library (library.db) is only read.

projects     one reel: its main audio, transcript, chosen footage (timeline), look (settings) and stage
suggestions  ranked library clips for each transcript segment, with the terms that matched
jobs         background work: transcribe, suggest and export, one at a time
settings     key/value: default project settings, the last export folder

Every change to a project's content bumps its `version`. The editor sends the version it loaded; a save made from an
older version is refused (StaleVersion), so a background job and the editor never overwrite each other.
"""

import json
import shutil
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from .. import config

DB_PATH = config.DATA_DIR / "reels.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    name             TEXT NOT NULL,
    source_name      TEXT NOT NULL,
    audio_path       TEXT NOT NULL,
    duration         REAL NOT NULL DEFAULT 0,
    language         TEXT,
    language_name    TEXT,
    stage            TEXT NOT NULL DEFAULT 'waiting',
    note             TEXT,              -- why the project is waiting or failed
    version          INTEGER NOT NULL DEFAULT 1,
    transcript_json  TEXT,              -- {status, language, segments: [{start, end, text, edited, words: [...]}]}
    keywords_json    TEXT,              -- per segment: {keywords: [...], category}
    timeline_json    TEXT,              -- clips: [{video_id, start, end, in_point, segment, manual}]
    settings_json    TEXT,
    last_export_path TEXT,
    created_at       REAL NOT NULL,
    updated_at       REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS suggestions (
    project_id   INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    segment      INTEGER NOT NULL,
    rank         INTEGER NOT NULL,
    video_id     INTEGER NOT NULL,
    score        REAL NOT NULL,
    matched_json TEXT,
    PRIMARY KEY (project_id, segment, rank)
);
CREATE TABLE IF NOT EXISTS jobs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id  INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    kind        TEXT NOT NULL,                   -- transcribe | suggest | export
    status      TEXT NOT NULL DEFAULT 'queued',  -- queued | running | done | failed | canceled
    params_json TEXT,
    progress    REAL NOT NULL DEFAULT 0,
    eta         REAL,
    step        TEXT,
    error       TEXT,
    output_path TEXT,
    retry_at    REAL,
    created_at  REAL NOT NULL,
    started_at  REAL,
    finished_at REAL
);
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status, id);
CREATE INDEX IF NOT EXISTS idx_jobs_project ON jobs(project_id, id);
"""

STAGES = ("waiting", "transcribing", "transcribed", "suggesting", "ready", "exporting", "exported", "failed")
JSON_FIELDS = ("transcript", "keywords", "timeline", "settings")
CONTENT_FIELDS = {"transcript", "keywords", "timeline", "settings", "name"}


class StaleVersion(Exception):
    def __init__(self, current: int) -> None:
        super().__init__(f"The project changed since it was opened (now version {current})")
        self.current = current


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
    config.REELS_DIR.mkdir(parents=True, exist_ok=True)
    with connect() as c:
        c.execute("PRAGMA journal_mode = WAL")
        c.executescript(SCHEMA)
        # work cut off by quitting the app runs again
        c.execute("UPDATE jobs SET status='queued', progress=0, step=NULL WHERE status='running'")


def project_dir(project_id: int) -> Path:
    return config.REELS_DIR / str(project_id)


# ---------- settings ----------

def get_setting(key: str, default=None):
    with connect() as c:
        row = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return json.loads(row["value"]) if row and row["value"] is not None else default


def set_setting(key: str, value) -> None:
    with connect() as c:
        c.execute("INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                  (key, json.dumps(value, ensure_ascii=False)))


# ---------- projects ----------

def _project(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    p = dict(row)
    for field in JSON_FIELDS:
        p[field] = json.loads(p.pop(f"{field}_json") or "null")
    return p


def create_project(name: str, source_name: str, duration: float, settings: dict) -> int:
    now = time.time()
    with connect() as c:
        cur = c.execute(
            "INSERT INTO projects(name, source_name, audio_path, duration, settings_json, created_at, updated_at) "
            "VALUES(?, ?, '', ?, ?, ?, ?)",
            (name, source_name, duration, json.dumps(settings), now, now),
        )
        return cur.lastrowid


def set_audio(project_id: int, path: Path, duration: float) -> None:
    with connect() as c:
        c.execute("UPDATE projects SET audio_path=?, duration=? WHERE id=?", (str(path), duration, project_id))


def get_project(project_id: int) -> dict | None:
    with connect() as c:
        return _project(c.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone())


LIST_COLUMNS = ("id, name, source_name, duration, language, language_name, stage, note, version, last_export_path, "
                "created_at, updated_at, json_extract(transcript_json, '$.status') AS speech, "
                "json_array_length(json_extract(transcript_json, '$.segments')) AS segments, "
                "json_array_length(timeline_json) AS clips, json_extract(timeline_json, '$[0].video_id') AS cover")


def list_projects() -> list[dict]:
    with connect() as c:
        rows = [dict(r) for r in c.execute(f"SELECT {LIST_COLUMNS} FROM projects ORDER BY id DESC")]
        jobs = {}
        for j in c.execute("SELECT * FROM jobs WHERE id IN (SELECT MAX(id) FROM jobs GROUP BY project_id, kind)"):
            jobs.setdefault(j["project_id"], {})[j["kind"]] = _job(j)
    for r in rows:
        r["jobs"] = jobs.get(r["id"], {})
    return rows


def update_project(project_id: int, fields: dict, version: int | None = None) -> int:
    """Write fields (JSON fields as Python values). With `version`, refuse if the project has moved on.
    Returns the new version."""
    sets, args = [], []
    for key, value in fields.items():
        if key in JSON_FIELDS:
            sets.append(f"{key}_json=?")
            args.append(None if value is None else json.dumps(value, ensure_ascii=False))
        else:
            sets.append(f"{key}=?")
            args.append(value)
    with connect() as c:
        row = c.execute("SELECT version FROM projects WHERE id=?", (project_id,)).fetchone()
        if row is None:
            raise KeyError(project_id)
        if version is not None and version != row["version"]:
            raise StaleVersion(row["version"])
        # Only content bumps the version; stage and notes change under an open editor all the time.
        new = row["version"] + (1 if CONTENT_FIELDS & fields.keys() else 0)
        c.execute(f"UPDATE projects SET {', '.join([*sets, 'version=?', 'updated_at=?'])} WHERE id=?",
                  [*args, new, time.time(), project_id])
        return new


def set_stage(project_id: int, stage: str, note: str | None = None) -> None:
    update_project(project_id, {"stage": stage, "note": note})


def delete_project(project_id: int) -> bool:
    """Remove the project, its jobs and its own folder (uploaded audio, waveform, render work).
    Library footage and exported reels are elsewhere and are not touched."""
    with connect() as c:
        gone = c.execute("DELETE FROM projects WHERE id=?", (project_id,)).rowcount
    folder = project_dir(project_id)
    if folder.is_dir() and folder.resolve().parent == config.REELS_DIR.resolve():
        shutil.rmtree(folder, ignore_errors=True)
    return bool(gone)


# ---------- suggestions ----------

def save_suggestions(project_id: int, by_segment: dict[int, list[dict]], replace_all: bool) -> None:
    with connect() as c:
        if replace_all:
            c.execute("DELETE FROM suggestions WHERE project_id=?", (project_id,))
        for seg, items in by_segment.items():
            c.execute("DELETE FROM suggestions WHERE project_id=? AND segment=?", (project_id, seg))
            c.executemany(
                "INSERT INTO suggestions(project_id, segment, rank, video_id, score, matched_json) VALUES(?,?,?,?,?,?)",
                [(project_id, seg, i, s["video_id"], s["score"], json.dumps(s["matched"], ensure_ascii=False))
                 for i, s in enumerate(items)],
            )


def suggestions(project_id: int, segment: int | None = None) -> dict[int, list[dict]]:
    sql = "SELECT segment, video_id, score, matched_json FROM suggestions WHERE project_id=?"
    args: list = [project_id]
    if segment is not None:
        sql += " AND segment=?"
        args.append(segment)
    out: dict[int, list[dict]] = {}
    with connect() as c:
        for r in c.execute(sql + " ORDER BY segment, rank", args):
            out.setdefault(r["segment"], []).append(
                {"video_id": r["video_id"], "score": r["score"], "matched": json.loads(r["matched_json"] or "[]")})
    return out


# ---------- jobs ----------

def _job(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    j = dict(row)
    j["params"] = json.loads(j.pop("params_json") or "null")
    return j


def add_job(project_id: int, kind: str, params: dict | None = None) -> int:
    with connect() as c:
        # one waiting job of a kind per project is enough
        if kind != "export":
            c.execute("DELETE FROM jobs WHERE project_id=? AND kind=? AND status='queued'", (project_id, kind))
        cur = c.execute("INSERT INTO jobs(project_id, kind, params_json, created_at) VALUES(?, ?, ?, ?)",
                        (project_id, kind, json.dumps(params) if params else None, time.time()))
        return cur.lastrowid


def claim_next_job() -> dict | None:
    """The oldest waiting job that may run now: footage suggestions (quick) first, then transcriptions,
    then exports."""
    now = time.time()
    with connect() as c:
        row = c.execute(
            "SELECT * FROM jobs WHERE status='queued' AND (retry_at IS NULL OR retry_at <= ?) "
            "ORDER BY kind='export', kind='transcribe', id LIMIT 1", (now,)).fetchone()
        if row is None:
            return None
        c.execute("UPDATE jobs SET status='running', started_at=?, error=NULL WHERE id=?", (now, row["id"]))
        return _job(row)


def update_job(job_id: int, **fields) -> None:
    if not fields:
        return
    with connect() as c:
        c.execute(f"UPDATE jobs SET {', '.join(f'{k}=?' for k in fields)} WHERE id=?", [*fields.values(), job_id])


def finish_job(job_id: int, status: str, error: str | None = None, output_path: str | None = None) -> None:
    fields = {"status": status, "error": error, "output_path": output_path, "finished_at": time.time(), "eta": None}
    if status == "done":
        fields["progress"] = 1.0
    update_job(job_id, **fields)


def retry_job_later(job_id: int, seconds: float, reason: str) -> None:
    update_job(job_id, status="queued", retry_at=time.time() + seconds, error=reason, step=None)


def get_job(job_id: int) -> dict | None:
    with connect() as c:
        return _job(c.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone())


def active_jobs(kind: str | None = None) -> list[dict]:
    sql = ("SELECT j.*, p.name AS project_name FROM jobs j JOIN projects p ON p.id = j.project_id "
           "WHERE j.status IN ('queued', 'running')")
    args = []
    if kind:
        sql += " AND j.kind=?"
        args.append(kind)
    with connect() as c:
        return [_job(r) for r in c.execute(sql + " ORDER BY j.status='queued', j.id", args)]


def latest_job(project_id: int, kind: str) -> dict | None:
    with connect() as c:
        return _job(c.execute("SELECT * FROM jobs WHERE project_id=? AND kind=? ORDER BY id DESC LIMIT 1",
                              (project_id, kind)).fetchone())


def has_job(project_id: int, kind: str) -> bool:
    with connect() as c:
        return c.execute("SELECT 1 FROM jobs WHERE project_id=? AND kind=? AND status IN ('queued','running')",
                         (project_id, kind)).fetchone() is not None


def cancel_queued(job_id: int) -> bool:
    with connect() as c:
        return bool(c.execute("UPDATE jobs SET status='canceled', finished_at=? WHERE id=? AND status='queued'",
                              (time.time(), job_id)).rowcount)


def queue_counts() -> dict:
    with connect() as c:
        rows = c.execute("SELECT kind, status, COUNT(*) n FROM jobs WHERE status IN ('queued','running') "
                         "GROUP BY kind, status").fetchall()
    return {f"{r['kind']}_{r['status']}": r["n"] for r in rows}
