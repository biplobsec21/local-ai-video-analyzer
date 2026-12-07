# Tasks

All checks run against the scratch test server (`footage-analyzer-test`, port 8766, scratch `ANALYZER_DATA_DIR`, analyzer queue paused), with at most 20 library videos. They never touch the user's 8765 server, real data or drive. The project has no test framework and no new packages are added, so checks are `uv run python -c ...` / small scripts in the scratchpad, `curl`, `ffprobe`, and the browser pane.

## 1. Foundation: package, storage, tool shell

- [x] 1.1 Create `app/reelgen/` (`__init__.py`, `store.py`, `routes.py` with `APIRouter(prefix="/api/reel-generator")`), add `REELS_DIR` to `config.py` and create it at start. Verify that importing `app.reelgen` succeeds and `ruff check app/reelgen` is clean.
- [x] 1.2 Implement `store.py`: the `reels.db` schema (projects, suggestions, jobs, settings), connect/migrate, and project CRUD with a `version` bump and stale-version rejection. Verify with a scratch script that a project is created, updated, rejected on a stale version, and deleted.
- [x] 1.3 Add `app/gpu.py` `model_lock` and take it in the analyzer `Worker` around each video's model work. Verify with the test server: a library video still analyzes and the queue summary is unchanged.
- [x] 1.4 Wire `reelgen.router` and the reel worker start/stop into `main.py`. Add the `reel-generator` registry entry (icon from `shared/icons.js`, adding a `reel` icon if needed) and `app/static/tools/reel-generator/index.html` using the shared shell. Verify that `/reel-generator` loads, the home page and sidebar show the third tool, and Footage Analyzer and Download still load.
- [x] 1.5 Add `config.FFMPEG_LIBASS` lookup (`REEL_FFMPEG`, then ffmpeg-full paths, then PATH with the `ass` filter, cached) and `GET /api/reel-generator/status` reporting it. Verify it resolves to `/opt/homebrew/opt/ffmpeg-full/bin/ffmpeg` here and reports "missing" when `REEL_FFMPEG` points to the plain ffmpeg.

## 2. Projects and upload (spec: reel-projects)

- [x] 2.1 `POST /projects` multi-file upload: stream to `reels/<id>/`, check with ffprobe that there is an audio stream, accept audio and video extensions, return `skipped` with reasons, and queue a `transcribe` job per project. Verify with `curl` uploading 2 audio files + 1 `.pdf`: 2 projects, 1 skipped.
- [x] 2.2 `GET /projects` (newest first, name, duration, stage, error), `GET/PUT /projects/{id}` (version check, 409 on stale), rename, and `DELETE` (removes the project folder only). Verify with `curl`, including that a library file used by the project still exists after delete.
- [x] 2.3 Project list page: upload drop zone (multi-file), list with stage badges refreshed by polling, failed reason + "Try again", rename, delete with confirm, and the skipped-files message. Verify in the browser pane at desktop and phone width and in dark mode.
- [x] 2.4 Document the tool in `README.md` (what it does, where `reels.db` and `reels/` live, the ffmpeg-full requirement), and verify the README steps match the UI.

## 3. Transcription (spec: reel-transcription)

- [x] 3.1 Add an optional `max_seconds` to `transcribe.transcribe()` (default unchanged) so reels get the whole file, including the Bangla model path. Verify that analyzer transcription of a test library video gives the same result as before, and a reel transcription of a >`WHISPER_MAX_SECONDS` file covers its full length.
- [x] 3.2 Implement `reelgen/transcribe.py`: run `transcribe.transcribe`, then the `-ml 1 -sow` word pass with the detected language/model, merge words (`to_words` rules), assign them to segments by midpoint, and save `transcript_json`. Verify on a short English and a short Bangla sample that segments are ordered and non-overlapping, and that every word lies inside its segment.
- [x] 3.3 Implement `reelgen/worker.py`: a single job thread (transcribe → auto-chain suggest → export), `model_lock` for model jobs, re-queue on startup, cancel by killing the subprocess, and stage updates. Verify by uploading 3 files (they run in order) and by restarting the server mid-queue (unfinished jobs resume).
- [x] 3.4 No-speech handling: mark the project "no speech" and still allow the editor. Verify with a music-only clip.
- [x] 3.5 Transcript edits API: edit text (keep or redistribute word times), split/merge segments, adjust times, the `edited` flag, and "Transcribe again" with an explicit replace flag. Verify with scratch-script cases for same word count, changed word count, split and merge.
- [x] 3.6 Downloads: SRT, word-level SRT, and TXT with `[HH:MM:SS --> HH:MM:SS]` lines, reflecting edits. Verify the files open in a player / text editor with the corrected text.

## 4. Footage matching (spec: reel-footage-matching)

- [x] 4.1 Keyword extraction in `reelgen/matcher.py`: batched Ollama `/api/chat` with a JSON schema (English keywords, category from `CATEGORY_GUIDE`, neighbour context); on `EngineUnavailable`, re-queue with the "AI model not running" reason and back off. Verify on the test server with the model running (keywords stored) and with Ollama stopped (project waits, then resumes).
- [x] 4.2 In-memory index over `status='done'` videos (tags by kind, category, subcategory, scene, description), cached with invalidation on count / newest `analyzed_at`; weighted scoring with phrase matching and orientation/duration bonuses; top 12 per segment with matched terms. Verify with the ≤20-video test library that a "kaaba night" segment ranks the matching clips first and pending/failed videos never appear.
- [x] 4.3 Auto-pick (best clip not used in the previous 3 segments, `manual` picks kept) and the refresh endpoint for one segment or the whole project. Verify that neighbours don't repeat when alternatives exist and that a manual pick survives a whole-project refresh.
- [x] 4.4 Library search endpoint for the editor (reuse `db._filters`, done-only, category filter, thumbnails, duration, orientation). Verify that a `curl` search returns only analyzed videos and excludes missing files.

## 5. Subtitles and effects (spec: reel-editor, reel-export)

- [x] 5.1 `reelgen/subtitles.py`: `layout(transcript, style)` porting `group_words` (max words, gap, sentence end, max chars) and the styles (named colours, position, size and margin %, font, outline, pop, fade); `GET /projects/{id}/subtitles` returns it. Verify that a scratch script gives the same grouping as `trascriptionapp/srt_to_animated_ass.py` on one shared word SRT.
- [x] 5.2 ASS writer from the layout (per-word Dialogue with `\c`, pop `\t`, group `\fad`, `Encoding -1`, PlayRes = output size). Verify by burning it onto a black 1080×1920 clip with the libass ffmpeg and checking a screenshot shows the highlighted word at the expected time.
- [x] 5.3 `reelgen/effects.py`: one table of presets (looks: none, warm, cool, vivid, bw; Ken Burns; fit-fill / fit-blur; transitions: cut, crossfade) giving a CSS value and an ffmpeg filter each, served as JSON, plus defaults and the "save as default" setting. Verify that each look's ffmpeg filter runs on a test clip and its CSS value applies in the browser.

## 6. Editor panel (spec: reel-editor)

- [x] 6.1 Waveform peaks (`peaks.json` via ffmpeg 8 kHz mono, downsampled) and the audio stream endpoint with Range. Verify the endpoint serves partial content (`curl -r`) and the peaks length matches the duration.
- [x] 6.2 Editor layout: player (aspect from settings), three-track timeline (waveform, footage blocks with thumbnails, subtitle blocks), playhead, zoom, and clicking a block to seek. Verify in the browser pane with a transcribed test project.
- [x] 6.3 Timeline fill rules on the client and server (clips cover the segments, gaps covered by a neighbour, short clips slowed to 0.6× and then looped). Verify that a scratch script on the timeline model leaves no gaps, and that the preview shows no black frames across a pause.
- [x] 6.4 Clip editing: drag boundaries, in-point trim, reorder, split, remove (the neighbour fills), and add from suggestions/search at the playhead; suggestion and search side panel with muted previews. Verify each action in the browser pane and that the saved project reflects it after a reload.
- [x] 6.5 Preview playback: `<audio>` clock, two double-buffered muted `<video>` elements, drift correction, crossfade via opacity, CSS looks and Ken Burns, and the subtitle overlay from the layout JSON with highlight/pop/fade. Verify in the browser that play/pause/seek stay in sync and only the narration is heard.
- [x] 6.6 Transcript panel in the editor (edit text inline, split/merge, times), subtitle preview updating live, settings panel (aspect, fit, subtitle style, transition, motion, look, save as default). Verify that changes show in the preview immediately and persist after a reload.
- [x] 6.7 Autosave (debounced PUT with version, 409 → reload notice), undo/redo stack (Cmd+Z / Shift+Cmd+Z and buttons), and editing locked while a suggest job runs. Verify undo/redo of a removed clip, and the conflict notice when a refresh lands during an edit.
- [x] 6.8 Check the editor at phone and desktop widths and in dark mode, and update the README with how-to steps for the editor.

## 7. Export (spec: reel-export)

- [x] 7.1 `reelgen/render.py` stage 1: a per-clip intermediate (in-point, loop/slow-down, fill or blur-fit, Ken Burns, look, 30 fps CFR, `-an`, crossfade padding). Verify with `ffprobe` that each intermediate has the right size, fps, duration and no audio stream.
- [x] 7.2 Stage 2: concat or `xfade` chain, burn the ASS, map only the main audio, H.264/AAC `+faststart`, `-t duration`. Verify on a test project: `ffprobe` shows 1080×1920 H.264/AAC, duration = main audio ±1 frame, one audio stream; and spot-check frames for subtitles and the look.
- [x] 7.3 Pre-flight (all clip files exist; libass ffmpeg present) with named errors; output folder via the folder picker (remembered); safe names with ` (2)` numbering; progress/ETA from `-progress`; cancel removes partial files. Verify the missing-clip and missing-ffmpeg messages, numbering on a second export, and cancel at ~40%.
- [x] 7.4 Export UI: export button and dialog (folder, name), a progress bar per project in the list and editor, an export queue for several projects, and on finish "Reveal in Finder". Verify by exporting 2 test projects back to back in the browser pane.
- [x] 7.5 Update the README with export details (settings, output, ffmpeg-full install hint) and verify that the documented install hint matches the in-app message.

## 8. End-to-end check

- [x] 8.1 Full run on the test server: upload 2 narrations (one English, one Bangla) → transcribed → suggestions from the ≤20-video test library → swap one clip via search, correct one word, change the subtitle colour and look → preview → export both. Verify that the exported files play, contain only the narration audio, and show the corrected word and chosen style.
- [x] 8.2 Regression: Footage Analyzer (analyze one video with the shared lock, search, Downloads page) and Download Any Content still work, and `ruff check app/reelgen` is clean. Restore the parent `launch.json` and stop the test server.

## Workflow follow-up

- Commit locally after review; push only when the user says so.
- Archive the change with the OpenSpec archive workflow once implemented and accepted.
