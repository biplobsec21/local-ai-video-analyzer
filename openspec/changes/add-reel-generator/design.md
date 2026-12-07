# Design

## Context

See proposal.md for the motivation and specs/ for the required behaviour. This section only covers what in the current code shapes the approach.

- **App shape.** The app is one FastAPI process (`app/main.py`) with vanilla-JS tool pages. A tool is a folder under `app/static/tools/<id>/` plus an entry in `registry.js`; `/<id>` is served automatically. Download Any Content is the model for a self-contained tool: package `app/downloader/` with its own `routes.py` (`APIRouter(prefix="/api/download")`), its own worker thread and its own SQLite file (`downloads.db`). It is wired into `main.py` with `include_router` and start/stop in the lifespan.
- **Transcription.** `app/transcribe.py` already runs whisper.cpp with Silero VAD, a large-v3 language check, Bangla on `large-v3`, and hallucination/loop filters. It returns segments `{start, end, text}`, but:
  - it has no word timings (`-oj`, no `-ml 1 -sow`);
  - it cuts audio at `WHISPER_MAX_SECONDS` / `WHISPER_SLOW_MAX_SECONDS`, which suits tagging but not a reel that needs the whole narration.
- **Library.** `library.db` holds `videos` (status `done` = analyzed; category, subcategory, scene, description, analysis_json, transcript, duration_sec, width, height) and `video_tags` (kind = suggested | object | atmosphere). `db._filters` does LIKE search. Clips stream from `/api/videos/{id}/stream` (`FileResponse`, which supports Range) and thumbnails from `/api/videos/{id}/thumb`.
- **Shared models.** The analyzer `Worker` is an in-process thread that keeps whisper and the Ollama vision model busy one video at a time. On a Mac, a second model loading at the same time slows both and can run out of memory.
- **ffmpeg.** The `ffmpeg` in PATH (`/opt/homebrew/bin/ffmpeg`) has `xfade` and `zoompan` but **no** `ass`/`subtitles` filter. `ffmpeg-full` is installed at `/opt/homebrew/opt/ffmpeg-full/bin/ffmpeg` and has libass. AI Caption Studio (`trascriptionapp/animate.sh`) relies on the same split.
- **Proven caption logic.** `trascriptionapp/srt_to_animated_ass.py` covers:
  - word grouping: max 3 words, 0.6 s gap, sentence-end break, max chars;
  - per-word highlight plus a `\fscx` pop and a group fade;
  - RTL-safe `Encoding -1`;
  - named colours, position, size and margin defaults.

## Goals / Non-Goals

**Goals:**
- Reuse the existing transcription, library and tool infrastructure. No new Python packages.
- One source of truth for subtitle layout, used by both preview and export, so they cannot drift.
- Export that scales to long narrations (10+ minutes, 100+ clips) with real progress and cancel.
- Matching that stays fast on a library of ~100K analyzed videos.

**Non-Goals:**
- A general-purpose NLE: no multi-track compositing, keyframes, text layers other than subtitles, or audio mixing.
- Frame-exact preview. The browser preview is near real time and close to the export; the export is the reference.
- Changing how Footage Analyzer analyzes or stores videos.

## Decisions

### 1. A self-contained package `app/reelgen/`, modelled on `app/downloader/`

| Module | Holds |
|---|---|
| `store.py` | `reels.db` schema and access |
| `worker.py` | background job queue |
| `transcribe.py` | narration → segments + words |
| `matcher.py` | keywords → ranked clips |
| `subtitles.py` | group/layout + ASS writer |
| `render.py` | ffmpeg export |
| `routes.py` | `APIRouter(prefix="/api/reel-generator")` |

- Files go under `DATA_DIR/reels/<project_id>/`: the original upload, `peaks.json` for the waveform, and a render temp folder.
- *Why:* this keeps reel data and schema changes away from `library.db` (the library is only read, per spec) and follows a pattern already in the repo.
- *Alternative:* add tables to `library.db`. Rejected: it couples two tools' migrations and risks the library file.

### 2. Data model in `reels.db`

- `projects`:
  - id, name, source_name, audio_path, duration, language, stage, error, version
  - created_at, updated_at, last_export_path
  - `transcript_json`: segments with words and an `edited` flag
  - `timeline_json`: clips `{video_id, start, end, in_point, speed, segment_index, manual}`
  - `settings_json`
- `suggestions`: project_id, segment_index, video_id, score, matched_json, keywords_json.
- `jobs`: id, project_id, kind (`transcribe` | `suggest` | `export`), status (`queued` | `running` | `done` | `failed` | `canceled`), progress, eta, error, output_path, created_at.
- `settings`: key/value (export folder, default project settings).
- `stage` is derived from the latest jobs and data, and is stored for fast listing.
- `version` is bumped on every write. The editor sends the version it loaded; a save with a stale version gets HTTP 409 and the editor reloads. This stops a background suggest job and the editor from silently overwriting each other.

### 3. One job queue thread, sharing a process-wide model lock with the analyzer

- `reelgen.worker` runs jobs one at a time:
  - transcribe → suggest is chained automatically;
  - export jobs queue behind them;
  - unfinished jobs are re-queued on startup.
- A new `app/gpu.py` exposes `model_lock = threading.Lock()`. The analyzer worker takes it around each video's model work, and reel `transcribe` and `suggest` jobs take it around theirs. Reel jobs wait at most one library video.
- Export does not use the lock: it is ffmpeg CPU/VideoToolbox work and runs in the same queue thread.
- *Alternative:* pause the analyzer queue while reels work. Rejected: it changes a user-visible setting (pause is remembered) and races with the user's own pause/resume.
- Cancel: the job row is set to `canceled`; the worker kills the running ffmpeg/whisper subprocess and removes partial files.

### 4. Transcription reuses `app/transcribe.py`, plus a word-timing pass

- Add an optional `max_seconds` argument to `transcribe.transcribe()` (default unchanged = `config.WHISPER_MAX_SECONDS`). Reels pass `0` (whole file), and the Bangla slow-model cap is bypassed the same way. Footage Analyzer behaviour does not change.
- Words come from a second whisper.cpp run with `-ml 1 -sow`, the approach proven in AI Caption Studio:
  - it uses the already detected language and chosen model;
  - word cues are merged into tokens (`to_words`: glue split words, drop `[Music]`-style cues);
  - each word is assigned to the segment whose time range contains its midpoint.
- The first pass decides which segments exist (it has the hallucination and loop filters); a segment's text is then its words joined, so the transcript the user corrects and the subtitles are always the same words. Words of dropped segments are dropped too.
- *Alternative:* `-ojf` token timestamps (optionally with `--dtw`). Kept as a fallback if the second pass proves too slow, but not first choice: token-to-word joining for Bangla/Arabic is fragile.
- When the user edits segment text:
  - if the word count is unchanged, word times are kept;
  - otherwise the segment's time is spread over the new words in proportion to their character length;
  - the segment is marked `edited` and "Transcribe again" asks before replacing it.

### 5. Matching: AI keywords in English, then an in-memory inverted index over analyzed videos

- **Keywords.** Segments go to Ollama `TEXT_MODEL` in batches of ~10, each with one segment of context on both sides. The call uses `/api/chat` with a JSON schema, as `analyzer.py`/`seo.py` do: `{index, keywords[3-8], category}`.
  - Category is limited to `analyzer.CATEGORY_GUIDE`.
  - The prompt asks for **English** keywords whatever the narration's language, because library tags are written in English by the vision model.
  - `EngineUnavailable` puts the job back in the queue with the reason "AI model not running". The worker retries it on a backoff.
- **Index.** Each suggest job loads all `status='done'` videos:
  - fields: id, file_path, duration, width, height, category, subcategory, scene, description, and tags by kind;
  - built into token → {video_id: field weight};
  - cached in memory and rebuilt when the count or the newest `analyzed_at` changes.
- **Score.**
  - Field weights: suggested tag 3, object 2.5, category match 2, subcategory/scene 1.5, atmosphere 1, description word 1.
  - Multi-word keywords match as phrases on tags and as all-words on the description.
  - Small bonuses for orientation matching the project aspect and for duration ≥ the segment span.
  - Clips whose file is missing are dropped when shown.
- The top 12 are stored per segment, with the matched terms for display.
- *Alternative:* per-segment LIKE queries through `db._filters`. Fine for manual search (reused as-is, filtered to `done`), but 8 keywords × 20 segments × 100K rows is too slow for ranking.
- *Alternative:* embeddings/vector search. Better recall but needs an embedding model and a stored index. Deferred; the scorer sits behind one function so it can be swapped later.
- **Auto-pick.** Greedy in segment order: take the best-scoring clip not used in the previous 3 segments, and fall back to the best clip if none is left. Clips marked `manual` are never replaced unless the user asks for it.

### 6. Subtitle layout computed once in Python, rendered twice

- `subtitles.layout(transcript, style)` ports `group_words` and the timing rules from `srt_to_animated_ass.py`. It returns groups of words, each with times, plus the resolved style:
  - font, size as % of width, margin as % of height
  - colours, outline, pop, fade
- The editor fetches this JSON (recomputed on each transcript or style change, debounced) and draws it in a DOM overlay scaled to the player. Highlight, pop and fade are CSS transitions with the same durations as the ASS tags.
- Export turns the same layout into ASS: one Dialogue line per word with `\c`, `\t(...\fscx118)` pop, and `\fad` on a group's first word, `Encoding -1`, PlayRes = output size. ASS is burned with the libass ffmpeg.
- *Why:* one grouping function means preview and export always agree on text, grouping and timing (spec: reel-editor "animated word by word", reel-export "matches the editor").
- *Alternative:* group in JS and send the ASS to the server, or duplicate the logic in both languages. Rejected: two implementations drift.
- Fonts: the defaults (Kohinoor Bangla, Geeza Pro, Helvetica) are macOS system fonts, so libass and the webview find the same faces. The picker lists only fonts that both can use.

### 7. Browser preview: two `<video>` elements, double-buffered

- The main audio plays in an `<audio>` element and is the clock. Footage plays in two stacked muted `<video>` elements: the next clip is preloaded and seeked to its in-point in the hidden one, then swapped (or cross-faded with CSS opacity for the crossfade transition).
- Clip sources are the existing `/api/videos/{id}/stream`. Drift over 0.15 s from the audio clock is corrected by seeking.
- Effects are previewed with CSS:
  - looks: `filter` presets;
  - Ken Burns: a `transform: scale()` animation;
  - fit-with-blur: a blurred duplicate behind the clip.
- Effects are defined in one table (`effects.py`, served as JSON), giving both the CSS and the ffmpeg filter for each preset so the two stay paired.
- *Alternative:* render a low-resolution proxy on the server for every preview. Exact, but slow to update after every edit. Rejected for the main editor; it can be added later as "Preview render".
- Timeline UI is plain DOM: absolutely positioned blocks on a time scale, with drag handles for boundaries and in-points. The waveform is drawn on a canvas from `peaks.json`, which is computed once per project by ffmpeg decoding to 8 kHz mono and down-sampling in Python. Undo/redo is a client-side command stack over the project document; saves are debounced PUTs with the version check from Decision 2.

### 8. Export in two stages with the libass ffmpeg

- **Stage 1, per clip, to a temp file.** Each clip is rendered as a normalised H.264 intermediate at the output size, 30 fps CFR, `-an`, with:
  - `-ss in_point`, plus `-stream_loop` when a clip is looped;
  - `setpts` for slow-down, at most 0.6× speed before looping;
  - scale+crop for fill, or scale + blurred background for fit;
  - `zoompan` for Ken Burns;
  - the look filter from `effects.py`.
- With crossfade, each clip gets the transition length added so `xfade` overlaps keep the total length.
- **Stage 2, final pass.** The intermediates are joined with the concat demuxer for cuts, or an `xfade` chain for crossfades. The ASS is burned in and the main audio is mapped:
  `-map [v] -map 1:a -c:v libx264 -crf 18 -pix_fmt yuv420p -c:a aac -b:a 192k -movflags +faststart -t <duration>`
- Progress comes from `-progress pipe:1`, weighted by stage: clips ~70%, final ~30%. ETA comes from the observed speed.
- *Why:* a single `filter_complex` with 100+ inputs is slow to start, hard to debug and memory-heavy. Per-clip intermediates give real progress, clear errors naming the failing clip, and simple cancel.
- *Alternative:* `-c:v h264_videotoolbox` for speed. Offered later as a setting; libx264 first, for quality and predictability.
- **ffmpeg lookup.** `config.FFMPEG_LIBASS` takes `REEL_FFMPEG` if set, else the first of `/opt/homebrew/opt/ffmpeg-full/bin/ffmpeg`, `/usr/local/opt/ffmpeg-full/bin/ffmpeg`, `ffmpeg` in PATH whose `-filters` lists `ass`. The check is cached. If none is found, export is refused with the install hint (spec: reel-export).
- **Output names.** Names are made safe, and an existing file gets ` (2)`, ` (3)`, ... appended. The export folder is chosen with the existing folder picker (`app/folders.py`, `/api/browse`) and remembered in `settings`.

### 9. Upload

- `POST /api/reel-generator/projects` uses `UploadFile` with python-multipart, as `/api/videos/upload` does.
- Files are streamed to `reels/<id>/` and checked with `ffprobe`: they must have an audio stream. Accepted extensions are `VIDEO_EXTENSIONS` plus common audio types (`.mp3 .m4a .wav .aac .flac .ogg .opus`).
- Files that cannot be used are returned in `skipped` with a reason, and the page shows them.

## Risks / Trade-offs

- [Preview differs slightly from export: CSS filters vs ffmpeg `eq`/`colorbalance`, browser seek latency] → Paired effect presets in one table, subtitles from one layout function, and a note in the UI that the export is exact. A short "Preview render" can be added later if needed.
- [Word-timing pass adds transcription time (roughly ×1.5)] → It runs only for reels, in the background, and is limited to the detected language and model. `-ojf` token timing is the fallback if too slow.
- [Reel jobs and the analyzer compete for the models] → The shared `model_lock` gives turn-taking per video. A very long analyzer video can delay a reel job by its length, which is acceptable for background work.
- [Keyword quality depends on the local text model; non-English narration] → Keywords are forced to English, the categories are a fixed list, matched terms are shown so the user sees why a clip was picked, and manual search is always one click away.
- [Library clips on an unplugged drive] → Missing files are filtered from suggestions when shown, checked before export (spec), and marked in the timeline.
- [Big uploads through the browser] → Streamed to disk, never held in memory. Uploads are kept per project and removed on project delete.
- [Fonts for Bangla/Arabic differ between libass and the webview] → Use only macOS system fonts known to both, with `Encoding -1`, as AI Caption Studio does.
- [Concurrent writes (suggest job vs editor)] → Project `version` with 409 on stale saves. The editor locks segment editing while a suggest job for that project runs.

## Migration Plan

- Additive only. New `reels.db` and `reels/` folder are created on first start; `library.db` is untouched. `transcribe.transcribe()` gets an optional argument with the old default.
- The analyzer worker gains the shared lock, which is a behaviour-neutral change when no reel jobs exist.
- Rollback: remove the registry entry and the `include_router`/worker start in `main.py`. `reels.db` and `reels/` can stay or be deleted; nothing else depends on them.
- Testing follows the project's rules: a scratch `ANALYZER_DATA_DIR` on port 8766, a test library of at most 20 videos, and the analyzer queue paused. Never test on the user's real data or the 8765 server.

## Open Questions

- Should export also offer a hardware encoder (`h264_videotoolbox`) setting for speed? It can be added to export settings later without changing the specs.
- Exact default subtitle size and margin for 1:1 and 16:9 (9:16 uses AI Caption Studio's 8% / 22%). These will be tuned during implementation by eye.
