# Proposal

## Why

The app can already tag and describe a large footage library and download new content, but turning a voice-over into a finished reel is still manual: transcribe it in a separate app (AI Caption Studio in `trascriptionapp`), hunt for matching clips by hand, mute them, line them up, and burn animated captions with a script. A third tool, **Reel Generator**, joins those steps in one place and uses the analyzed library, so a narration becomes an exportable vertical video with animated subtitles in minutes, all on this Mac.

## What Changes

- New tool **Reel Generator** in the existing app: an entry in `app/static/tools/registry.js`, a page at `/reel-generator`, and endpoints under `/api/reel-generator/...`. Footage Analyzer and Download Any Content are unchanged.
- **Step 1 – Transcribe:** upload one or many audio or video files (bulk). Each upload becomes a reel project whose main audio is that file. A background queue transcribes each one with the existing whisper.cpp setup (VAD, per-language models), giving segment timestamps and word timings. The transcript can be corrected by hand, and the corrections are kept.
- **Step 2 – Suggest footage:** for each transcript segment, the local Ollama text model turns the words into visual keywords. Those keywords are matched against **analyzed** library videos (tags, objects, atmosphere, category, subcategory, scene, description) to rank suggested clips. The user can accept a suggestion, swap it, or search the library manually and drop any result onto a segment.
- **Step 3 – Mute footage:** footage clips never contribute sound. Only the project's main audio is in the preview and the exported file.
- **Step 4 – Edit and export:** an editor panel with the main audio, the footage track lined up to the segments, and an animated subtitle track (word-by-word highlight and pop, like `srt_to_animated_ass.py`). Settings choose the look: aspect ratio, subtitle style (font, size, colour, highlight, position, words per line), transitions, zoom (Ken Burns) and colour look. Play the reel in the panel, then export an H.264/AAC MP4 through ffmpeg with libass, in a background job with progress.
- Projects are saved in their own database file in the data folder, so work survives restarts and can be reopened.

## Capabilities

### New Capabilities

- `reel-projects`: the Reel Generator tool, its project list and project lifecycle (create by upload, open, rename, delete, saved state).
- `reel-transcription`: bulk transcription of uploaded audio or video into timed segments and word timings, plus manual transcript corrections.
- `reel-footage-matching`: AI keyword extraction per segment, ranking of analyzed library footage against it, and manual library search to pick or swap clips.
- `reel-editor`: the editor panel: timeline of audio, footage and subtitles, clip timing edits, animated subtitle preview, effect settings and playback.
- `reel-export`: rendering a project to an MP4 with muted footage, effects and burned-in animated subtitles, as a background job.

### Modified Capabilities

None. There are no existing specs. Footage Analyzer and Download Any Content keep their behaviour; Reel Generator only reads the library.

## Impact

- **New code:** `app/reelgen/` package (store, transcription queue, matcher, renderer, routes), `app/static/tools/reel-generator/` (page, scripts, styles), and a registry entry.
- **Changed code:** `app/main.py` (include the router, start and stop the queue), `app/config.py` (reel settings: `REELS_DIR`, `FFMPEG_LIBASS`), `README.md`.
- **Data:** new `reels.db` and `reels/` folder (uploads, transcripts, renders) in `ANALYZER_DATA_DIR`. `library.db` is read only.
- **Shared resources:** whisper.cpp and Ollama are already used by the analyzer queue. Reel jobs take turns with it so two models never load at once.
- **Dependencies:** no new Python packages. Export needs an ffmpeg build with libass (`brew install ffmpeg-full`); the user installs it. The app finds it and explains clearly when it is missing.
- **Out of scope:** text-to-speech, music beds, uploading to platforms, cloud AI, and generating new footage. One reel per uploaded file (no merging of several narrations).
