# Tasks

All checks run on the scratch test server (`footage-analyzer-test`, port 8766, scratch `ANALYZER_DATA_DIR`, added to the parent `launch.json` after backing it up and removed afterwards), with at most 20 library videos, never the user's 8765 server, real data or drive. Before starting, copy the scratch `reels.db` from the Reel Generator work (edited, no-speech, Bangla and exported reels) to keep as the "pre-change database" for migration checks. New narrations for testing are uploaded from the user's three files in `~/Downloads/Dua_turnbacktoislamic_1789734010597/` (`[73K_views][1005542272324459].mp4`, `[84K_views][1007893391831309].mp4`, `[90K_views][1001941912762861].mp4`; read only, never moved or changed). No new packages; checks are small scratch scripts, `curl`, `sqlite3`, `ffprobe` and the browser pane.

## 1. Schema versions and new tables

- [x] 1.1 Add `PRAGMA user_version` migrations to `store.init()`: migration 1 is today's schema; a runner applies pending migrations in order inside one transaction each and logs/reports a failure (Reel Generator status shows it, the rest of the app starts). Verify: a fresh data folder ends at version 1 before migration 2 exists, and a forced error in a test migration leaves the version and data unchanged.
- [x] 1.2 Migration 2, part one: create `segments`, `clips`, `exports`, `export_segments`, `export_clips` with the keys and `ON DELETE` rules from design.md, add `projects.speech_status` and `transcript_model`, and copy `reels.db` to `reels.db.bak-v1` before it runs. Verify with `sqlite3 .schema` on a fresh folder and on a copy of the pre-change database, and that the backup is made only once.

## 2. Reel content as rows

- [x] 2.1 Rewrite `get_project()` to assemble `transcript`, `keywords` and `timeline` from rows, and `update_project()` to write them (segment text/times/words by idx keeping keywords; keywords alone; clips replaced) in the same transaction as the version check. Update `list_projects()` counts and cover. Verify with a scratch script: round-trip of an edited transcript, a split and a merge (keywords stay on their sentences), a timeline change, a stale version still gives `StaleVersion`, and `check_logic.py` still passes.
- [x] 2.2 Fill each clip's `video_fingerprint`, `category` and `tags_json` from `library.db` on every timeline write, computing the fingerprint with `media.fingerprint` only when the library has none (library untouched). Verify: clips of a scratch reel carry the library's fingerprints, and one for a library row with a NULL fingerprint is computed (and the library row is still NULL).
- [x] 2.3 Add `store.relink_clips()` and call it from `GET /projects/{id}` and `render.preflight`. Verify on the scratch server: delete a used library video row and re-import its file (new id) → the reel opens and exports with the new id; a fingerprint with no library match stays reported as missing.
- [x] 2.4 Migration 2, part two: move each project's JSON fields into rows, set `speech_status`/`transcript_model`, then drop the three JSON columns. Verify on a copy of the pre-change database: every reel opens in the browser pane with the same sentences, corrections, clips and settings as before (compare the API output before/after with a script), and a second start changes nothing.

## 3. Export records

- [x] 3.1 `store.record_export()` and the call in `worker._export` after the rename, from the rendered project dict, an `ffprobe` of the file, its size and fingerprint, and a read of the clips' library rows, in one transaction. Verify: export a scratch reel → one `exports` row with path, fingerprint (equal to `media.fingerprint` of the file), size, 1080×1920, 30 fps, duration, language, text and settings; its `export_segments`/`export_clips` match the reel; a canceled export and a failed (missing clip) export add no row.
- [x] 3.2 Frozen copies: verify by correcting a word and changing a library video's tags in the scratch `library.db` after an export → the export's sentence and clip rows keep the old values; a second export creates a second record with the new ones.
- [x] 3.3 Deleting a reel keeps its exports (`project_id` becomes NULL, frozen rows stay). Verify by deleting an exported scratch reel through the UI and checking the rows and the API listing.
- [x] 3.4 Migration 2, part three: backfill `exports` (`backfilled = 1`) from finished export jobs whose file exists. Verify on a copy of the pre-change database: one record per existing exported file, none for files that were deleted.

## 4. Views, API and joins

- [x] 4.1 Create `v_reels` and `v_exports`. Verify with `sqlite3` that each reel/export appears once with its full text, language, counts, and distinct footage categories and tags.
- [x] 4.2 Add `GET /api/reel-generator/exports` (project filter, paging, `file_exists`) and `GET /api/reel-generator/exports/{id}` (with segments and clips). Verify with `curl`, including a moved file showing `file_exists: false` and a deleted reel's exports still listed.
- [x] 4.3 Verify the fingerprint joins with a scratch script that `ATTACH`es the scratch `library.db` and a scratch `downloads.db` row sharing a clip's fingerprint: the export's clips resolve to the library video and the download.

## 5. Documentation and regression

- [x] 5.1 README: a "Reel Generator database" subsection listing the tables and views (like the downloads database table), the backup file, and example `ATTACH` queries joining `library.db` and `downloads.db`. Verify the queries in it run against the scratch databases.
- [x] 5.2 Regression on the scratch server: upload, transcribe, suggest, edit (split, merge, swap clip, undo, conflict notice), export, cancel, no-speech reel, Bangla reel; Footage Analyzer and Download Any Content still load; `uvx --offline ruff check app/reelgen` is clean. Restore the parent `launch.json` and stop the test server.

## Workflow follow-up

- Archive `add-reel-generator` before archiving this change, so its specs are in `openspec/specs/` first.
