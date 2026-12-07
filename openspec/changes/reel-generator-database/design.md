# Design

## Context

See proposal.md for why. Today (`app/reelgen/store.py`):

- `projects` holds `transcript_json` (`{status, language, language_name, model, segments: [{start, end, text, edited, words}]}`), `keywords_json` (a list aligned with segments: `{keywords, category}`), `timeline_json` (`[{video_id, start, end, in_point, segment, manual}]`), `settings_json`, `last_export_path`.
- `get_project()` returns those as Python values under `transcript`, `keywords`, `timeline`, `settings`; `update_project(id, fields, version)` writes them and bumps `version` for content fields. Every other module (worker, routes, render, matcher) and the editor only see these dict shapes.
- An export is a `jobs` row (`kind='export'`, `output_path`); `jobs` cascade-delete with the project.
- `library.db` `videos` has `fingerprint` (indexed, may be NULL for old rows), `category`, `subcategory`, `tags` (JSON), `description`, `file_name`, `file_path`, `duration_sec`. `downloads.db` `files.fingerprint` uses the same function, `app/media.fingerprint()`.
- SQLite is 3.54 (supports `DROP COLUMN`, JSON functions, views).

## Goals / Non-Goals

**Goals:**
- Content stored as rows that SQL can query, with the existing API and dict shapes kept, so no other module or the editor needs to change apart from the export record and relinking.
- An immutable record per exported file that outlives the reel.
- A safe, one-time, backed-up upgrade of existing `reels.db` files.

**Non-Goals:**
- The SEO feature itself (titles, captions, hashtags). It will add its own table keyed on `exports.id` / `projects.id`.
- Edit history between exports (every save is not versioned as rows; the export snapshot is the history that matters).
- Writing anything to `library.db` or `downloads.db`.
- Storing word timings as rows (kept as JSON per sentence: they are only needed whole, for subtitles).

## Decisions

### 1. Rows are the source of truth; the store assembles the old shapes

Times are `start_sec` / `end_sec` (not `start` / `end`, which would need quoting in every query). The row helpers live in `app/reelgen/rows.py`, the schema versions in `app/reelgen/schema.py`.

New tables:

```sql
segments (project_id → projects ON DELETE CASCADE, idx, start_sec, end_sec, text, edited, words_json,
          keywords_json, category, PRIMARY KEY (project_id, idx))
clips    (project_id → projects ON DELETE CASCADE, position, start_sec, end_sec, in_point, segment_idx NULL,
          manual, video_id, video_fingerprint NULL, category NULL, tags_json NULL,
          PRIMARY KEY (project_id, position))   -- category/tags: see Decision 5
```

`projects` loses `transcript_json`, `keywords_json`, `timeline_json` and gains `speech_status` (`speech` / `no_speech` / `no_audio` / NULL = not transcribed) and `transcript_model`. `get_project()` rebuilds `transcript` (`{status, language, language_name, model, segments}`), `keywords` (list by `idx`) and `timeline` (list by `position`) from the rows; `update_project()` accepts the same fields and rewrites the rows inside the same transaction as the version check.

- Writing `transcript` replaces that reel's segment text/times/words by `idx` and deletes rows past the new count, keeping each remaining row's `keywords_json`/`category` (the current behaviour: keywords are positional and the editor already shifts them on split/merge before saving).
- Writing `keywords` updates only those columns. Writing `timeline` deletes and re-inserts the reel's clips (a reel has tens of clips; one transaction).
- `list_projects()` replaces its `json_extract` columns with sub-selects (`COUNT(*)` of segments/clips, first clip's `video_id`).

*Alternative:* keep JSON as truth and mirror it into tables on save. Rejected: two copies drift, and every reader must know which one to trust. *Alternative:* change the API to row-shaped data. Rejected: the editor, render and worker would all change for no user-visible gain.

### 2. Fingerprints come from the library, computed only when missing

When clips are written, each clip's `video_fingerprint` is taken from `library.db` `videos.fingerprint` (one `IN (…)` query). If the library row has none, `media.fingerprint(file_path)` is computed (~200 KB read) and kept on the clip only; the library is not written. A clip whose file is unreachable keeps a NULL fingerprint and is filled the next time it is written while reachable.

Relinking (spec "Footage links survive…"): `routes.get_project` and `render.preflight` call `store.relink_clips(project_id)`, which, for clips whose `video_id` is no longer in the library or whose library fingerprint differs from `video_fingerprint`, looks up a `done` video with that fingerprint and updates `video_id`. It does not bump `version` (the content did not change for the user; an open editor saving the old id is relinked again on the next load).

### 3. Export records and their frozen copies

```sql
exports (id, project_id → projects ON DELETE SET NULL, job_id, project_name, project_version, source_name,
         file_path, file_name, fingerprint, size_bytes, duration, width, height, fps,
         language, language_name, text, settings_json, segment_count, clip_count,
         backfilled DEFAULT 0, created_at)
export_segments (export_id → exports ON DELETE CASCADE, idx, start_sec, end_sec, text, edited, words_json,
                 keywords_json, category, PRIMARY KEY (export_id, idx))
export_clips    (export_id → exports ON DELETE CASCADE, position, start_sec, end_sec, in_point, segment_idx,
                 manual, video_id, video_fingerprint, file_name, file_path, video_duration,
                 category, subcategory, tags_json, description, PRIMARY KEY (export_id, position))
```

`worker._export` calls `store.record_export(project, path, probe, library_rows)` after the file is renamed into place, using the **same project dict that was rendered** (loaded at job start), not a reload, so an edit made during rendering cannot leak into the record. `probe` comes from one `ffprobe` of the output (duration, width, height, fps); `size_bytes` and `fingerprint` from the file. `library_rows` is a read of the clips' videos at that moment. All inserts are one transaction. `text` is the sentences joined with spaces.

`jobs.output_path` and `projects.last_export_path` stay as they are (the list page and Show in Finder use them).

*Alternative:* store the snapshot as one JSON column on `exports`. Rejected: the point is to query sentences and footage across exports.

### 4. Deleting a reel keeps exports

`projects` → `exports` is `ON DELETE SET NULL`; everything else hanging off a project cascades. `store.delete_project` is unchanged apart from relying on that. `PRAGMA foreign_keys = ON` is already set per connection.

### 5. Views

```sql
v_reels   -- one row per project: id, name, language, language_name, duration, stage, speech_status,
          -- text (group_concat of segments by idx), segment_count, clip_count,
          -- categories and tags (distinct, from the clips' videos as recorded on the clips)
v_exports -- one row per export: export columns + categories and tags from export_clips
```

SQLite views can't reference an attached database, so `v_reels` takes categories/tags from what is stored in `reels.db`. To make that possible without reading the library, clips also keep `category` and `tags_json` copied from the library when written (refreshed on every timeline write). Joins with `library.db` / `downloads.db` are done by the reader with `ATTACH`; the README shows the queries.

### 6. Numbered migrations with a backup

`PRAGMA user_version` holds the schema version. `store.init()` runs, in order, every migration above the current version:

- **1**: today's schema (`CREATE TABLE IF NOT EXISTS …`), so both new and existing databases reach the same starting point.
- **2**: this change. Before running, copy `reels.db` to `reels.db.bak-v1` (only if migration 2 is pending). In one transaction: create the new tables and views; for each project, parse the three JSON fields and insert segments and clips (fingerprints from the library as in Decision 2); set `speech_status` / `transcript_model`; for each `done` export job whose `output_path` exists, insert an `exports` record with `backfilled = 1` from the project's current content and a probe of the file; drop the three JSON columns; set `user_version = 2`. On any error the transaction rolls back, `user_version` stays 1, the error is logged and the Reel Generator status reports it (the rest of the app starts normally).

`ALTER TABLE … DROP COLUMN` cannot run inside every transaction shape in older SQLite, but 3.54 allows it in a transaction; the migration is tested on a copy of a real pre-change database (the scratch one).

### 7. Read-only API

- `GET /api/reel-generator/exports?project_id=&limit=50&offset=0` → `{items: [export + file_exists], total}`
- `GET /api/reel-generator/exports/{id}` → export + `segments` + `clips` + `file_exists`

No UI in this change; the three-step layout change shows a reel's exports in its last step.

## Risks / Trade-offs

- [Migration bug corrupts reels] → backup copy before migrating, single transaction, tested against a copy of an existing database with edited, no-speech and exported reels; the old file stays as `reels.db.bak-v1`.
- [Fingerprint computation slows saves when the library lacks fingerprints] → computed only for clips missing one and kept on the clip, so at most once per clip; ~200 KB read each.
- [Relinking picks a wrong video] → only exact fingerprint matches with `status='done'`; otherwise the clip stays missing as before.
- [Rows rewritten on every autosave] → a reel has tens of rows; rewriting them in one transaction costs far less than the save request itself. Library lookups for fingerprints/categories are one query per save.
- [Category/tags copied onto clips go stale when the library is re-analyzed] → refreshed whenever the timeline is written; exports take a fresh read at export time, which is what SEO uses.

## Migration Plan

1. Ship with migration 2; first start migrates and leaves `reels.db.bak-v1`.
2. Rollback: stop the app, replace `reels.db` with `reels.db.bak-v1`, run the previous commit. Exports made after the upgrade would only be lost from the database, not on disk.
3. The backup can be deleted by hand once the user is happy; the app doesn't delete it.
