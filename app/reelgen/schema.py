"""reels.db schema versions. `PRAGMA user_version` says which ones have run; each runs once, in order, in one
transaction, so a failed upgrade leaves the database exactly as it was.

1  the first Reel Generator schema: reel content as JSON on the projects row
2  reel content as rows (segments, clips), export records with frozen copies (exports, export_segments,
   export_clips) and two read-only views (v_reels, v_exports). reels.db is copied to reels.db.bak-v1 first.
3  bulk drafts: batches (one "Generate" of many narrations at once), and on each project where its narration came
   from (source_path, source_fingerprint, source_download_id = downloads.db files.id) and its batch; the view
   v_batches counts each batch's reels by stage. reels.db is copied to reels.db.bak-v2 first.
4  the bucket: videos set aside to make reels of later (from Footage Analyzer's Downloads or the bulk panel).
   reels.db is copied to reels.db.bak-v3 first.
5  YouTube SEO per reel (reel_seo): title, title options, description, tags, hashtags, the plan made from the
   transcript and the searches looked up. reels.db is copied to reels.db.bak-v4 first.
6  earlier descriptions of a reel's SEO (reel_seo.descriptions_json), and its thumbnail (reel_thumbnail): the
   picture file and how it was built (frame or own image, text, look), so it can be edited again.
   reels.db is copied to reels.db.bak-v5 first.
10 "What is this video about?", a note for the SEO (projects.about). reels.db is copied to reels.db.bak-v9 first.
"""

import json
import logging
import sqlite3
from pathlib import Path

from . import rows

log = logging.getLogger("reelgen.schema")

V1 = """
CREATE TABLE IF NOT EXISTS projects (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    name             TEXT NOT NULL,
    source_name      TEXT NOT NULL,
    audio_path       TEXT NOT NULL,
    duration         REAL NOT NULL DEFAULT 0,
    language         TEXT,
    language_name    TEXT,
    stage            TEXT NOT NULL DEFAULT 'waiting',
    note             TEXT,
    version          INTEGER NOT NULL DEFAULT 1,
    transcript_json  TEXT,
    keywords_json    TEXT,
    timeline_json    TEXT,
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
    kind        TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'queued',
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

V2_TABLES = """
ALTER TABLE projects ADD COLUMN speech_status TEXT;     -- speech | no_speech | no_audio; NULL: not transcribed
ALTER TABLE projects ADD COLUMN transcript_model TEXT;
CREATE TABLE segments (
    project_id    INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    idx           INTEGER NOT NULL,           -- sentence number, from 0
    start_sec     REAL NOT NULL,
    end_sec       REAL NOT NULL,
    text          TEXT NOT NULL,
    edited        INTEGER NOT NULL DEFAULT 0, -- corrected by hand
    words_json    TEXT,                       -- [{start, end, text}]
    keywords_json TEXT,                       -- AI keywords for footage: ["...", ...]
    category      TEXT,                       -- AI category for footage
    PRIMARY KEY (project_id, idx)
);
CREATE TABLE clips (
    project_id        INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    position          INTEGER NOT NULL,       -- order on the timeline, from 0
    start_sec         REAL NOT NULL,
    end_sec           REAL NOT NULL,
    in_point          REAL NOT NULL DEFAULT 0,
    segment_idx       INTEGER,                -- the sentence it was chosen for
    manual            INTEGER NOT NULL DEFAULT 0,
    video_id          INTEGER NOT NULL,       -- library.db videos.id
    video_fingerprint TEXT,                   -- library.db videos.fingerprint / downloads.db files.fingerprint
    category          TEXT,                   -- copied from the library when the clip is saved
    tags_json         TEXT,
    PRIMARY KEY (project_id, position)
);
CREATE INDEX idx_clips_fp ON clips(video_fingerprint);
CREATE TABLE exports (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id      INTEGER REFERENCES projects(id) ON DELETE SET NULL,  -- empty once the reel is deleted
    job_id          INTEGER,
    project_name    TEXT,
    project_version INTEGER,
    source_name     TEXT,
    file_path       TEXT NOT NULL,
    file_name       TEXT NOT NULL,
    fingerprint     TEXT,                     -- of the exported file
    size_bytes      INTEGER,
    duration        REAL,
    width           INTEGER,
    height          INTEGER,
    fps             REAL,
    language        TEXT,
    language_name   TEXT,
    text            TEXT,                     -- all sentences as exported
    settings_json   TEXT,                     -- the look
    segment_count   INTEGER NOT NULL DEFAULT 0,
    clip_count      INTEGER NOT NULL DEFAULT 0,
    backfilled      INTEGER NOT NULL DEFAULT 0, -- recorded by the upgrade from an earlier export
    created_at      REAL NOT NULL
);
CREATE INDEX idx_exports_project ON exports(project_id, created_at);
CREATE INDEX idx_exports_fp ON exports(fingerprint);
CREATE TABLE export_segments (
    export_id     INTEGER NOT NULL REFERENCES exports(id) ON DELETE CASCADE,
    idx           INTEGER NOT NULL,
    start_sec     REAL NOT NULL,
    end_sec       REAL NOT NULL,
    text          TEXT NOT NULL,
    edited        INTEGER NOT NULL DEFAULT 0,
    words_json    TEXT,
    keywords_json TEXT,
    category      TEXT,
    PRIMARY KEY (export_id, idx)
);
CREATE TABLE export_clips (
    export_id         INTEGER NOT NULL REFERENCES exports(id) ON DELETE CASCADE,
    position          INTEGER NOT NULL,
    start_sec         REAL NOT NULL,
    end_sec           REAL NOT NULL,
    in_point          REAL NOT NULL DEFAULT 0,
    segment_idx       INTEGER,
    manual            INTEGER NOT NULL DEFAULT 0,
    video_id          INTEGER NOT NULL,
    video_fingerprint TEXT,
    file_name         TEXT,                   -- the library video as it was at export time
    file_path         TEXT,
    video_duration    REAL,
    category          TEXT,
    subcategory       TEXT,
    tags_json         TEXT,
    description       TEXT,
    PRIMARY KEY (export_id, position)
);
CREATE INDEX idx_export_clips_fp ON export_clips(video_fingerprint);
"""

V2_VIEWS = """
CREATE VIEW v_reels AS
SELECT p.id, p.name, p.source_name, p.language, p.language_name, p.duration, p.stage, p.speech_status,
       (SELECT group_concat(s.text, ' ' ORDER BY s.idx) FROM segments s WHERE s.project_id = p.id) AS text,
       (SELECT COUNT(*) FROM segments s WHERE s.project_id = p.id) AS segment_count,
       (SELECT COUNT(*) FROM clips c WHERE c.project_id = p.id) AS clip_count,
       (SELECT json_group_array(DISTINCT c.category) FROM clips c
         WHERE c.project_id = p.id AND c.category IS NOT NULL) AS categories,
       (SELECT json_group_array(DISTINCT t.value) FROM clips c, json_each(c.tags_json) t
         WHERE c.project_id = p.id) AS tags,
       (SELECT COUNT(*) FROM exports e WHERE e.project_id = p.id) AS export_count,
       p.last_export_path, p.created_at, p.updated_at
FROM projects p;
CREATE VIEW v_exports AS
SELECT e.id, e.project_id, e.project_name, e.source_name, e.file_path, e.file_name, e.fingerprint, e.size_bytes,
       e.duration, e.width, e.height, e.fps, e.language, e.language_name, e.text, e.segment_count, e.clip_count,
       (SELECT json_group_array(DISTINCT x.category) FROM export_clips x
         WHERE x.export_id = e.id AND x.category IS NOT NULL) AS categories,
       (SELECT json_group_array(DISTINCT x.subcategory) FROM export_clips x
         WHERE x.export_id = e.id AND x.subcategory IS NOT NULL) AS subcategories,
       (SELECT json_group_array(DISTINCT t.value) FROM export_clips x, json_each(x.tags_json) t
         WHERE x.export_id = e.id) AS tags,
       e.backfilled, e.created_at
FROM exports e;
"""


V3 = """
CREATE TABLE batches (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    name         TEXT NOT NULL,
    source_kind  TEXT NOT NULL,               -- downloads | folder | files
    source_ref   TEXT,                        -- downloads: downloads.db batches.id; folder: its path
    created_at   REAL NOT NULL
);
ALTER TABLE projects ADD COLUMN batch_id INTEGER REFERENCES batches(id) ON DELETE SET NULL;
ALTER TABLE projects ADD COLUMN source_path TEXT;          -- the narration file it was made from
ALTER TABLE projects ADD COLUMN source_fingerprint TEXT;   -- media.fingerprint of it (= library.db / downloads.db)
ALTER TABLE projects ADD COLUMN source_download_id INTEGER; -- downloads.db files.id, when it came from a download
CREATE INDEX idx_projects_batch ON projects(batch_id);
CREATE INDEX idx_projects_source_fp ON projects(source_fingerprint);
CREATE INDEX idx_projects_source_path ON projects(source_path);
CREATE VIEW v_batches AS
SELECT b.id, b.name, b.source_kind, b.source_ref, b.created_at,
       COUNT(p.id) AS total,
       SUM(p.stage IN ('waiting', 'transcribing', 'transcribed', 'suggesting')) AS working,
       SUM(p.stage IN ('ready', 'exporting', 'exported')) AS ready,
       SUM(p.stage = 'exported') AS exported,
       SUM(p.stage = 'failed') AS failed
FROM batches b LEFT JOIN projects p ON p.batch_id = b.id
GROUP BY b.id;
"""


# The bucket: videos set aside (in Footage Analyzer's Downloads, or here) to make reels of later.
V4 = """
CREATE TABLE bucket (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    path              TEXT NOT NULL UNIQUE,   -- the video or audio file
    title             TEXT,
    download_file_id  INTEGER,                -- downloads.db files.id of the video, when it was downloaded
    cover_file_id     INTEGER,                -- downloads.db files.id of its thumbnail
    platform          TEXT,
    username          TEXT,
    duration          REAL,                   -- seconds
    size_bytes        INTEGER,
    added_at          REAL NOT NULL
);
CREATE INDEX idx_bucket_added ON bucket(added_at);
"""


V5 = """
CREATE TABLE reel_seo (
    project_id     INTEGER PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
    title          TEXT,
    description    TEXT,
    tags_json      TEXT,                   -- ["tag", ...]
    hashtags_json  TEXT,                   -- ["Tag", ...] without #
    titles_json    TEXT,                   -- every title option written, newest first
    strategy_json  TEXT,                   -- topic, intent, audience, vibe, keywords, entities, questions
    research_json  TEXT,                   -- YouTube / Google search suggestions looked up
    language       TEXT,                   -- language written in
    model          TEXT,
    edited         INTEGER NOT NULL DEFAULT 0,  -- 1 once changed by hand
    created_at     REAL NOT NULL,
    updated_at     REAL NOT NULL
);
"""

V6 = """
ALTER TABLE reel_seo ADD COLUMN descriptions_json TEXT;  -- earlier descriptions, newest first
CREATE TABLE reel_thumbnail (
    project_id     INTEGER PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
    file_path      TEXT NOT NULL,          -- the JPEG (in the reel's folder)
    width          INTEGER NOT NULL,
    height         INTEGER NOT NULL,
    size_bytes     INTEGER NOT NULL,
    spec_json      TEXT,                   -- how it was built: background (frame or own image), text, look
    source_path    TEXT,                   -- the own image it was built on, kept to edit it again
    created_at     REAL NOT NULL,
    updated_at     REAL NOT NULL
);
"""


V7 = """
ALTER TABLE segments ADD COLUMN mood TEXT;  -- the line's feeling, for footage of that mood (matcher.MOODS)
ALTER TABLE segments ADD COLUMN tone TEXT;  -- the whole narration's feeling, as the model gave it with this line
"""


V8 = """
ALTER TABLE projects ADD COLUMN source_width INTEGER;   -- the narration file's own picture: NULL not checked, 0 none
ALTER TABLE projects ADD COLUMN source_height INTEGER;
CREATE TABLE tags (                                       -- groups you put reels in, to find them again
    id          INTEGER PRIMARY KEY,
    name        TEXT NOT NULL UNIQUE COLLATE NOCASE,
    created_at  REAL NOT NULL
);
CREATE TABLE project_tags (
    project_id  INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    tag_id      INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    PRIMARY KEY (project_id, tag_id)
);
CREATE INDEX idx_project_tags_tag ON project_tags(tag_id);
"""


V9 = """
ALTER TABLE clips ADD COLUMN scale REAL NOT NULL DEFAULT 1;    -- zoom on top of the fit (framing.py)
ALTER TABLE clips ADD COLUMN pos_x REAL NOT NULL DEFAULT 0;    -- its centre from the frame's centre, share of the width
ALTER TABLE clips ADD COLUMN pos_y REAL NOT NULL DEFAULT 0;    -- and of the height
ALTER TABLE clips ADD COLUMN crop_x REAL NOT NULL DEFAULT 0;   -- the part of the source it uses, shares of the source
ALTER TABLE clips ADD COLUMN crop_y REAL NOT NULL DEFAULT 0;
ALTER TABLE clips ADD COLUMN crop_w REAL NOT NULL DEFAULT 1;
ALTER TABLE clips ADD COLUMN crop_h REAL NOT NULL DEFAULT 1;
ALTER TABLE export_clips ADD COLUMN scale REAL NOT NULL DEFAULT 1;
ALTER TABLE export_clips ADD COLUMN pos_x REAL NOT NULL DEFAULT 0;
ALTER TABLE export_clips ADD COLUMN pos_y REAL NOT NULL DEFAULT 0;
ALTER TABLE export_clips ADD COLUMN crop_x REAL NOT NULL DEFAULT 0;
ALTER TABLE export_clips ADD COLUMN crop_y REAL NOT NULL DEFAULT 0;
ALTER TABLE export_clips ADD COLUMN crop_w REAL NOT NULL DEFAULT 1;
ALTER TABLE export_clips ADD COLUMN crop_h REAL NOT NULL DEFAULT 1;
"""


V10 = """
ALTER TABLE projects ADD COLUMN about TEXT;  -- what the video is about, in the creator's words, for its SEO
"""


class MigrationError(RuntimeError):
    pass


def _run_sql(c: sqlite3.Connection, script: str) -> None:
    """Run statements one by one (executescript would commit the open transaction)."""
    plain = "\n".join(ln.split("--")[0].rstrip() for ln in script.splitlines())  # no "--" or ";" in strings here
    for stmt in plain.split(";"):
        if stmt.strip():
            c.execute(stmt)


def _v1(c: sqlite3.Connection) -> None:
    _run_sql(c, V1)


def _v2(c: sqlite3.Connection) -> None:
    _run_sql(c, V2_TABLES)
    old = c.execute("SELECT id, transcript_json, keywords_json, timeline_json FROM projects ORDER BY id").fetchall()
    for p in old:
        transcript = json.loads(p["transcript_json"] or "null")
        keywords = json.loads(p["keywords_json"] or "null")
        clips = json.loads(p["timeline_json"] or "null") or []
        cols = rows.write_transcript(c, p["id"], transcript)
        cols.pop("language", None)  # the project's own language columns are already right
        cols.pop("language_name", None)
        c.execute("UPDATE projects SET speech_status=?, transcript_model=? WHERE id=?",
                  (cols["speech_status"], cols["transcript_model"], p["id"]))
        rows.write_keywords(c, p["id"], keywords)
        rows.write_clips(c, p["id"], clips, rows.library_rows(cl["video_id"] for cl in clips))
    _backfill_exports(c)
    for column in ("transcript_json", "keywords_json", "timeline_json"):
        c.execute(f"ALTER TABLE projects DROP COLUMN {column}")
    _run_sql(c, V2_VIEWS)


def _backfill_exports(c: sqlite3.Connection) -> None:
    """Record earlier successful exports whose file is still there, from the reel as it is now."""
    jobs = c.execute("SELECT id, project_id, output_path, finished_at FROM jobs "
                     "WHERE kind='export' AND status='done' AND output_path IS NOT NULL ORDER BY id").fetchall()
    for j in jobs:
        path = Path(j["output_path"])
        if not path.is_file():
            continue
        project = rows.read_project(c, j["project_id"])
        if project is None:
            continue
        clips = project["timeline"]
        try:
            rows.insert_export(c, project, clips, path, rows.probe_output(path),
                               rows.library_rows(cl["video_id"] for cl in clips),
                               job_id=j["id"], backfilled=True, created_at=j["finished_at"])
        except OSError as e:  # the file went away meanwhile
            log.warning("could not record the earlier export %s: %s", path, e)


def _v3(c: sqlite3.Connection) -> None:
    _run_sql(c, V3)


def _v4(c: sqlite3.Connection) -> None:
    _run_sql(c, V4)


def _v5(c: sqlite3.Connection) -> None:
    _run_sql(c, V5)


def _v6(c: sqlite3.Connection) -> None:
    _run_sql(c, V6)


def _v7(c: sqlite3.Connection) -> None:
    _run_sql(c, V7)


def _v8(c: sqlite3.Connection) -> None:
    _run_sql(c, V8)


def _v9(c: sqlite3.Connection) -> None:
    _run_sql(c, V9)


def _v10(c: sqlite3.Connection) -> None:
    _run_sql(c, V10)


MIGRATIONS = [(1, _v1), (2, _v2), (3, _v3), (4, _v4), (5, _v5), (6, _v6), (7, _v7), (8, _v8), (9, _v9),
              (10, _v10)]
BACKUPS = {2: "reels.db.bak-v1", 3: "reels.db.bak-v2", 4: "reels.db.bak-v3", 5: "reels.db.bak-v4",
           6: "reels.db.bak-v5", 7: "reels.db.bak-v6", 8: "reels.db.bak-v7",
           9: "reels.db.bak-v8", 10: "reels.db.bak-v9"}  # copy of the database made before that migration


def version(db_path: Path) -> int:
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()


def _backup(conn: sqlite3.Connection, target: Path) -> None:
    if target.exists():
        return  # an earlier try already kept the original
    dest = sqlite3.connect(target)
    try:
        conn.backup(dest)
    finally:
        dest.close()
    log.info("copied reels.db to %s before upgrading it", target)


def migrate(db_path: Path) -> int:
    """Bring reels.db up to the newest schema. Returns the version reached; raises MigrationError (the database
    is then left at the last version that worked)."""
    conn = sqlite3.connect(db_path, timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    try:
        current = conn.execute("PRAGMA user_version").fetchone()[0]
        had_data = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='projects'").fetchone()
        for number, step in MIGRATIONS:
            if number <= current:
                continue
            if number in BACKUPS and had_data:
                _backup(conn, db_path.with_name(BACKUPS[number]))
            conn.execute("BEGIN IMMEDIATE")
            try:
                step(conn)
                conn.execute(f"PRAGMA user_version = {number}")
                conn.execute("COMMIT")
            except Exception as e:
                conn.execute("ROLLBACK")
                raise MigrationError(f"upgrade {number} failed: {e}") from e
            log.info("reels.db upgraded to version %d", number)
            current = number
        return current
    finally:
        conn.close()
