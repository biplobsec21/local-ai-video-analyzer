"""Reel Generator's own database (reels.db in the data folder). The library (library.db) is only read.

projects     one reel: its main audio (and the file it came from), look (settings), stage and version
batches      a bulk "Generate": many narrations made into draft reels at once (v_batches counts their stages)
segments     its sentences; clips: its timeline (see rows.py); exports: every exported file, frozen
suggestions  ranked library clips for each transcript segment, with the terms that matched
jobs         background work: transcribe, suggest and export, one at a time
settings     key/value: default project settings, the last export folder

The schema is upgraded by schema.py. The rest of the app sees a project as a dict with transcript, keywords,
timeline and settings values, assembled from the rows.

Every change to a project's content bumps its `version`. The editor sends the version it loaded; a save made from an
older version is refused (StaleVersion), so a background job and the editor never overwrite each other.
"""

import json
import logging
import re
import shutil
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from .. import config, db
from . import rows, schema

log = logging.getLogger("reelgen.store")

DB_PATH = config.DATA_DIR / "reels.db"

# Set when reels.db could not be upgraded: the Reel Generator then stays off and its page says why.
MIGRATION_ERROR: str | None = None

STAGES = ("waiting", "transcribing", "transcribed", "suggesting", "ready", "exporting", "exported", "failed")
ROW_FIELDS = ("transcript", "keywords", "timeline")  # stored as rows (rows.py)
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


def init() -> bool:
    """Create or upgrade reels.db. False (with MIGRATION_ERROR set) if the upgrade failed."""
    global MIGRATION_ERROR
    config.REELS_DIR.mkdir(parents=True, exist_ok=True)
    try:
        schema.migrate(DB_PATH)
    except (schema.MigrationError, sqlite3.Error) as e:
        log.exception("reels.db could not be upgraded")
        MIGRATION_ERROR = (f"The Reel Generator's database could not be upgraded ({e}). It was left as it was; "
                           "the app's log has the details.")
        return False
    MIGRATION_ERROR = None
    with connect() as c:
        # work cut off by quitting the app runs again
        c.execute("UPDATE jobs SET status='queued', progress=0, step=NULL WHERE status='running'")
    return True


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

def create_project(name: str, source_name: str, duration: float, settings: dict, *, batch_id: int | None = None,
                   source_path: str | None = None, source_fingerprint: str | None = None,
                   source_download_id: int | None = None) -> int:
    now = time.time()
    with connect() as c:
        cur = c.execute(
            "INSERT INTO projects(name, source_name, audio_path, duration, settings_json, created_at, updated_at, "
            "batch_id, source_path, source_fingerprint, source_download_id) VALUES(?, ?, '', ?, ?, ?, ?, ?, ?, ?, ?)",
            (name, source_name, duration, json.dumps(settings), now, now, batch_id, source_path, source_fingerprint,
             source_download_id),
        )
        return cur.lastrowid


# ---------- batches (bulk drafts) ----------

def create_batch(name: str, source_kind: str, source_ref: str | None) -> int:
    with connect() as c:
        return c.execute("INSERT INTO batches(name, source_kind, source_ref, created_at) VALUES(?, ?, ?, ?)",
                         (name, source_kind, source_ref, time.time())).lastrowid


def delete_batch_if_empty(batch_id: int) -> None:
    with connect() as c:
        c.execute("DELETE FROM batches WHERE id=? AND NOT EXISTS (SELECT 1 FROM projects WHERE batch_id=?)",
                  (batch_id, batch_id))


def list_batches(limit: int = 20) -> list[dict]:
    """Recent batches that still have reels, newest first, with how many are drafted, working or failed."""
    with connect() as c:
        return [dict(r) for r in c.execute("SELECT * FROM v_batches WHERE total > 0 ORDER BY id DESC LIMIT ?",
                                           (limit,))]


def made_from(paths: list[str], fingerprints: list[str] = ()) -> dict[str, int]:
    """Which of these files already became a reel: {path or fingerprint: project id}."""
    out: dict[str, int] = {}
    with connect() as c:
        for column, values in (("source_path", list(paths)), ("source_fingerprint", [f for f in fingerprints if f])):
            for i in range(0, len(values), 900):
                part = values[i:i + 900]
                marks = ",".join("?" * len(part))
                for r in c.execute(f"SELECT id, {column} AS k FROM projects WHERE {column} IN ({marks})", part):
                    out.setdefault(r["k"], r["id"])
    return out


# ---------- YouTube SEO ----------

SEO_JSON = ("tags", "hashtags", "titles", "descriptions", "strategy", "research")
# The version of the SEO rules (reelgen/seo.py), saved with each result as strategy.rules. Raise it when a fix makes
# results written before it worth writing again: the panel, the reel list and the bulk dialog then say so.
#   1  before the audit of December 2026 (docs/seo-audit.md)
#   2  footage words kept out, main phrase checked against real searches, non-Latin narrations quoted
#   3  the creator's note and the text in the reel's own video used; chapters named after their own part
#   4  checkpoints: the plan checked and planned again, searches checked by meaning, the result reviewed against
#      the narration (what the speaker doesn't say written again, misspellings put right, tags about something else dropped)
SEO_RULES = 4


def seo_get(project_id: int) -> dict | None:
    with connect() as c:
        r = c.execute("SELECT * FROM reel_seo WHERE project_id=?", (project_id,)).fetchone()
    if not r:
        return None
    out = dict(r)
    for k in SEO_JSON:
        out[k] = json.loads(out.pop(f"{k}_json") or "null")
    out["edited"] = bool(out["edited"])
    return out


def seo_titles(except_id: int | None = None) -> list[str]:
    """The titles of the other reels' SEO, newest first (a new title should not repeat one)."""
    with connect() as c:
        rows = c.execute("SELECT title FROM reel_seo WHERE project_id IS NOT ? AND title IS NOT NULL AND title != '' "
                         "ORDER BY updated_at DESC LIMIT 500", (except_id,)).fetchall()
    return [r["title"] for r in rows]


def about_notes(except_id: int | None = None) -> list[str]:
    """The creator's notes on what the other reels are about ("What is this video about?"), newest first."""
    with connect() as c:
        rows = c.execute("SELECT about FROM projects WHERE id IS NOT ? AND about IS NOT NULL AND about != '' "
                         "ORDER BY updated_at DESC LIMIT 200", (except_id,)).fetchall()
    return [r["about"] for r in rows]


# The number Download Any Content puts in every file name: "[1066227280538925593].mp4".
FILE_ID = re.compile(r"\[([A-Za-z0-9_-]{5,64})\]")


def file_ids(name: str) -> list[str]:
    return FILE_ID.findall(name or "")


def reel_for_file(path: str, fingerprint: str | None = None) -> dict | None:
    """The reel a video file belongs to, wherever it was saved or copied: its exact export path, else the same bytes
    (an export or the narration it was made from), else the [number] in its name (in the narration's or an export's
    name). Reels with SEO come first, then the newest. -> {project_id, name, how, file_id} or None."""
    order = ("ORDER BY (SELECT 1 FROM reel_seo s WHERE s.project_id=p.id) IS NULL, p.updated_at DESC LIMIT 1")
    with connect() as c:
        def one(how: str, where: str, args: tuple, file_id: str | None = None) -> dict | None:
            r = c.execute(f"SELECT p.id, p.name FROM projects p WHERE {where} {order}", args).fetchone()
            return {"project_id": r["id"], "name": r["name"], "how": how, "file_id": file_id} if r else None

        found = one("path", "p.id IN (SELECT project_id FROM exports WHERE file_path=?) OR p.last_export_path=?",
                    (path, path))
        if not found and fingerprint:
            found = (one("fingerprint", "p.id IN (SELECT project_id FROM exports WHERE fingerprint=?)", (fingerprint,))
                     or one("fingerprint", "p.source_fingerprint=?", (fingerprint,)))
        for fid in [] if found else file_ids(Path(path).name):
            like = "%[" + fid.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "]%"
            found = one("id", "p.source_name LIKE ? ESCAPE '\\' OR p.source_path LIKE ? ESCAPE '\\' OR p.id IN "
                              "(SELECT project_id FROM exports WHERE file_name LIKE ? ESCAPE '\\')", (like, like, like), fid)
            if found:
                break
    return found


def seo_save(project_id: int, seo: dict) -> dict:
    """Write the reel's SEO (every field of it), keeping when it was first made."""
    now = time.time()
    cols = ("title", "description", "language", "model", "edited")
    values = [seo.get(k) for k in cols] + [json.dumps(seo.get(k), ensure_ascii=False) for k in SEO_JSON]
    names = list(cols) + [f"{k}_json" for k in SEO_JSON]
    with connect() as c:
        c.execute(
            f"""INSERT INTO reel_seo(project_id, {", ".join(names)}, created_at, updated_at)
                VALUES(?, {", ".join("?" * len(names))}, ?, ?)
                ON CONFLICT(project_id) DO UPDATE SET {", ".join(f"{n}=excluded.{n}" for n in names)},
                    updated_at=excluded.updated_at""",
            [project_id, *[int(v) if isinstance(v, bool) else v for v in values], now, now],
        )
    return seo_get(project_id)


# ---------- thumbnail ----------

def thumbnail_get(project_id: int) -> dict | None:
    with connect() as c:
        r = c.execute("SELECT * FROM reel_thumbnail WHERE project_id=?", (project_id,)).fetchone()
    if not r:
        return None
    out = dict(r)
    out["spec"] = json.loads(out.pop("spec_json") or "null")
    return out


def thumbnail_save(project_id: int, file_path: str, width: int, height: int, size: int, spec: dict | None,
                   source_path: str | None) -> dict:
    now = time.time()
    with connect() as c:
        c.execute(
            """INSERT INTO reel_thumbnail(project_id, file_path, width, height, size_bytes, spec_json, source_path,
                                          created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?)
               ON CONFLICT(project_id) DO UPDATE SET file_path=excluded.file_path, width=excluded.width,
                 height=excluded.height, size_bytes=excluded.size_bytes, spec_json=excluded.spec_json,
                 source_path=excluded.source_path, updated_at=excluded.updated_at""",
            (project_id, file_path, width, height, size, json.dumps(spec, ensure_ascii=False) if spec else None,
             source_path, now, now))
    return thumbnail_get(project_id)


def thumbnail_delete(project_id: int) -> None:
    with connect() as c:
        c.execute("DELETE FROM reel_thumbnail WHERE project_id=?", (project_id,))


# ---------- the bucket ----------

BUCKET_FIELDS = ("path", "title", "download_file_id", "cover_file_id", "platform", "username", "duration", "size_bytes")


def bucket_list() -> list[dict]:
    """The bucket, oldest first (the order things were set aside)."""
    with connect() as c:
        return [dict(r) for r in c.execute("SELECT * FROM bucket ORDER BY added_at, id")]


def bucket_paths() -> list[str]:
    with connect() as c:
        return [r[0] for r in c.execute("SELECT path FROM bucket")]


def bucket_add(items: list[dict]) -> int:
    """Add videos (or refresh their details if already in). Returns how many are in the bucket now."""
    now = time.time()
    with connect() as c:
        for it in items:
            c.execute(
                f"""INSERT INTO bucket({", ".join(BUCKET_FIELDS)}, added_at) VALUES({", ".join("?" * len(BUCKET_FIELDS))}, ?)
                    ON CONFLICT(path) DO UPDATE SET title=COALESCE(excluded.title, title),
                        download_file_id=COALESCE(excluded.download_file_id, download_file_id),
                        cover_file_id=COALESCE(excluded.cover_file_id, cover_file_id),
                        platform=COALESCE(excluded.platform, platform), username=COALESCE(excluded.username, username),
                        duration=COALESCE(excluded.duration, duration), size_bytes=COALESCE(excluded.size_bytes, size_bytes)""",
                [it.get(k) for k in BUCKET_FIELDS] + [now],
            )
        return c.execute("SELECT COUNT(*) FROM bucket").fetchone()[0]


def bucket_remove(paths: list[str]) -> int:
    """Take videos out of the bucket. Returns how many are left."""
    with connect() as c:
        for i in range(0, len(paths), 900):
            part = paths[i:i + 900]
            c.execute(f"DELETE FROM bucket WHERE path IN ({','.join('?' * len(part))})", part)
        return c.execute("SELECT COUNT(*) FROM bucket").fetchone()[0]


def set_audio(project_id: int, path: Path, duration: float) -> None:
    with connect() as c:
        c.execute("UPDATE projects SET audio_path=?, duration=? WHERE id=?", (str(path), duration, project_id))


def get_project(project_id: int) -> dict | None:
    with connect() as c:
        return rows.read_project(c, project_id)


LIST_COLUMNS = ("id, name, source_name, duration, language, language_name, stage, note, version, last_export_path, "
                "created_at, updated_at, speech_status AS speech, batch_id, source_path, "
                "(SELECT COUNT(*) FROM segments s WHERE s.project_id = projects.id) AS segments, "
                "(SELECT COUNT(*) FROM clips c WHERE c.project_id = projects.id) AS clips, "
                "(SELECT video_id FROM clips c WHERE c.project_id = projects.id ORDER BY position LIMIT 1) AS cover, "
                "EXISTS(SELECT 1 FROM reel_seo s WHERE s.project_id = projects.id AND s.title <> '') AS has_seo, "
                "EXISTS(SELECT 1 FROM reel_seo s WHERE s.project_id = projects.id AND s.title <> '' AND "
                f"COALESCE(json_extract(s.strategy_json, '$.rules'), 1) < {SEO_RULES}) AS seo_old, "
                "EXISTS(SELECT 1 FROM reel_seo s WHERE s.project_id = projects.id AND s.edited = 1) AS seo_edited, "
                "COALESCE(json_extract(settings_json, '$.footage.original'), 0) AS original, "
                "(SELECT json_group_array(t.name) FROM project_tags pt JOIN tags t ON t.id = pt.tag_id "
                "WHERE pt.project_id = projects.id) AS tags_json")


def list_projects() -> list[dict]:
    with connect() as c:
        rows_ = [dict(r) for r in c.execute(f"SELECT {LIST_COLUMNS} FROM projects ORDER BY id DESC")]
        jobs = {}
        for j in c.execute("SELECT * FROM jobs WHERE id IN (SELECT MAX(id) FROM jobs GROUP BY project_id, kind)"):
            jobs.setdefault(j["project_id"], {})[j["kind"]] = _job(j)
    for r in rows_:
        r["jobs"] = jobs.get(r["id"], {})
        r["tags"] = sorted(json.loads(r.pop("tags_json") or "[]"), key=str.casefold)
        r["original"] = bool(r["original"])
    return rows_


# ---------- groups (tags you put reels in) ----------

TAG_MAX = 40   # characters
TAGS_MAX = 12  # per reel


def clean_tags(names) -> list[str]:
    """Group names as stored: single spaces, no commas or #, at most TAG_MAX characters, each once (case ignored)."""
    out: list[str] = []
    for n in names or []:
        n = " ".join(str(n).replace(",", " ").replace("#", " ").split())[:TAG_MAX].strip()
        if n and n.casefold() not in {o.casefold() for o in out}:
            out.append(n)
    return out[:TAGS_MAX]


def set_tags(project_id: int, names, *, add: bool = False) -> list[str]:
    """Put the reel in these groups (with `add`, besides the ones it is in). Groups no reel is in any more go.
    Returns the reel's groups."""
    names = clean_tags(names)
    now = time.time()
    with connect() as c:
        if not add:
            c.execute("DELETE FROM project_tags WHERE project_id=?", (project_id,))
        for n in names:
            c.execute("INSERT OR IGNORE INTO tags(name, created_at) VALUES(?, ?)", (n, now))
            tag = c.execute("SELECT id FROM tags WHERE name=?", (n,)).fetchone()["id"]
            c.execute("INSERT OR IGNORE INTO project_tags(project_id, tag_id) VALUES(?, ?)", (project_id, tag))
        c.execute("DELETE FROM tags WHERE id NOT IN (SELECT tag_id FROM project_tags)")
        return sorted((r["name"] for r in c.execute(
            "SELECT t.name FROM project_tags pt JOIN tags t ON t.id = pt.tag_id WHERE pt.project_id=?", (project_id,))),
            key=str.casefold)


def list_tags() -> list[dict]:
    """Every group with how many reels are in it, the biggest first."""
    with connect() as c:
        c.execute("DELETE FROM tags WHERE id NOT IN (SELECT tag_id FROM project_tags)")  # a deleted reel's last group
        return [dict(r) for r in c.execute(
            "SELECT t.name, COUNT(*) AS count FROM tags t JOIN project_tags pt ON pt.tag_id = t.id "
            "GROUP BY t.id ORDER BY count DESC, t.name COLLATE NOCASE")]


def set_source_size(project_id: int, width: int, height: int) -> None:
    """The narration file's own picture (0 x 0: it has none, it is only sound)."""
    with connect() as c:
        c.execute("UPDATE projects SET source_width=?, source_height=? WHERE id=?", (width, height, project_id))


def update_project(project_id: int, fields: dict, version: int | None = None) -> int:
    """Write fields (transcript, keywords, timeline and settings as Python values). With `version`, refuse if
    the project has moved on. Returns the new version."""
    library = rows.library_rows(c["video_id"] for c in fields.get("timeline") or [])
    with connect() as c:
        row = c.execute("SELECT version FROM projects WHERE id=?", (project_id,)).fetchone()
        if row is None:
            raise KeyError(project_id)
        if version is not None and version != row["version"]:
            raise StaleVersion(row["version"])
        cols: dict = {}
        if "transcript" in fields:
            cols.update(rows.write_transcript(c, project_id, fields["transcript"]))
        if "keywords" in fields:
            rows.write_keywords(c, project_id, fields["keywords"])
        if "timeline" in fields:
            rows.write_clips(c, project_id, fields["timeline"], library)
        for key, value in fields.items():
            if key == "settings":
                cols["settings_json"] = None if value is None else json.dumps(value, ensure_ascii=False)
            elif key not in ROW_FIELDS:
                cols[key] = value
        # Only content bumps the version; stage and notes change under an open editor all the time.
        new = row["version"] + (1 if CONTENT_FIELDS & fields.keys() else 0)
        cols.update(version=new, updated_at=time.time())
        c.execute(f"UPDATE projects SET {', '.join(f'{k}=?' for k in cols)} WHERE id=?", [*cols.values(), project_id])
        return new


def relink_clips(project_id: int) -> dict[int, int]:
    """Point clips whose library video is gone (or is now another file) at the analyzed library video with the
    same fingerprint, e.g. after the video was removed and imported again. Returns {old id: new id}. The version
    is not bumped: for the user nothing changed."""
    with connect() as c:
        kept = {r["video_id"]: r["video_fingerprint"] for r in c.execute(
            "SELECT DISTINCT video_id, video_fingerprint FROM clips WHERE project_id=? AND video_fingerprint IS NOT NULL",
            (project_id,))}
    if not kept:
        return {}
    library = rows.library_rows(kept)
    lost = {vid: fp for vid, fp in kept.items()
            if vid not in library or (library[vid]["fingerprint"] and library[vid]["fingerprint"] != fp)}
    if not lost:
        return {}
    moved: dict[int, int] = {}
    with db.connect() as lc:
        for vid, fp in lost.items():
            r = lc.execute("SELECT id FROM videos WHERE fingerprint=? AND status='done' ORDER BY duplicate_of IS NOT "
                           "NULL, id LIMIT 1", (fp,)).fetchone()
            if r and r["id"] != vid:
                moved[vid] = r["id"]
    if not moved:
        return {}
    found = rows.library_rows(moved.values())
    with connect() as c:
        for old, new in moved.items():
            lib = found.get(new) or {}
            c.execute("UPDATE clips SET video_id=?, category=?, tags_json=? WHERE project_id=? AND video_id=?",
                      (new, lib.get("category"), json.dumps(lib.get("tags") or [], ensure_ascii=False),
                       project_id, old))
    log.info("reel %s: footage found again under new library ids %s", project_id, moved)
    return moved


def set_stage(project_id: int, stage: str, note: str | None = None) -> None:
    update_project(project_id, {"stage": stage, "note": note})


def delete_project(project_id: int) -> bool:
    """Remove the project, its sentences, clips, suggestions, jobs and its own folder (uploaded audio, waveform,
    render work). Its export records stay (with no project). Library footage and exported files are elsewhere
    and are not touched."""
    with connect() as c:
        gone = c.execute("DELETE FROM projects WHERE id=?", (project_id,)).rowcount
    folder = project_dir(project_id)
    if folder.is_dir() and folder.resolve().parent == config.REELS_DIR.resolve():
        shutil.rmtree(folder, ignore_errors=True)
    return bool(gone)


# ---------- export records ----------

def record_export(project: dict, clips: list[dict], path: Path, job_id: int | None = None) -> int:
    """Record a finished export from the project dict that was rendered (not a reload, so edits made while
    rendering don't leak in), with the library details its clips have now."""
    probe = rows.probe_output(path)
    library = rows.library_rows(cl["video_id"] for cl in clips)
    with connect() as c:
        return rows.insert_export(c, project, clips, path, probe, library, job_id=job_id)


def list_exports(project_id: int | None = None, limit: int = 50, offset: int = 0) -> tuple[list[dict], int]:
    with connect() as c:
        return rows.list_exports(c, project_id, limit, offset)


def get_export(export_id: int) -> dict | None:
    with connect() as c:
        return rows.get_export(c, export_id)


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
    then exports, then YouTube SEO."""
    now = time.time()
    with connect() as c:
        row = c.execute(
            "SELECT * FROM jobs WHERE status='queued' AND (retry_at IS NULL OR retry_at <= ?) "
            "ORDER BY kind='seo', kind='export', kind='transcribe', id LIMIT 1", (now,)).fetchone()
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


def cancel_queued_kind(kind: str) -> int:
    """Cancel every waiting job of a kind (the one running finishes). -> how many."""
    with connect() as c:
        return c.execute("UPDATE jobs SET status='canceled', finished_at=? WHERE kind=? AND status='queued'",
                         (time.time(), kind)).rowcount


def cancel_queued(job_id: int) -> bool:
    with connect() as c:
        return bool(c.execute("UPDATE jobs SET status='canceled', finished_at=? WHERE id=? AND status='queued'",
                              (time.time(), job_id)).rowcount)


def queue_counts() -> dict:
    with connect() as c:
        rows = c.execute("SELECT kind, status, COUNT(*) n FROM jobs WHERE status IN ('queued','running') "
                         "GROUP BY kind, status").fetchall()
    return {f"{r['kind']}_{r['status']}": r["n"] for r in rows}
