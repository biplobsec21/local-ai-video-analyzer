# Proposal

## Why

Reels will later get SEO content (titles, captions, hashtags) written from what was edited and exported. Today `reels.db` keeps each reel's sentences, keywords and clips as JSON blobs on the project row, records an export only as a job with a file path, and loses that job when the reel is deleted. So there is no reliable answer to "what text, footage and look went into this MP4?", the content can't be queried, and footage links break if a library video is re-imported. Fixing this now, while there are only a few reels, is cheap; after hundreds of exports it is not.

## What Changes

- Each reel's sentences and timeline clips are stored as rows (`segments`, `clips`) instead of JSON fields. Sentences keep their text, times, edited flag, word timings and the AI's keywords and category; clips keep their library video, timing, in-point, sentence and whether they were picked by hand.
- Every clip also records the library video's **fingerprint** (the same size-plus-sampled-bytes hash Footage Analyzer and Download Any Content use), so the link survives the library being re-imported.
- Every successful export becomes an `exports` row: file path and name, file fingerprint, size, duration, resolution, language, the full text, the look settings and the reel version it came from.
- Each export also gets a frozen copy of its sentences and clips (`export_segments`, `export_clips`), including each clip's library category, subcategory, tags and description as they were at export time. Later edits to the reel or the library don't change it.
- Export records are **kept when a reel is deleted** (the reel link becomes empty); only the reel's own folder and working data are removed.
- Two read-only views give one ready row per reel (`v_reels`, current state) and per export (`v_exports`, frozen state) with its text, language and the footage's categories and tags: the input the SEO feature will use.
- New read-only API endpoints list exports and return one export with its sentences and clips.
- The database gets numbered schema versions. Existing reels are moved from the JSON fields into the new tables on first start, after a backup copy of `reels.db`; exports made before this change are recorded from their finished jobs, marked as backfilled.
- The editor, list page and export keep working exactly as before: the API still sends and receives the same transcript and timeline shapes.

## Capabilities

### New Capabilities
- `reel-records`: How reels, their sentences and clips, and every exported file are stored durably and linked to the library and downloads, so their content can be queried later (for SEO and reporting) without depending on the editor.

### Modified Capabilities
_None._ The behaviour described by the Reel Generator's existing capabilities (`reel-projects`, `reel-transcription`, `reel-footage-matching`, `reel-editor`, `reel-export`, still in the unarchived `add-reel-generator` change) stays the same. `add-reel-generator` should be archived before this change so its specs are in `openspec/specs/` first.

## Impact

- `app/reelgen/store.py`: schema, migrations, row ↔ transcript/timeline conversion, export records, views.
- `app/reelgen/worker.py`: record the export (with fingerprint and snapshot) when an export job finishes.
- `app/reelgen/routes.py`: new `GET /api/reel-generator/exports` and `GET /api/reel-generator/exports/{id}`; existing endpoints unchanged in shape.
- `app/reelgen/matcher.py`: carry the library fingerprint with each video card.
- Reads `library.db` (videos: fingerprint, category, subcategory, tags, description), never writes it. Uses `app/media.fingerprint`.
- `README.md`: the reels database tables and example queries joining `library.db` and `downloads.db`.
- No new packages. SQLite 3.54 (bundled) supports the needed `ALTER TABLE … DROP COLUMN` and JSON functions.
