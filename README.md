<div align="center">

# 🎬 Footage Analyzer

### Local AI video analyzer: auto-tag, describe, transcribe and caption thousands of videos, 100% offline on your Mac

**Qwen3-VL** sees your videos · **Whisper** hears them · **Ollama** runs it all locally.<br>
No cloud, no API keys, no per-video cost. Your footage never leaves your computer.

[![Download for Mac](https://img.shields.io/github/v/release/biplobsec21/local-ai-video-analyzer?label=Download%20for%20Mac&logo=apple&color=1f9d63)](https://github.com/biplobsec21/local-ai-video-analyzer/releases/latest)
[![macOS](https://img.shields.io/badge/macOS-Apple%20Silicon-black?logo=apple)](#-requirements)
[![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](#-requirements)
[![Ollama](https://img.shields.io/badge/Ollama-Qwen3--VL-white?logo=ollama&logoColor=black)](https://ollama.com/library/qwen3-vl)
[![Whisper](https://img.shields.io/badge/whisper.cpp-large--v3-6e40c9)](https://github.com/ggml-org/whisper.cpp)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![GitHub stars](https://img.shields.io/github/stars/biplobsec21/local-ai-video-analyzer?style=social)](https://github.com/biplobsec21/local-ai-video-analyzer/stargazers)

<img src="docs/screenshots/library.png" width="900" alt="Footage Analyzer library: AI-tagged videos grouped by category with titles, tags and speech badges">

**[⬇️ Download the Mac app](https://github.com/biplobsec21/local-ai-video-analyzer/releases/latest)** (Apple silicon) · or [install from source](#-install)

**If this saves you hours of manual tagging, please ⭐ star the repo.** It helps other creators find it.

</div>

---

## Contents

- [What it does](#-what-it-does)
- [Screenshots](#-screenshots)
- [Requirements](#-requirements)
- [Install (one command)](#-install)
- [Desktop app (beta)](#%EF%B8%8F-desktop-app-beta)
- [Download the AI models](#-ai-models)
- [How to use it](#-how-to-use-it)
- [Settings](#%EF%B8%8F-settings)
- [Performance](#-performance)
- [How it works](#-how-it-works)
- [Tools: adding a new one](#-tools-adding-a-new-one)
- [Troubleshooting](#-troubleshooting)
- [Roadmap](#-roadmap)

---

## ✨ What it does

Point it at a folder (or a whole drive) of videos. For **every** video it writes:

| | |
|---|---|
| 🏷️ **Category & topic** | `nature / waterfall`, `food / cooking`, `religion / prayer`… from a fixed list, so your library stays consistent |
| 📝 **Description** | 1–2 sentences of what happens in the video |
| 🔎 **Search tags** | 8–15 tags, plus objects, mood, time of day, footage type (real / CGI-AI / animation / slideshow), camera movement |
| 🎙️ **Transcript** | Whisper speech-to-text for the **whole video**, timestamped, in 90+ languages (English, Bangla, Arabic, Hindi, Urdu…) |
| ✍️ **Ready-to-post captions** | Title + caption + hashtags for **YouTube Shorts, Instagram Reels, TikTok and Facebook** |
| 📦 **Export** | Renamed copies with title/keywords written **into the file** (exiftool), Finder tags, caption `.txt` files, CSV/JSON |

Built for **big libraries**: it imported a 36,797-video drive in 4 seconds, discards duplicate files automatically,
retries failures, pauses itself if the drive is unplugged, and resumes after a restart.

**Highlights**

- 🔒 **Fully local & private**: after the one-time model download, it works offline
- 🧠 **Sees *and* hears**: the transcript is used for the description, and the title is written from what is said
  (in the spoken language: English speech → English title, Bangla speech → Bangla title)
- ⚡ **Fast**: ~8.6 s per video on an M4 Pro, thanks to a frame-grid trick that made it **3× faster with better accuracy**
- ♻️ **Duplicate detection**: byte-identical copies are discarded in ~0.2 s instead of analyzed again, and an upload
  that is already in the library is not added (one test folder held the same video 557 times)
- 🔤 **Text-on-screen filter**: footage with captions, titles, subtitles or watermarks is set aside before the model
  runs, so the library keeps clean footage. It reads Latin, Chinese, Japanese, Korean, Arabic, Cyrillic and more with
  macOS's built-in text recognition (no extra download), and nothing is deleted
- 🌡️ **Heat guard for long runs**: when macOS reports the Mac is hot, the queue waits and carries on by itself
  once it has cooled; optionally rest a few seconds between videos (sidebar → *Mac temperature*)
- ✏️ **Edit transcripts** line by line with start/end times and a play-from-here button
- 🗂️ **Folders view, search, filters, grid/list, light & dark mode**
- 🧪 **Benchmark tool** to compare models and settings on your own videos

---

## 📸 Screenshots

| Video details: speech + transcript | Captions for every platform |
|---|---|
| <img src="docs/screenshots/detail-speech.png" alt="Detail panel with video, AI description, speech summary and timestamped transcript"> | <img src="docs/screenshots/captions.png" alt="Ready-to-post YouTube Shorts, Instagram, TikTok and Facebook captions with hashtags"> |
| **Live progress for big runs** | **Edit the transcript with timestamps** |
| <img src="docs/screenshots/progress.png" alt="Progress panel showing extract frames, listen, vision model and save steps"> | <img src="docs/screenshots/transcript-editor.png" alt="Transcript editor with start and end time per line"> |
| **Add a folder or drag & drop** | **Export renamed copies with metadata** |
| <img src="docs/screenshots/add-videos.png" alt="Add videos dialog with a folder picker"> | <img src="docs/screenshots/export.png" alt="Export dialog: category folders, descriptive file names, metadata, Finder tags, caption files"> |

<div align="center"><img src="docs/screenshots/list-dark.png" width="860" alt="List view in dark mode"><br><sub>List view, dark mode. Demo clips: free stock footage from <a href="https://www.pexels.com">Pexels</a>.</sub></div>

---

## 💻 Requirements

| | Minimum | Recommended (what it was built and tested on) |
|---|---|---|
| **Computer** | Mac with **Apple Silicon** (M1 or newer) | M4 Pro |
| **Memory (RAM)** | 8 GB with the small `--small` (2B) model | **16 GB or more** for the default 4B model (tested with 24 GB) |
| **Operating system** | A recent macOS | Tested on macOS 27 |
| **Free disk space** | ~6 GB for the models | +3.1 GB for accurate Bangla speech, +~0.4 MB per analyzed video |
| **Software** | [Homebrew](https://brew.sh) — the setup script installs everything else | |
| **Internet** | Only for the one-time setup (tools + model downloads) | |

What gets installed (all free and open source): **Ollama** (runs the vision model), **whisper.cpp** (speech),
**ffmpeg** (frames & audio), **exiftool** (writes metadata), **uv** (Python 3.12 + packages).
No GPU server, Docker, database server or cloud account is needed: the library is a single SQLite file.

> **Linux:** should work with a manual install (Ollama, ffmpeg, exiftool, whisper.cpp built from source, uv), but it
> is untested; *Show in Finder*, Finder tags and keep-awake are macOS-only. **Windows:** not supported (WSL is untested).
> **Intel Macs:** may work but will be slow.

---

## 🚀 Install

```bash
git clone https://github.com/biplobsec21/local-ai-video-analyzer.git
cd local-ai-video-analyzer
./scripts/setup.sh
./scripts/start.sh
```

`setup.sh` installs the tools with Homebrew, starts Ollama, downloads the AI models (~5 GB) and the Python packages.
It is safe to run again: anything already installed or downloaded is skipped.
`start.sh` starts the app and opens **http://127.0.0.1:8765** in your browser. That's the home page with every tool;
Footage Analyzer itself is at **http://127.0.0.1:8765/footage-analyzer**.

| Setup option | What it does |
|---|---|
| `./scripts/setup.sh --bangla` | Also downloads Whisper **large-v3** (3.1 GB): accurate Bangla and better language detection |
| `./scripts/setup.sh --small` | Uses the lighter **Qwen3-VL 2B** vision model (~45% faster, 8 GB Macs) |

<details>
<summary><b>Manual install (step by step)</b></summary>

```bash
# 1. Tools
brew install ffmpeg exiftool whisper-cpp ollama uv
brew services start ollama

# 2. Vision model (3.3 GB)
ollama pull qwen3-vl:4b-instruct

# Optional: search by meaning in Topic Search and the footage library (622 MB). The second line is needed with the Homebrew Ollama above
ollama pull embeddinggemma
python3 scripts/fix_embeddinggemma.py

# 3. Speech models
mkdir -p data/models
curl -L -o data/models/ggml-large-v3-turbo.bin  https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-turbo.bin   # 1.6 GB
curl -L -o data/models/ggml-silero-v5.1.2.bin   https://huggingface.co/ggml-org/whisper-vad/resolve/main/ggml-silero-v5.1.2.bin     # 0.9 MB
curl -L -o data/models/ggml-large-v3.bin        https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3.bin          # 3.1 GB, optional (Bangla)

# 4. Python packages and start
uv sync
uv run uvicorn app.main:app --host 127.0.0.1 --port 8765
```

</details>

---

## 🖥️ Desktop app (beta)

Prefer a regular Mac app to a browser tab? **[Download Footage Analyzer for Mac](https://github.com/biplobsec21/local-ai-video-analyzer/releases/latest)** (`.dmg`, 19 MB,
Apple silicon): the same app in its own window, with the Python engine packed inside (no Python, `uv` or
Terminal needed). Open the `.dmg`, drag the app to Applications, then right-click it → **Open** the first time
(it isn't notarized by Apple yet).

<img src="docs/screenshots/desktop-library.jpg" width="900" alt="Footage Analyzer Mac app: the video library in its own window">

<table>
<tr>
<td width="50%"><img src="docs/screenshots/desktop-setup.jpg" alt="First-run setup screen: checks the tools and AI models and installs what is missing"></td>
<td width="50%" align="center"><img src="docs/screenshots/desktop-settings.jpg" width="330" alt="Settings window: vision model, frames per video, Ollama address, speech and folders"></td>
</tr>
<tr>
<td align="center"><b>First run:</b> checks and installs the tools and models</td>
<td align="center"><b>Settings (⌘,)</b></td>
</tr>
</table>

- **First run:** a setup screen checks ffmpeg, Ollama, the vision model, whisper.cpp, the speech models and
  ExifTool, and **Set up everything** installs what's missing (Homebrew needed) with progress bars.
- **Settings (⌘,):** vision model, frames per video, speech on/off, where the models and the library live.
- CSV / JSON exports go to `~/Downloads`. Quitting the app stops the engine.

Or build it yourself from [`desktop/`](desktop) (needs Rust, Node.js and `uv`; Apple silicon, macOS 12+):

```bash
cd desktop
npm install
npm run build      # Footage Analyzer.app + .dmg
```

You get `Footage Analyzer.app` and a `.dmg` in `desktop/src-tauri/target/release/bundle/`. No need for the
`.dmg`? `npm run app` builds only the `.app`, and `npm run engine && npm run dev` opens the app straight from
the source (for development). The build is not
notarized: the first time, right-click the app → **Open**. Details: [desktop/README.md](desktop/README.md).

---

## 🧠 AI models

| Model | Size | Used for | Where it comes from |
|---|---|---|---|
| **Qwen3-VL 4B Instruct** (`qwen3-vl:4b-instruct`) | 3.3 GB | Understanding the video frames, writing descriptions, tags and captions | `ollama pull` |
| Qwen3-VL 2B Instruct (optional) | 1.9 GB | Faster, lighter alternative | `ollama pull qwen3-vl:2b-instruct` |
| EmbeddingGemma (optional) | 622 MB | Search by meaning in Topic Search and the footage library | `ollama pull embeddinggemma`, then `python3 scripts/fix_embeddinggemma.py` with a Homebrew Ollama |
| **Whisper large-v3-turbo** | 1.6 GB | Speech-to-text for most languages (fast) | [whisper.cpp models](https://huggingface.co/ggerganov/whisper.cpp) |
| Whisper large-v3 (optional) | 3.1 GB | Bangla speech + reliable language detection | [whisper.cpp models](https://huggingface.co/ggerganov/whisper.cpp) |
| **Silero VAD** | 0.9 MB | Detects voice, so music and silence don't become made-up text | [ggml-org/whisper-vad](https://huggingface.co/ggml-org/whisper-vad) |

**Already have Whisper models** (for example from [AI Caption Studio](https://github.com/biplobsec21/ai-caption-studio))?
Point the app at them instead of downloading again: create a `.env` file with
`WHISPER_MODEL_DIR=/path/to/your/models` (see [`.env.example`](.env.example)).

**Use another vision model:** any Ollama vision model works, e.g. `VISION_MODEL=qwen3-vl:8b-instruct` in `.env`.
Use the [benchmark tool](bench/README.md) to compare them on your own videos.

---

## 📖 How to use it

1. **Add videos**: click **Add videos** → browse to a folder (or a whole drive) → choose how many → **Add**.
   Videos stay where they are; the app only remembers their location. You can also drag & drop files onto the window.
   Tick **Also write captions** to get social captions automatically.
2. **Watch it work**: the progress bar shows each step (*Extract frames → Listen → Vision model → Save tags*),
   how many are done and the time left. **Pause**, **Resume** or **Clear queue** at any time.
3. **Browse & search**: filter by status or category in the sidebar, search tags, descriptions *and transcripts*
   (press <kbd>/</kbd>), sort, switch between grid and list, and page through (30, 60, 120 or 240 per page).
   **Folders** shows progress per folder, and the pills under the search are the folders with nothing left to analyze:
   click one to see its videos, click it again for all of them.
   Below what has your exact words comes footage with a **similar meaning**: *calm sea at evening* finds *ocean at sunset*,
   also when you search in Bangla or Arabic. The count, **Select all** and exporting a search stay with the exact words; tick similar
   ones to include them. It needs the small EmbeddingGemma model; without it, searching by words works as before.
4. **Open a video** for everything about it: player, description, mood, *What's said* (transcript), captions,
   search tags, details, and the frames the model looked at. Use <kbd>←</kbd> <kbd>→</kbd> to move between videos.
5. **Speech**: **Edit** the transcript line by line (start/end time, text, ▶ play from that line, add/delete lines),
   or **Transcribe again**. Edited transcripts are kept when a video is re-analyzed.
6. **Captions**: pick a platform tab and **Copy for Instagram** (caption + hashtags in one click). The title is
   written from the speech when there is speech, otherwise from what is seen. **Rewrite** for a new version.
7. **Export**: **Captions & export →**
   - **Export videos with metadata…**: renamed copies (e.g. `Nature/forest-waterfall-wildflowers-383547.mp4`) with
     title, description and keywords inside the file, Finder tags, and a ready-to-paste caption `.txt`. Originals are never changed.
   - **Download spreadsheet (CSV)** / **JSON**: everything, including captions and transcripts.
8. **Delete**: *Remove from library* (file stays) or *Move file to Trash* (recoverable). To delete many at once,
   tick videos (top-left of a card; <kbd>Shift</kbd>-click for a range), or **Select this page** / **Select all**,
   then **Delete…** in the bar at the bottom. <kbd>Esc</kbd> clears the selection.
   **My categories** (sidebar) are your own groups: press **+**, name one and click the videos to put in it, or tick
   videos anywhere and use **Add to category…**. A video can be in several, its AI category stays as it is, and
   analyzing it again changes nothing here. Deleting one of these categories keeps its videos.
   **Preview**: rest the pointer on a video, in the grid or the list, and it plays there without sound.
   **Favourites**: press the heart on any video you like (or <kbd>F</kbd> while it is open, or **Favourite** for the
   ticked ones). In Reel Generator, choose **Favourites** under Footage: they are used first where they fit what is
   said, also next to other categories and topics; with **Only use this footage** and nothing else chosen, a reel is
   made of favourites alone.
   Trashed a video in Finder instead? It leaves the library by itself within about 30 seconds. (Only when its
   folder is still there: if a whole folder or drive disappears, its videos stay, in case it was renamed or unplugged.)
9. **Discarded**: videos set aside, in two tabs.
   - **Text on screen**: footage with captions, titles, subtitles or a watermark that stays on screen (readable text
     in 2 or more of its frames, or 2 or more lines in one). New videos are checked before the model runs (turn this
     off with **Check new videos for text before analyzing them**). **Check N analyzed videos for text** goes through
     the videos analyzed earlier from the frames already saved: about a minute for 1,500 videos, and it continues
     where it left off if stopped. Open one to see the text that was read. **Move back to library** (one, or a
     selection) puts it back in Analyzed with its analysis, and it is never set aside for text again.
   - **Copies**: copies of a video already in the library, not analyzed. Open one to jump to the original, or
     **Analyze anyway**.

   Discarded videos are left out of exports, captions and Reel Generator's footage suggestions. The text reader is
   a small Swift program (`app/screentext.swift`) built on first use with Apple's Command Line Tools
   (`xcode-select --install` if they are missing). Each result is kept in `library.db`'s `video_text` table: whether
   it has text, the text read, every line per frame with its position, and whether you moved it back, so you can
   query it (`SELECT v.file_name, t.found FROM video_text t JOIN videos v ON v.id=t.video_id WHERE t.has_text=1`).
10. **Downloads**: the videos you saved with [Download Any Content](#download-any-content), one card per download
    with its covers, its site and how far its videos got (analyzed, in line, not analyzed, not added). **Add &
    analyze** puts a whole download in the library and in the queue; open a card to pick single videos (**Add only**
    or **Add & analyze**), filter them, or open one that is already analyzed. In an open download, **▶** on a video
    plays it in a window with its post (title, author, views, likes, comments, caption); ← and → step through the
    list. The **bucket** button on a video (on hover, in the player, or **Add to bucket** for selected videos) sets it
    aside to make a reel of later; **Bucket** at the top shows how many are in it and opens Reel Generator's bulk
    panel on them. Files stay where they were saved. The
    sidebar shows how many downloaded videos aren't in the library yet, and **Add videos → From downloads** does the
    same from the dialog. In the library, a downloaded video shows its site's badge and its post's title, and its
    details have an **Original post** part: author, date, caption, views, likes, comments, sound, hashtags and a link
    to the post. A video already in the library as a copy somewhere else (same fingerprint) is not added twice.

---

## ⚙️ Settings

**In the app.** **Settings**, at the bottom of the sidebar (`/settings`), lists your accounts on YouTube, Facebook,
Instagram and TikTok, one tile each. For YouTube it shows every connected channel with its numbers, the Google account
it signed in with, when that sign-in ends and when it was last synced, and lets you:

- **Add channel**: Google's sign-in opens in your browser; choose the account, then the channel (brand channels are
  under *Choose an account or brand account*). The page shows the channel as soon as you finish.
- **Sync** one channel or **Sync all**, **Sign in again** when a sign-in has ended, **Make main** (the channel
  Platforms opens first) and **Remove** (Google is told to end the app's access; the videos stay on YouTube).
- See, replace or remove the **Google app** (the OAuth client file) every sign-in goes through. Its secret stays in the
  Mac's Keychain and is never shown.

**Facebook** connects your Pages through your own Meta app (made at developers.facebook.com, with Facebook Login and
the permissions `pages_show_list`, `pages_read_engagement` and `pages_manage_posts`):

1. The return address the Facebook card shows (`http://localhost:8765/api/platforms/facebook/callback` for the usual
   port) needs nothing while the Meta app is in Development mode: Meta allows `localhost` addresses by itself then.
   Otherwise add it in the app's **Facebook Login → Settings → Valid OAuth Redirect URIs**.
2. Paste the **App ID** and **App Secret** (App settings → Basic) into the card and press **Save and check**: Facebook
   is asked whether they are right before they are kept, in the Keychain. An app that uses *Facebook Login for
   Business* also takes its configuration ID.
3. Press **Add Pages**. Facebook's login opens in your browser; on **Edit access** tick the Pages to connect. Every Page
   shared there is listed with its picture and followers. Each keeps its own Page token, which doesn't end on a date
   (Facebook ends it if the password changes or the role or app access is removed: the Page then says *Sign in
   again*). **Refresh** reads a Page again; **Remove** forgets it, and removing the last Page also tells Facebook to
   take away the app's access.

Connected Pages show on the Platforms page under **Facebook**, where you post reels to them too. **Write a post** puts
words on the Page, with up to 10 photos or a link, now or at a time (Facebook keeps the time, so the Mac can be off then).
The posts sent from here are listed under **Posts**, where a scheduled one can be canceled. They go to the Page only, not to
its Instagram, and the app never sends one twice by itself: if Facebook's answer gets lost, it says so and waits for you
(`app/platforms/posts.py`, `static/tools/platforms/fbwrite.js`, `tests/test_facebook_posts.py`).
**Post a reel or video** takes wide videos (16:9) too: they go up as a Facebook video, so the reels' 90 seconds and 30 a
day don't apply. They go to the Page only (no Instagram or story), and Facebook lets apps put the AI label on reels only
(`facebook.upload_video`, `tests/test_facebook_videos.py`).

**Instagram** connects through Facebook: the Instagram professional account linked to a Page is found when the Page
is added or refreshed, and the **Instagram** tile lists it with the Page it comes through. To let the app post to it,
add `instagram_basic` and `instagram_content_publish` to your Meta app, and `instagram_manage_insights` for each
post's views (in **Use cases**, add **Manage messaging & content on Instagram** and press **Add** next to each; with
Facebook Login for Business, also tick them in its
configuration's permissions; while the app is in Development, Meta doesn't review them for its admins), then press
**Allow Instagram** and tick the Page and its Instagram account on Facebook's page. The tile shows the steps until
it can post. **Sync with Facebook** syncs the Page's Instagram account too, reading only: each post with its time,
caption, picture, likes and comments, so they show on the Time Sheet, and each one's views (plays on Instagram) once
the sign-in has `instagram_manage_insights`; until then the sync panel says how to add it. Meta's list of posts has
only published ones, so an Instagram post
scheduled in Business Suite shows once it is out. TikTok has a card that says what connecting it will need. The first YouTube set-up, with its step-by-step guide, is on the Platforms page.

**In `.env`.** Copy [`.env.example`](.env.example) to `.env` and change what you need. The most useful ones:

| Setting | Default | What it does |
|---|---|---|
| `VISION_MODEL` | `qwen3-vl:4b-instruct` | Ollama vision model |
| `EMBED_MODEL` | `embeddinggemma` | Ollama model for search by meaning |
| `FRAME_COUNT` / `FRAME_LAYOUT` | `6` / `sheet` | Frames per video; `sheet` tiles them into one image (3× faster) |
| `TRANSCRIBE` | `1` | Listen for speech (`0` = off) |
| `WHISPER_MODEL_DIR` | `data/models` | Where the Whisper models are |
| `WHISPER_MAX_SECONDS` / `WHISPER_SLOW_MAX_SECONDS` | `0` | Seconds of speech to transcribe (`0` = whole video); the SLOW one is for Bangla |
| `SPEECH_TEXT_LANGS` | `en` | Languages whose transcript the vision model reads |
| `MAX_ATTEMPTS` | `3` | Automatic retries per video |
| `KEEP_AWAKE` | `1` | Keep the Mac awake while the queue runs |
| `EXPORT_DIR` | `~/Movies/Footage Analyzer Export` | Default export folder |
| `REEL_EXPORT_DIR` | `~/Movies/Reel Generator` | Reel Generator's first export folder (after that it remembers the last one you chose) |
| `REEL_FFMPEG` | *(found by itself)* | The ffmpeg Reel Generator exports with; it must have the `ass` (libass) filter |

---

## 📊 Performance

Measured on a Mac with an **M4 Pro (24 GB)**:

| Task | Time |
|---|---|
| Analyze one video (Qwen3-VL 4B, 6-frame grid) | **~8.6 s** (≈ 420 videos/hour) |
| Copy of a video already in the library | **~0.2 s** (discarded) |
| Text-on-screen check | **~0.05 s** per video (about 30 s once for macOS to load its text models) |
| Speech: music or silence | < 1 s |
| Speech: English (turbo) | ~5 s per minute of video |
| Speech: Bangla (large-v3) | ~3× the video length |
| Captions for all 4 platforms | ~6 s |
| Import 36,797 videos from a USB drive | 4 s |
| Library views with 36,800 videos | < 25 ms each |
| Export 10 videos with metadata | 1.6 s |

**Why the frame grid matters.** Ollama charges ~1,000 tokens per image regardless of its size, so sending 6 separate
frames was slow. Tiling them into a single grid image changed everything (10 varied test videos):

| Setting | Seconds per video | Correct category |
|---|---|---|
| 4B, 6 separate frames | 24.8 | 5 / 10 |
| 4B, 3 separate frames | 13.7 | 8 / 10 |
| **4B, 6 frames in one grid + improved prompt (default)** | **8.3** | **10 / 10** |
| 2B, 6 frames in one grid + improved prompt | 4.6 | 10 / 10 |

---

## 🔍 How it works

```mermaid
flowchart LR
    A[Video file] --> B[ffmpeg<br/>6 evenly spaced frames<br/>tiled into one grid]
    A --> C[whisper.cpp + Silero VAD<br/>speech → timestamped transcript]
    B --> D[Qwen3-VL via Ollama<br/>JSON schema output]
    C --> D
    D --> E[(SQLite library<br/>category · tags · description)]
    E --> F[Caption writer<br/>title from speech · per-platform captions]
    E --> G[Export<br/>exiftool metadata · Finder tags · CSV/JSON]
```

- **Frames**: ffmpeg grabs 6 frames spread across the video and tiles them into one image.
- **Speech**: a fast Whisper pass with voice detection; if there is speech, the language is confirmed with large-v3,
  then the whole video is transcribed (Bangla with large-v3 in 10-second pieces so long sentences aren't cut off).
- **Vision**: Qwen3-VL gets the grid (and the English transcript) and must answer in a fixed JSON shape, so every
  video in the library has the same fields. Categories come from a fixed list with definitions.
- **Library**: one SQLite file; tags in their own table for fast search. A background queue processes one video
  at a time and survives restarts.
- **Honesty rules**: the model is told not to guess places, brands or people, and not to translate text it can't
  read reliably (e.g. Bangla on screen), because a confident wrong tag is worse than none.

**Tech stack:** Python 3.12 · FastAPI · SQLite · vanilla HTML/CSS/JS (no build step) · Ollama · whisper.cpp · ffmpeg · exiftool.

---

## 🧰 Tools: adding a new one

The app holds several independent tools. Each has its own page and address, and they share only the layout and
the look. The sidebar on the left (collapse it with the button at the bottom or <kbd>⌘</kbd> <kbd>\\</kbd>) and the
home page are both built from one list.

| Address | Page |
|---|---|
| `/` | Home: a card for every tool |
| `/footage-analyzer` | Footage Analyzer |
| `/download` | Download Any Content: Facebook and Instagram reels, TikTok and YouTube videos and Pinterest pins into folders you choose |
| `/reel-generator` | Reel Generator: a narration plus footage from your analyzed library, with animated subtitles, exported as an MP4 |
| `/exported-items` | Exported Items: every finished video on this Mac by folder, with the channels and playlists it is on |
| `/platforms` | Platforms: your YouTube channels (upload, sync, plan) and Facebook Pages (reels, videos and how they do), posting reels to a Page and its Instagram; TikTok coming |
| `/image-generation` | Image Generation library: pictures and YouTube thumbnails made with ComfyUI on this Mac, from a prompt, reference pictures or a style |

```
app/static/
├── shared/                  used by every page
│   ├── theme.css            colors (light and dark), base styles, buttons
│   ├── shell.css            the sidebar, page layout, empty states
│   ├── shell.js             builds the sidebar from the tool list
│   ├── icons.js             icons for the sidebar and home page
│   └── boot.js, html.js     small helpers
├── home/                    the home page
└── tools/
    ├── registry.js          ← THE list of tools
    ├── footage-analyzer/    index.html, app.js, styles.css
    ├── download/            index.html, download.js, download.css
    └── reel-generator/      index.html, reel.js, editor.js, preview.js, common.js, reel.css
```

**To add a tool:**

1. Copy `app/static/tools/download/` to `app/static/tools/<your-id>/` and build the tool there: its own HTML,
   scripts and styles. Keep the `with-rail` body class, `data-tool="<your-id>"` and the empty `<nav id="rail">`, and
   load `/static/shared/theme.css`, `shell.css`, `boot.js` and `shell.js` as that page does.
2. Add one entry to `app/static/tools/registry.js`: `id` (also the folder name and the address), `name`,
   `description` and `icon` (a name from `shared/icons.js`).

That's all. The server opens `/<your-id>` from the folder by itself, and the sidebar and home page pick up the
new entry. A tool that needs its own server endpoints adds them under `/api/<your-id>/...` in `app/`, the way
Download Any Content does in `app/downloader/`.

### Topic Search

Type a topic and get the best of everything there is for it: talks, quotes and hooks from Scholars, footage, downloaded
videos, and the reels and channel videos made already.

- **Type it any way you like.** *sabe e kdr*, *shob e qodor*, *শবে কদর* and *ليلة القدر* are all Laylat al-Qadr. It knows 146
  topics by their English, Arabic, Bangla and Urdu names and recognises other spellings by their sound. The page shows what
  it understood; **×** takes a wrong topic off.
- **Sentences.** When the words say too little (*feeling far from God*), the local AI picks the closest topics from the same
  list. Those are dashed, count as a good match at best, and arrive a few seconds after the first results (later when the AI is
  busy with a talk).
- **By meaning.** A sentence also finds what says the same in other words or another language: *i keep doing the same sin*
  finds the quote *I keep falling in the same sin*, and a Bangla sentence finds English talks. It needs the small
  EmbeddingGemma model; without it, searching by words works as before.
- **Best match** comes first, with the reason (in the title, said 8 times…) and the sentence where it is said. Click that
  sentence to play the video from there.
- **By scholar:** choose one next to the search box, or write the name (*dajjal by zakir naik*). Only talks, quotes and hooks
  have a scholar.
- **Browse** topics by group, with how many talks have each one in the title, summary or key points. **Coming up** shows the
  next Friday and Islamic dates, worked out with the Umm al-Qura calendar; the moon can move them by a day.
- **Coming up** also shows how ready each date is: 8 good videos that weren't used yet is *Ready*. **Plan the whole year**
  shows every date.
- **Trending on YouTube** shows the topics in one channel's **Trends** section (Platforms), the ones that get the most
  views first, and how many unused videos you have for each; click one to see them. Choose the channel and the country
  its viewers are in: each channel keeps its own, here and in Platforms. Both pages share one list, kept for 6 hours,
  so YouTube isn't asked twice. Only the titles and hashtags of the Shorts are read, so a Short that names no topic is
  listed under them.
- **Make reel** opens a talk, quote or download in the reel maker. **Used** marks what was made into a reel or uploaded
  already; mark something yourself in its window when the app can't know. **Not used yet** hides all of those.
- **Filters:** hooks only, length, language; newest or most viewed first.
- **Collections:** **Save** puts a result in a list, such as *Ramadan 2027*. From there, all its videos can go to the Reel
  Generator's bucket at once. Deleting a collection never deletes videos.
- **Listen to the downloads:** downloads are found by their title and description only, until **Start listening** lets this
  Mac transcribe them. It does 15-second to 3-minute videos first, takes turns with the other AI jobs, pauses when the drive
  is gone, and then also takes new downloads until you pause it.
- **File numbers** work too. Names and numbers that aren't a topic are searched as words.

The other tools' databases are only read. Marks, collections, what is heard in the downloads, and the numbers for search by
meaning are in its own `data/topics.db`. It keeps everything in memory, and reads a database again when it has changed, so new talks and
downloads are found at once. A talk that isn't analyzed yet is found by its title only.

To add a topic or another spelling, add it to a line in `app/topics/dictionary.py`. The rest is in `understand` (words to
topics), `think` (the AI), `meaning`, `index`, `search` (ranking), `trends`, `used`, `listen`, `store` and `app/static/tools/topics/`.

### Scholars

Talks by scholars, kept apart from the footage and analyzed by **what is said**. They have their own database
(`data/scholars.db`), so they never show in All videos, its counts or categories, and never end up behind a reel's
narration.

- **Add talks** from your download lists or from a folder. Nothing is copied. The scholar's name comes from the account
  that posted the list and is yours to correct; it is never guessed from a face. Videos already in the footage library are
  left there: select them in Footage Analyzer and choose **Move to Scholars…** (they lose their tags, hearts and captions).
- **Choose videos** on a download list shows its videos with their covers, to add only some of them: search the titles or file numbers,
  pick an account, play one to check who speaks, and tick the ones you want. After adding, the list stays open so the
  next speaker's videos can be chosen under another name. A tick on the list itself still adds all of it.
- **Listening:** the whole talk is transcribed, however long. Whisper often takes accented English for Urdu or Arabic, so a
  sample is tried as English first, and a transcript that repeats itself is made again in the next likely language.
- **Reading:** the local text model files the talk under one of 20 topics and writes a title, a short summary and key points,
  always in English. A long talk is read in parts. Quotes are **never written by the model**: it only picks sentence numbers,
  and the words and times are copied from the transcript.
- **Finding:** filter by scholar, topic, language or length, or search what was said or a file's number. Clicking a quote plays the video from
  that moment. **Save** keeps a quote under Saved, also when the talk is analyzed again.
- **Hooks:** up to four moments of each talk that could open a reel (a question, a warning, a surprising claim…), under
  **Hooks** and in the talk. Like quotes they are copied from the transcript, then timed word by word so a cut doesn't clip
  one. Talks analyzed before this existed get theirs first, without being analyzed again.
- **Make reel** (on a hook or a quote) puts a new video together that **opens with the hook**, followed by the whole talk, or
  by a part of it when the talk is over 3 minutes. Adjust the times, **Preview** it, and choose whether the hook is heard
  again in its own place. The result is a draft in the Reel Generator that keeps its own video: add to it and export it
  there. The talk's file is never changed. Check that a hook means the same on its own as it does in the talk.
- The queue takes turns with the footage queue and the Reel Generator, follows the same **Heat & pace** settings, and pauses
  itself when the drive or Ollama is gone.

Transcripts can get names, Arabic, verses and hadith wrong. Listen to a quote before posting it.

The code is in `app/scholars/` (`store`, `worker`, `insight`, `hooks`, `reel`, `routes`) and `app/static/tools/scholars/`.

### Download Any Content

Downloads **Facebook reels**, **Instagram reels**, **TikTok videos**, **YouTube videos and Shorts** and **Pinterest
pins** (videos and images), from the Chrome extension's JSON file or from links you paste.
The page tells which site a file or link is from by itself.

1. **Add content**: paste one link or many, one per line, into the box (it names the site and counts the links as
   you paste, and flags lines it doesn't recognise), or drop the extension's JSON file anywhere on the page (or click
   **Extension file…**). It shows the page or account, how many videos it lists and how many are already saved.
   Links come from one site at a time: Facebook reel, video, watch, share and fb.watch links; Instagram reel, post and share links;
   TikTok video links and short links (vt.tiktok.com, vm.tiktok.com); YouTube video, Shorts and youtu.be links
   (playlist links are left out); Pinterest pin links (pinterest.com and its country sites, pin.it). A Pinterest file
   from the extension has no board in it, so its list and default folder are named after the file. Pinterest may show pins only to people who are logged
   in, which this app isn't: select them with the **PinURL Grabber** extension 1.2 or later, whose file holds each
   pin's video or image address (no login or cookies), so the pin's page isn't opened. For an older
   file with links only, **Load old list…** in the extension (1.3) opens its pins one by one in your Chrome and makes
   a new file. Pasted links get their own remembered folder name per site.
2. **Choose where**: a saved location or **Choose folder…** (type or paste a path, or click through folders and
   drives), an optional **location name** shown instead of the path, and the **folder name** made inside it. The
   folder name defaults to the page or account id and is remembered for it, so the next file from the same page
   lands in the same folder.
3. **Download.** Videos download one at a time, as `[video id].mp4`: Facebook in HD (SD if there's no HD), TikTok in
   the sharpest version it has (often 1080p, HEVC with AAC sound; some videos only go up to 720p), Instagram as the
   ready-made MP4 with sound (usually 720p, H.264; Instagram's 1080p comes only as separate VP9 video and audio,
   which QuickTime and most editors don't play, so it isn't used), YouTube in the best H.264 quality (up to 1080p)
   with the sound joined in by ffmpeg. A Pinterest pin is saved as what it is: a video pin as `[pin id].mp4` (720p
   where Pinterest has it, or its stream turned into an MP4 by ffmpeg), an image pin as the full-size original,
   `[pin id].jpg` (or .png, .gif, .webp). A bar at the top
   shows what is downloading, with pause and resume. Each list has one main button for what it needs next (**Choose
   folder & start**, **Stop** or **Retry failed**) and a **⋯** menu with **Show in Finder**, **Copy folder path**,
   **Fill in** and **Remove** (forgets the list, keeps the files). Click a list to see every post as a thumbnail grid
   or a table, filtered by status; click a post for a side panel with everything stored about it (counts, author,
   files, tags and how the counts changed between reads). Search with `/`: a list by its name, or one video
  of any list by its number or file name (`1628040185583066` or `[1628040185583066].mp4`). Filter the lists by site.

**What to save.** Before starting, tick any of **Video**, **Sound** and **Thumbnail** (remembered for next time):

```
<folder>/[id].mp4               the video (an image pin: [id].jpg …)
<folder>/audio/[id].m4a         the sound (AAC, taken out of the video without re-encoding; YouTube's own sound track)
<folder>/thumbnails/[id].jpg    the site's thumbnail or cover (a frame of the video if the site has none)
```

Sound only is fine: the video is downloaded to a hidden file, its sound taken out, and the video deleted. Footage
Analyzer's scan only picks up video files and skips the `audio` and `thumbnails` folders' files, so they don't show up
in the library as videos. **Fill in** on a finished list reads every post's details again (a new snapshot of the
counts is kept) and saves the sound or thumbnails you tick now, without downloading saved videos again.

Every saved file is recorded in `downloads.db` (next to the library), so a video that is already saved anywhere is
skipped, as is a file already in the folder. If the folder's drive isn't connected, the queue pauses until you
resume. No login is used, so only public videos download. The login cookies in the Facebook and Instagram
extensions' files (Instagram's includes the session itself) are ignored and never stored or sent. TikTok hands every visitor short-lived cookies with a video's page and only serves the
file to that visitor; those are used for that one download and never stored.

YouTube is downloaded with [yt-dlp](https://github.com/yt-dlp/yt-dlp), which needs a JavaScript runtime to read
YouTube's video addresses: **Node 22 or newer** or **Deno** (`brew install node` or `brew install deno`). The app finds
it in the usual places (Homebrew, nvm, Herd). Without one, some YouTube videos fail or come in lower quality. Keep
yt-dlp current (`uv lock --upgrade-package yt-dlp`), since YouTube changes often.

#### The downloads database

`downloads.db` keeps everything the sites say about each post, so it can be joined with Footage Analyzer's
`library.db` later. Facebook doesn't show view counts to logged-out visitors (they come from the extension's file);
the rest of what each site shows publicly is stored.

| Table | One row per | Main columns |
| --- | --- | --- |
| `sources` | page, account or pasted-links group | platform, slug, name, url, followers, folder_alias, location |
| `batches` | imported file or paste | source_id, folder, want_video, want_audio, want_thumbnail, started_at, finished_at |
| `items` | post in a batch | batch_id, media_ref → media, status, views (as the extension saw them), file_path, note, error |
| `authors` | account that posted | platform, author_key (the site's id), username, name, url, avatar_url, verified, followers, following, likes_total, posts_count, bio, raw_json |
| `media` | post on a site (shared by every batch it's in) | platform, media_id, author_id → authors, kind (video/image), product (reel, short, pin …), title, description, language, published_at, duration_ms, width, height, view/like/comment/share/save counts, music_id/title/artist/original, location, category, link_url, thumbnail_url, meta_json (all of the above and the rest, e.g. TikTok repost count, Pinterest board), raw_json (the site's own data, without file addresses), details_at |
| `media_tags` | hashtag, keyword, mention, tagged person or category | media_ref, kind, tag |
| `media_stats` | time the counts were seen | media_ref, captured_at, origin (page or export), view/like/comment/share/save counts, views_text |
| `files` | saved file | media_ref, item_id, kind (video, audio, thumbnail, image), path, file_name, folder, ext, size_bytes, **fingerprint**, width, height, duration_ms, fps, video_codec, audio_codec, bitrate, sample_rate, channels, quality |
| `v_downloads` (view) | saved video or image | the file with its post, author, source and batch in one row |

`files.fingerprint` is worked out the same way as Footage Analyzer's `videos.fingerprint` (size plus the start,
middle and end of the file), so a downloaded video is found in the library even after it is moved or renamed:

```sql
ATTACH 'data/downloads.db' AS dl;
SELECT v.id, v.file_path, m.platform, m.media_id, m.title, a.username, m.view_count, m.published_at
FROM videos v
JOIN dl.files f ON f.fingerprint = v.fingerprint AND f.kind = 'video'
JOIN dl.media m ON m.id = f.media_ref
LEFT JOIN dl.authors a ON a.id = m.author_id;
```

(`files.path = videos.file_path` works too while files stay where they were saved.) Footage Analyzer's
**Downloads** page uses exactly this link (path first, then fingerprint), in `app/from_downloads.py`. Lists saved before this
version get their posts and files added on the next start; **Fill in** adds the details and fingerprints.

Each site is one module in `app/downloader/` (`facebook.py`, `instagram.py`, `tiktok.py`, `youtube.py`, `pinterest.py`)
listed in `platforms.py`, which says what
a module provides. Adding a site is a new module plus one line there.


### Reel Generator

Turns a narration into a reel: it transcribes the narration, suggests footage from the videos you already analyzed
in Footage Analyzer, and puts both in an editor with animated subtitles. You check it, change what you like, and
export an MP4. Everything runs on this Mac, with the same speech and AI models as Footage Analyzer.

**1. Add narrations.** Drop audio or video files on the page (MP3, M4A, WAV, AAC, FLAC, OGG, MP4, MOV…) or press
**Choose files…**. Each file becomes its own reel; only its sound is used. Other files are skipped with a message.

**From a scholar.** The pills above the list are the people in [Scholars](#scholars), with how many analyzed talks each has.
Click one, or several, and their talks take the place of the reels, each with **Generate reel**; or tick some and make them
together. Talks that are a reel already are left out: they are under **Reels made**. Search looks through what is said, and
topic, length and order narrow it down. **Each reel** says how they are made (remembered):

- **Best part** opens with the strongest hook of the talk, then plays the talk, or the part around the hook when it would
  be longer than 3 minutes with it. **Whole talk** plays it from start to end.
- **Scholar's video** keeps the talk's own picture; **Library footage** uses only the voice.
- **Subtitles** are off for the scholar's video, as many of these have words on them already, and on for footage.

The queue cuts the video before it transcribes it; the talk's file is only read. Check that the opening line means the same
on its own as it does in the talk. Reels made from files cut elsewhere count as a scholar's when the file name starts with
the name. The code is `app/scholars/reel.py`, `static/tools/reel-generator/talks.js` and `tests/test_scholar_reels.py`.

**Many at once: Select in bulk….** Opens a panel from the right. On the left are the lists from Download Any
Content (Facebook, Instagram, TikTok, YouTube…) and **Choose a folder**, which browses any folder or drive on this
Mac. Click videos to select them, Shift-click for a range, ⌘A for all shown; you can mix several lists and
folders. Videos that already became a reel are marked **Reel made** and can be hidden. Name the batch and press
**Generate N drafts** (or ⌘Return): every video becomes its own draft reel, transcribed and matched with footage
one after the other in the background. The batch appears above your reels with its progress; click it to show
only its reels, then **Open** any of them to edit. The narration is hard-linked into the reel's folder when it is
on the same drive (no extra space), otherwise copied; the original file is never changed.

**Keep each video as it is** (in the same panel, remembered) makes reels that use the video itself instead of
library footage: each one is transcribed (for its subtitles and SEO) but nothing is matched, and its timeline is
one clip, **Original video**, playing in step with its own sound. Edit it like any reel: split it, move a cut,
remove a part, put a library clip over a part with **Use**, add subtitles, **Text & shapes** and your watermark, and
export. The look chosen below applies to it too (a dark overlay darkens your video; pick **Classic bottom** or set
**Dark overlay** to off to keep it as it is), and words already written on the video stay under the subtitles. A file
with only sound has no picture to keep, so footage is matched for it. In the editor, **Match library footage
instead** switches a reel to library footage, and **Use the original video** switches any reel made from a video
back. The reel list marks these reels **Original video**.

**Groups** (in the same panel) put the drafts in one or more groups of your own: type a name and press Return, or
click one you already have. On the reel list, the group menu above the reels has each group with how many reels it
has; choose one to see only its reels. Each reel shows its groups: **Add to a group** in its **⋯** menu puts it in another
(Return; several at once with commas), **×** on a group takes it out, and clicking a group's name shows that group. A group no reel is in any more disappears.

**Which channel has which reel.** Every reel shows a tag for each YouTube channel, Facebook Page and Instagram account it
is on, with its state (public, scheduled for a day, private, waiting, failed); click a tag to open the video. ×2 means it is on that channel twice. Above the
list, each channel says how many of your reels it has. Click one to see them, then **Not on it yet** for the reels it is
still missing: **Upload** then opens Platforms on that channel. **Not uploaded yet** shows what is on no channel at all.
It is what Platforms knows, as of each channel's last sync; a video deleted there loses its tag.

**Finding a reel.** The search (press `/`) looks at names, groups, file names and what a reel is called on the channels. Status,
group and order are next to it and all apply together, and **Write SEO** then writes only for the reels shown. A reel
named after a downloaded file shows its video's title instead, with its own name behind it.

**Look** (in the same panel) sets how every draft looks, with a live preview on the first selected video's cover:
**Your default** (the look saved with **Use these settings for new reels**), **Centered on dark** (large subtitles in
the middle over footage darkened by a 55% black layer), **Boxed words** or **Classic bottom**. Then fine-tune the
**Dark overlay** (0–90%), **Show the transcript on the video** (untick it for no subtitles: the transcript is still
made, for SEO and the editor), **Subtitle position**, **Text size** (M, L, XL) and **Words at once**. The choice is
remembered for the next batch, and any draft can still be changed in the editor, where **Dark overlay on the
footage** is under **Look → Make the text stand out**.

**Channel name** (in the Look part) is a watermark: type your handle, for example `@yourchannel`, and every draft
shows it as small white text (3% of the frame's short side) at 15% opacity, 3% from the right edge at mid-height, for
the whole video. It is saved in **Your default** as soon as you leave the box, so reels you add one at a time get
it too. Leave it empty for no watermark.

**Footage** (in the same panel) is the drafts' footage focus. Footage is normally matched to what is said; choose
**Favourites**, **My categories**, library **Categories** (nature, religion…) and **Topics** (words found in your footage's subcategories, like waterfall,
mosque, flower, or type your own) and suggestions favour videos in any of them, while other good matches still show
up. With **Only use this footage**, nothing else is suggested. Each reel keeps its focus (settings `footage`); change
it in the editor under **Footage → Footage focus**, then **Suggest again with this focus**: every segment is
re-scored with the AI's keywords it already has (a second or two, no model call), and clips you picked stay.
**Regenerate with this focus** (after a confirmation) starts the footage over: the AI reads the transcript again and
a fresh footage timeline is made with the focus, replacing clips you picked, trimmed or split by hand. Text,
subtitles and the look stay.

**Bucket** (top of the same panel) holds the videos you set aside in Footage Analyzer → Downloads. Select them like
any list; with **Take them out of the bucket once drafted** on (the default), the ones that became drafts leave the
bucket. The bucket is the `bucket` table in `reels.db` (version 4; `reels.db.bak-v3` is the copy made before it).

**2. Transcription.** Each narration is transcribed in full (`WHISPER_MAX_SECONDS` doesn't apply here) with the
time of every word: large-v3-turbo for most languages, the slower large-v3 for Bangla. Reels are worked on one at
a time, in the order they were added. A file with no speech (music only) is marked **No speech found**: you can
still open it, pick footage and write the subtitles yourself.

**3. Footage suggestions.** The AI model reads the narration and gives it an overall **tone**, and each sentence
a **mood** (calm, hopeful, heavy, awe, devotional, urgent, joyful, reflective or tender), English keywords for
what the sentence could show, and a category, whatever the language of the narration. It is told what your
library has most, by category, so it asks for footage that exists. The app then ranks your analyzed videos by their
tags, objects, category, scene and description (videos whose file is missing are left out), keeps the best 12 per
sentence and puts one on the timeline, not repeating a clip in the reel while others fit.

- **Footage follows the tone.** Every analyzed video has 2-4 atmosphere words from the vision model (peaceful,
  dramatic, misty, majestic, cozy…). A clip whose atmosphere fits the sentence's mood scores higher, and one that
  works against it lower (playful flowers under a line about hardship). Scenery that carries the mood counts too
  (rain, fog or night for *heavy*; sunrise or light through clouds for *hopeful*; mountains or stars for *awe*),
  and so does the time of day. A clip that fits the whole narration's tone gets a smaller bonus, which keeps the
  reel together.
- **When nothing matches the keywords** (a line about feeling broken shows nothing a library has), clips of the
  right mood fill in. Without a mood such a line used to get no suggestion at all.
- **A prayer keeps its tone.** The AI is told that a dua or a single thought keeps one mood, and a sentence of
  fewer than four words takes the narration's tone, so short lines don't jump from mood to mood.
- **What the sentence names comes first.** A mosque named in the line outranks any mood match.
- In the footage panel the sentence's mood is the first chip, and each suggestion says why it is there
  ("mosque, devotional mood"). Reels made before this have no moods and rank as before: **Refresh all** asks the
  AI again. To keep a reel to some kinds of footage (nature and religion only, say), use **Footage focus**.
  The mood and tone are kept with each sentence (`segments.mood`, `segments.tone`, `reels.db` version 7;
  `reels.db.bak-v6` is the copy made before it). Footage with text over the picture is never suggested:
videos set aside for text, and any video with one clearly readable line (4 or more letters or digits) in one of its
frames, even if you moved it back to the library. These show a **Text** badge in the footage panel; you can still
put one on the timeline yourself. Reels made before keep their clips; **Suggest again** replaces them. If Ollama isn't running, the reel shows
*Waiting for the AI model* and tries again by itself.

**4. Edit.** Press **Open** on a reel.

- **Preview**: the narration and your background audio play; footage is always silent. <kbd>Space</kbd> plays and pauses, <kbd>←</kbd>
  <kbd>→</kbd> step a second (with <kbd>⇧</kbd>, five seconds).
- **Timeline**: the narration's waveform, the background audio, the text and shapes, the footage clips and the subtitle sentences. Click to jump there; drag
  the white line between two clips to move the cut; drag a clip sideways to choose which part of its video plays.
  <kbd>S</kbd> splits the clip at the playhead, <kbd>Delete</kbd> removes it (the clip before fills the gap). The
  **Zoom** slider widens the timeline.
- **Footage** tab: the selected clip (where it plays from, **Split**, **◀ Move** and **Move ▶**, **Remove**), the
  suggestions for its sentence (**Use** puts one in that clip, **Add** inserts it at the playhead), **Refresh**
  (this sentence) and **Refresh all**, and a search of the whole library with a category filter (exact words first, then a similar meaning). Hover a thumbnail
  to preview it.
  Clips you chose yourself have a dot and are kept when you refresh. A clip shorter than its time on screen is
  slowed down to 60% at most, and looped after that; the timeline says which.
- **Transcript** tab: correct the text (word timings are kept while the number of words stays the same, and spread
  evenly over the sentence otherwise), change start and end times, split a sentence at the cursor, merge it with
  the next, delete it, or **Add text at playhead**. **Transcribe again** asks first if you corrected anything.
  **SRT**, **Word SRT** and **TXT** download the transcript with your corrections.
- **Text & shapes** tab: **Add text**, **Add rectangle**, **Add image** and **Add blur** put a layer over the video;
  drag it on the preview to move it, pull its handles to resize it, and set when it shows (each layer is also a bar on
  the timeline's **Text & shapes** track: drag it or its ends). **Add image** takes a PNG (its transparent parts stay
  transparent), JPEG or WebP up to 20 MB, kept in the reel's folder (`overlays/`); it keeps its shape when resized from
  a corner or when you type its width, shows for the whole reel at first, and has its opacity and a fade.
  **Replace image** swaps the picture and keeps its place. **Layers** lists them with the front one on top: drag a row
  up or down (or use ↑ ↓, **To front**, **To back**) to put a layer in front of or behind another; a new layer comes in
  front. The export stacks them in the same order. Subtitles and your watermark always stay in front of every layer. A **blur** hides part of the footage,
  such as another channel's name, a logo or a face: drag the box over it, fit it with the handles (or type its
  Left, Top, Width and Height), and set **Blur strength**. It covers the whole reel unless you change **When it
  shows**. The preview blurs live; the export blurs that area of the video before the subtitles, text and watermark
  go on top, so they stay sharp. A clip whose picture ends a moment before its time is up now holds its last
  frame, so the picture always runs to the end of the sound.
- **Audio** tab: **Add background audio** (or **+** on the timeline's **Audio** lane) puts music, nature sounds or any
  other file under the narration: MP3, M4A, WAV, AAC, FLAC, OGG, Opus, or a video for its sound, up to 200 MB and 8 per
  reel. It starts at 20% volume under the whole reel and starts over when the file is shorter. Drag its bar to move it
  and the bar's ends to trim it; set **Volume**, **Fade in**, **Fade out**, whether it starts over, and how far into
  the file it begins. <kbd>Delete</kbd> removes the selected one. The preview plays it in step, and the export mixes it
  under the narration, which keeps its loudness. Files are kept as M4A in the reel's folder (`audio/`).
- **Look** tab: size (vertical 9:16, square 1:1, landscape 16:9), **Fill (crop)** or **Fit + blur** (the whole
  clip over a blurred copy of itself), colour look (None, Warm, Cool, Vivid, Black and white), **Gentle zoom**,
  **Cut** or **Crossfade** between clips, and the subtitles (**Show the transcript on the video** turns them off in the preview and the export): font (*Automatic* uses Kohinoor Bangla for Bangla and
  Geeza Pro for Arabic, Urdu and Persian), text colour, spoken-word colour, position, size, distance from the edge,
  outline, words at once and the pop of the spoken word. **Watermark**: the channel name, its opacity (5–60%) and
  size (1.5–6% of the short side), drawn at the right middle of every frame, over text and shapes and under the
  subtitles; the preview shows it as you type. A reel made before the watermark (or with the box left empty) has
  none: **Use @yourchannel** adds the one from your default. **Use these settings for new reels** makes them the
  starting point for reels you add later.
- Changes save by themselves; <kbd>⌘</kbd> <kbd>Z</kbd> and <kbd>⇧</kbd> <kbd>⌘</kbd> <kbd>Z</kbd> undo and redo.
  While footage suggestions are being made, editing waits. If the reel was changed somewhere else (another tab), a
  notice asks you to reload instead of overwriting it. On a narrow window or a phone the preview, timeline and
  panels are stacked.

**5. Export.** Press **Export** in the editor or on the list, check the name (a reel made from a download gets the
download's number at the end, as in `Trust Allah [1066227280538925593]`, so the file can always be traced back to its
reel) and pick a folder (the first time
`~/Movies/Reel Generator`; after that the last folder you used). You get an MP4 (H.264 video, AAC audio, 30 fps,
1080×1920, 1080×1080 or 1920×1080) whose sound is the narration and your background audio, with the subtitles burned in exactly as the
preview shows them. A name that exists already gets ` (2)`. The list and the editor show the progress and the time
left, **Cancel** stops it and deletes the unfinished file, and several exports wait in line. When it's done,
**Show in Finder** opens the folder. Before starting, the app checks that every clip's file is still there and names
the ones that aren't.

**6. YouTube SEO.** Press **SEO** in the editor. A panel slides in from the right with a title, description, tags
and hashtags written from what is said in the reel (the transcript, with your corrections):

1. **Plan.** The AI model on this Mac reads the transcript and works out the topic, why people would watch
   (learn, how-to, inspiration, reminder, story, news, entertainment), who it is for, the vibe, the main phrase people
   search, related phrases, the names in it (people, places, prayers) and the questions it answers. Library footage is
   not described to it: that is stock video under the narration, and its labels ("mosque", "storm") used to
   end up as tags. A named thing that is in none of what it is given is left out, and so is a related phrase that
   brings in another occasion (a word of the plan counts as the video's subject only when it is given, is in the main
   phrase or comes up in two of the plan's phrases). Two more things say what the video is about, because a narration
   doesn't always name its subject:
   - **What is this video about?** An optional note at the side of the panel ("the meaning of 5 Arabic words from Surah
     Al-Fatihah we say in every salah"). It saves by itself with the reel and is used the next time the SEO is written,
     also for many reels at once.
   - **The text on screen**, when the reel keeps its own video. A frame every 2 seconds is read with macOS's text
     recognition, Latin and Arabic, in about 4 seconds, and kept until the video changes. The panel lists what was read.
     A reference like "Al-Fatihah 1:2" is understood as a verse. The AI that writes the description doesn't get the
     Arabic lines, so a letter read wrong can't end up in a quoted verse.
2. **Research.** With **Look up what people search on YouTube and Google** on, it asks YouTube's and Google's public
   search suggestions what people type for those phrases right now and ranks them by how often they come up and how
   close they are to what is said. Only short search phrases leave the Mac, never the transcript. Turn it off to work
   offline. Click a search to add it as a tag. A long phrase nobody types has no suggestions, so it is tried again
   with its first three, then two, words. Then the **main phrase is settled**: when a real search says the same
   thing as the AI's guess (three quarters of the words in common: "trust allah everything" → "trust allah for
   everything") the real one becomes the main phrase, and the panel marks it *a real search*. If nothing matches,
   it stays *the AI's guess* and the best real search that fits is given to the writer and shown to you.
3. **Write.** Three titles (headline case, the main phrase within the first 40 characters, 70 characters or fewer),
   a description whose first line answers the viewer's question (what search results and AI answers show), then the
   key points and a closing line, 8-15 tags within YouTube's 500 characters, and 3-5 hashtags of one to three words
   (a hashtag is a topic page: a whole sentence joined together leads to an empty one). The title used is the option
   that best meets the rules (main phrase early, 20-70 characters, a real search in it, no hype words, not another
   reel's title), not the one written first. One-word tags stay only when the word is in the main phrase or a
   real search. YouTube says tags matter little and mostly help with other spellings, so those come first.
   - **Arabic, Urdu, Bangla and Hindi narrations are quoted, not retold.** When the description is in the
     narration's own language and the narration is 900 characters or less, the description is the AI's first line,
     then the narration exactly as transcribed, then the AI's closing question. The small model makes spelling
     mistakes when it types these scripts again (in tests "تشرح صدورنا" came out as "تشرف صدورنا"), and a dua must not
     be misquoted. Vowel marks the AI adds are removed (the transcript has none, and nobody searches with them).
     Correct the transcript and write the SEO again to correct the quote. Asking for something in the box above the
     description ("shorter") turns this off for that rewrite.
   - **Other reels' titles.** The AI is shown the titles your other reels already have on the same subject and told
     not to repeat one.
   - **One repair.** After writing, the result is checked like the checklist does. If the title lacks the main
     phrase or is too long or repeated, or the description's first line or length fails, that part is written once
     more with exactly that asked for, and kept only if it then passes. Nothing extra runs when the first result is
     fine.
   - **Chapters.** A reel of 30 seconds or more gets 3-6 chapter timestamps at the end of the description, following
     YouTube's rules (the first at 0:00, at least 3, each 10 seconds or longer). The times come from the transcript:
     a chapter starts with a sentence when one starts close to the even spot. The AI names each chapter from what is
     said in it. A name about another part of the video is asked again, then replaced by the part's own opening words.
     A name in English under an Arabic description is asked again, and no chapters are written if it
     stays that way. Shorter reels get none. YouTube doesn't say it shows chapters on Shorts, so on a vertical reel
     under 3 minutes they may not appear.
   - **One message.** The main search phrase is in the title, the first line of the description and the first
     tag; the hashtags repeat the main phrase and the strongest tags. A tag is kept only when its words come from
     the narration, the plan, the title or the description (a language or format word like "english" or "meaning"
     may be added), so a real search about another prayer, month or person ("isha prayer dua" for a Fajr dua) is
     left out, and so is a year the narration doesn't say. Rewriting one part shows the AI the others, so it stays
     consistent with them.
4. **Check.** A checklist scores it: title length, the main phrase early in the title, whether the title differs
   from your other reels', whether the main phrase is a search people really type, a first line that answers,
   description length, tags, hashtags, whether a real search phrase is used, the chapters (YouTube's rules, also
   after you edit them), whether each chapter is named after what is said at its time, whether title, description and
   tags share the main phrase, whether every tag is about the video, whether a tag names a language the video isn't in
   ("prayer meaning in urdu" for an English reel), whether the hashtags repeat its main words, and whether it is free of
   filler. The score counts what matters more: a main phrase nobody searches takes more than half of the 100 points,
   however tidy the rest is, and the panel then says the result is weak.
   - **No SEO slop.** The AI is told to write plainly, with something specific from the narration in every
     sentence, and no hype or filler: no "perfect for…", "journey", "unlock", "powerful", "life-changing", "in this
     video", emojis, or generic calls like "like and subscribe". The description ends with one specific question
     viewers can answer in a comment. What still slips through is removed: emojis, short sentences that are only
     filler, sentences said twice, a line that is only a list of keywords, and a long line that repeats the
     lines above it. A title without hype words is put first. A check names any filler left
     (also after your edits) and warns when the main phrase is repeated more than 3 times.

Not happy with a part? Type what you want in the box above it (*shorter*, *more emotional*, *add a hadith
reference*…) and press **New titles**, **Rewrite** or **New tags**: only that part is written again. Earlier titles
stay under **Other options**, and the description each rewrite replaces stays under **Earlier descriptions** (the last
5), to use again in one click. Everything can be edited by hand and saves by itself; **Copy** and **Copy all** put it
on the clipboard with the hashtags at the end of the description. **Write in** chooses the language (the narration's
by default). **Write everything again** plans and researches again and replaces your edits.

**When the SEO rules improve.** Each result is saved with the version of the rules it was written with
(`store.SEO_RULES`). After a fix that makes earlier results worth writing again, those reels show **SEO ↻** instead
of **SEO ✓** on the list, their checklist opens with *Written before the latest SEO fixes*, and **Write SEO for all
reels…** offers to write them again in one go. SEO you edited by hand is never replaced unless you tick the box for
it.

**Keeping the SEO right** (for whoever changes `app/reelgen/seo.py`). Two checks guard what the audit in
[docs/seo-audit.md](docs/seo-audit.md) found:

```bash
uv run python -m unittest discover -s tests    # about 15 seconds, no model and no network
```

```bash
uv run python -m bench.seo_check               # the real model on six sample narrations, about 2 minutes
```

- The tests pin each fault with the bad answer the model really gave: footage words as tags, a main phrase nobody
  searches, another month or prayer than the one said, a misspelled Arabic quote, a whole sentence as a hashtag.
- `bench.seo_check` writes SEO for sample narrations in English, Arabic and Urdu and lists every fault in the result.
  Run it after changing a prompt, and before switching models: `--model qwen3:8b` tries another installed model,
  `--runs 3` repeats each narration (the model varies from run to run). The report goes to
  `bench/results/seo-check.md`. Nothing is saved to your library.
- A month, a prayer, a weekday or a feast (Ramadan, Fajr, Friday, Eid…, in any spelling or script) counts as the
  video's subject only when the narration says it, however often the AI's plan repeats it. So does a word that
  makes a phrase a search for something else: "good days lyrics" is a song, not a reminder about good days.
- A hashtag is never made from a search with an add-on ("good days video", "dua in english"). When every title
  option is over 70 characters a shorter one is made from the best (its part before the colon, or its whole words).
  A sentence of the description that only repeats the ones above it is removed.
- A chapter name or a thumbnail text the AI types in Arabic, Urdu, Bangla or Hindi is kept only when every word of it
  is in the narration; otherwise the narration's own words are used.
- Raise `SEO_RULES` in `app/reelgen/store.py` when a fix makes earlier results worth writing again.

**SEO for many reels at once.** On the reel list, **Write SEO for all reels…** (or **…for this batch** when a batch
is selected) writes the SEO of every reel, one after another in the background, about 15 seconds each. Reels that
already have SEO are left as they are unless you tick **Also write it again**; reels without speech are left out.
Reels still being transcribed wait for their transcript and footage. The list shows which reel is being written
and how many are left; **Stop** leaves the rest. Reels with SEO show **SEO ✓**. When drafting in bulk (from the
bucket, Downloads or a folder), tick **Write the YouTube SEO of each one too** to have it written as soon as each draft
is ready. Opening the SEO panel of a reel that is waiting shows *Being written in the background* and fills in when
it's done. Each reel is written in its narration's language; to change one, use its SEO panel.

The SEO is kept with the reel in the `reel_seo` table of `reels.db` (version 5; `reels.db.bak-v4` is the copy made
before it) and is deleted with the reel.

**Thumbnail.** The SEO panel has a **Thumbnail** card: **Make thumbnail** (or **Edit thumbnail**) opens the editor.

- **Picture:** a frame of the reel. Click one of the moments offered (the middle of each footage clip) or slide to
  any moment. Tick **From the exported video** to use the exported reel with its captions. Or **Use my own
  picture** (JPEG, PNG or WebP). Drag the picture to move it; **Zoom** and **Darken** adjust it.
- **Text:** big words over it. **Suggest text** asks the AI for 4 short texts (2-5 words, in the narration's
  language, no hype words) from what is said; the SEO title is offered too. Size, place (top, middle, bottom),
  font, colour (six quick colours or any colour), style (outline, shadow or box, and italic) and a shade behind
  the text so it reads on any picture. Arabic text is written right to left.
- **Fonts:** every font on this Mac that can write the text. The picker shows your text in each font:
  - **Styled** (shown first): the fonts you installed yourself (marked *yours*), then macOS's modern display faces
    (Impact, Avenir Next, Futura, DIN Condensed…), elegant serifs (Didot, Bodoni 72, Baskerville…) and
    handwritten and script faces (Marker Felt, SignPainter, Snell Roundhand…).
  - **All**: every one, plain text fonts too (Arial, Times New Roman…). **Search fonts** finds one by name.
  - For Arabic, Urdu, Bangla or Hindi text the fonts made for that script are offered (Diwan Thuluth, Mishafi,
    Noto Nastaliq Urdu, Kohinoor Bangla…); with one word selected, the fonts for that word's script.
  - A font installed while the app runs appears within ten minutes. Symbol fonts and fonts of other scripts are
    left out, and so is a font the browser can't draw with. Fonts that draw small or large for their size are
    scaled to look like the others. The list comes from fontconfig (`fc-list`, `app/reelgen/fonts.py`).
- **Each word:** click a word on the picture (or its chip under **Words**) to give it its own font, colour, style,
  box colour and size; drag a word to move it anywhere (arrow keys nudge it, <kbd>⇧</kbd> for bigger steps). A
  word you changed has a dashed chip; **Reset word** or **Reset all words** puts it back. **All words** (or a click
  on the picture) goes back to changing the whole text; words you changed keep their own look. Editing the text
  keeps a word's look as long as the word is still there.
- **Shape:** vertical 9:16 (1080 × 1920, for Shorts) or wide 16:9 (1920 × 1080, for videos), as YouTube
  recommends. A small preview shows how it looks in a list.
- **Make one for me** picks a frame from the middle of the reel and the AI's first text, ready to adjust.

The text starts large (letters 16% of the picture's short side, adjustable up to 32%) and shrinks by itself only when a
line would not fit.

It is saved as `thumbnail.jpg` (under 2 MB) in the reel's folder, with how it was built (and your own picture, if
used), so **Edit thumbnail** opens it as you left it. The upload panel on Platforms has the same editor. YouTube only
allows custom thumbnails on verified channels (phone verification at youtube.com/verify). Kept in `reel_thumbnail`,
`reels.db` version 6; `reels.db.bak-v5` is the copy made before it.

**Platforms** fills in the title, description (with the hashtags) and tags from it when you pick a video of that reel
to upload, wherever the file is now. It finds the reel by the path it was exported to; else by the file's
fingerprint (the same video copied, moved or renamed, or the narration it was made from); else by the number in
brackets in the file name, like `[1066227280538925593]`, that Download Any Content gives every download (matched
against the narration's name and earlier exports). The form says which reel it used and how it found it. What it
filled in is replaced when you pick another video, but anything you typed yourself is kept. Sources for the rules: YouTube Help pages [57404](https://support.google.com/youtube/answer/57404),
[187594](https://support.google.com/youtube/answer/187594) and [12948449](https://support.google.com/youtube/answer/12948449).

Exporting needs the full ffmpeg build, which has the libass library for the subtitles: `brew install ffmpeg-full`.
The page says so (*Animated subtitles need the full ffmpeg build. Install it with: brew install ffmpeg-full*) until
it finds one. It looks in `/opt/homebrew/opt/ffmpeg-full/bin`, then `/usr/local/opt/ffmpeg-full/bin`, then the
`ffmpeg` on your PATH, and uses the first that has the `ass` filter; `REEL_FFMPEG` in `.env` points it at another
build.

Speech and AI work takes turns with Footage Analyzer's queue, so a reel waits while a video is being analyzed and
the other way round.

Reels are kept apart from the library: `data/reels.db` holds the reels, their sentences and clips, a record of
every export, the footage suggestions and the job queue, and `data/reels/<id>/` holds each reel's uploaded
narration and its waveform. Deleting a reel removes those, except its export records; your library videos and the
reels you exported are never touched. The code is in `app/reelgen/` and `app/static/tools/reel-generator/`.

#### The Reel Generator database

`reels.db` stores each reel's content as rows that can be queried, and keeps a frozen record of every successful
export (what text and which footage went into that file), so later features such as SEO captions can work from
what was actually published.

| Table | One row per | Main columns |
| --- | --- | --- |
| `projects` | reel | name, source_name, batch_id → `batches`, source_path, source_fingerprint and source_download_id (the file it was made from, so it is marked **Reel made**), audio_path, duration, language, language_name, stage, note, version, speech_status (speech, no_speech, no_audio), transcript_model, settings_json (the look; footage.original: the reel keeps its own video), last_export_path, source_width and source_height (the file's own picture; 0 when it is only sound) |
| `segments` | sentence of a reel | project_id, idx, start_sec, end_sec, text, edited (corrected by hand), words_json (each word's time), keywords_json and category (the AI's footage keywords), mood and tone (the feeling of the sentence and of the whole narration) |
| `clips` | clip on a reel's timeline | project_id, position, start_sec, end_sec, in_point, segment_idx, manual, video_id → library `videos` (0: the reel's own video), **video_fingerprint**, category and tags_json (copied from the library when saved) |
| `exports` | exported file (kept when the reel is deleted; project_id becomes empty) | project_id, job_id, project_name, project_version, file_path, file_name, **fingerprint** (of the MP4), size_bytes, duration, width, height, fps, language, text (all sentences), settings_json, segment_count, clip_count, backfilled, created_at |
| `export_segments` | sentence as it was exported | export_id, idx, start_sec, end_sec, text, edited, words_json, keywords_json, category |
| `export_clips` | clip as it was exported | export_id, position, start_sec, end_sec, in_point, segment_idx, manual, video_id, **video_fingerprint**, and the library video as it was then: file_name, file_path, video_duration, category, subcategory, tags_json, description |
| `batches` | bulk run from **Select in bulk** | name, source_kind (downloads, folder, files, scholars), source_ref (the download list id or the folder), created_at |
| `tags`, `project_tags` | group of reels, and which reels are in it | name (unique, case ignored), created_at; project_id, tag_id (`reels.db` version 8; `reels.db.bak-v7` is the copy made before it) |
| `suggestions`, `jobs`, `settings` | footage suggestion, background job, setting | |
| `v_reels` (view) | reel | name, language, duration, stage, full text, segment and clip counts, the footage's categories and tags (JSON arrays), export count |
| `v_batches` (view) | batch | name, total, working, ready, exported, failed |
| `v_exports` (view) | export | file, fingerprint, language, full text, counts, the footage's categories, subcategories and tags (JSON arrays) |

Fingerprints are worked out like Footage Analyzer's `videos.fingerprint` and Download Any Content's
`files.fingerprint`, so the three databases join on them, and an exported MP4 is recognised after it was moved or
renamed. If a library video used in a reel is removed and imported again (getting a new id), the reel finds it
again by its fingerprint. Run these from the `data` folder:

```sql
-- every export with the library videos and downloaded posts its footage came from
ATTACH 'library.db' AS lib;
ATTACH 'downloads.db' AS dl;
SELECT e.id AS export, e.file_name, x.position, v.id AS library_id, v.category, m.platform, m.media_id, m.page_url
FROM exports e
JOIN export_clips x ON x.export_id = e.id
LEFT JOIN lib.videos v ON v.fingerprint = x.video_fingerprint AND v.duplicate_of IS NULL
LEFT JOIN dl.files f ON f.fingerprint = x.video_fingerprint AND f.kind = 'video'
LEFT JOIN dl.media m ON m.id = f.media_ref
ORDER BY e.id, x.position;

-- one row per export, ready to write captions from
SELECT id, file_name, language, text, categories, tags FROM v_exports ORDER BY created_at DESC;
```

The API reads the same records: `GET /api/reel-generator/exports?project_id=&limit=&offset=` (newest first, each
with `file_exists`) and `GET /api/reel-generator/exports/<id>` (with its sentences and clips).

The schema has a version (`PRAGMA user_version`). Upgrading from the first version happens once, on the first start:
the old database is first copied to `data/reels.db.bak-v1`, and exports made before the upgrade whose file is still
there are recorded (marked `backfilled`, with the reel's content at upgrade time). If the upgrade fails, the
database is left as it was and the Reel Generator page says why. To go back, quit the app, replace `reels.db` with
`reels.db.bak-v1` and run the earlier version. The backup is never deleted by the app.

### Exported Items

`/exported-items` lists every finished video on this Mac, with the channels it was uploaded to and the playlists it is
in there. A video's Upload button opens the Platforms page with it chosen (and the channel, when one is picked);
several videos at once are uploaded from here.

- **Where it looks.** The Reel Generator's export folder, every folder a reel was exported to or a video was uploaded
  from, and the folders you add with Add folder, all with their subfolders. A wide place such as Downloads or Documents
  is never searched just because one video came from it; only that video is listed. "Take off the list" hides a folder
  and changes none of its files. The folders are looked through when the page opens and with Sync; only new and
  changed files are read again (at most 5,000 videos are listed).
- **Sync.** One button for both: the folders into the app's list (`exported.db`), and every connected channel, Page and
  its Instagram into Platforms (it only reads there). It then says what changed, and which channel couldn't be read.
- **Folders in folders.** A folder with folders in it opens and closes with the arrow at its right end (or **→** and
  **←**), at the side and among its videos, where **Open all** opens them at once; what is open is remembered. Folders
  that lie next to each other, such as single ones you uploaded from, are shown under the one that holds them; **List
  the whole folder** there adds the rest of its videos (`static/tools/exported-items/folders.js`).
- **The checksum.** Each video is known by a checksum of its size and its start, middle and end (`media.fingerprint`),
  the same one Platforms keeps with every upload. So a renamed, moved or copied file is still the same item, copies are
  one item, and a file that was made again is a new one: the page then says the channel has the older version. An upload
  whose file is gone stays in the list. It can be copied and searched.
- **Channels and playlists.** How a video is on YouTube now (public, scheduled, private, removed) and the playlists it
  is in are as of the last sync of the channel. A video that was uploaded outside this app can't be
  matched to a file, because YouTube doesn't give a checksum, so its file says "Not uploaded yet".
- **Several at once.** Tick videos in the list or in a series' Plan (Shift-click ticks everything in between, "Select
  all" the whole list as it is filtered), then **Upload to channels**. The panel sends every ticked video to every
  channel and Page picked: at the next free times of each channel (your own times or the best ones from Best times, or
  a series' planned times), now, or kept private (a draft on Facebook). Titles, descriptions, tags and thumbnails come
  from the reel or the text written for the video and can be changed there, and so can each time; a click on a channel
  under a video leaves that one out. A channel that already has a video is skipped, a text that names another of your
  channels is pointed out, and one upload that can't go doesn't stop the others. They join the usual queue, the first
  to go public first (`app/platforms/bulk.py`, `static/tools/exported-items/bulk.js`, `tests/test_bulk_upload.py`).
- **Filters.** Folder (with how many of its videos are uploaded), state, channel, playlist, and a search by name, title
  or checksum. They are kept in the address.
- **A series.** A folder with a list of its shorts (`index.csv`, or `plan.csv`, `series.csv`, `posting-plan.csv`) has a
  calendar icon and opens as a series: how many are uploaded, scheduled and late, the next one to post with its Upload
  button, the themes to filter by, and three views. **Plan** is the shorts day by day in their order, with your
  thumbnails, titles and times; **Calendar** is the weeks of the series with each day's shorts, coloured by how they
  stand (a list of the days on a narrow screen); **Files** is the usual list, with the titles from the list. A short is
  *Late* when its time has passed and it isn't uploaded. **Upload** opens Platforms with the title, description, tags,
  hashtags and thumbnail of its line (when the video isn't a reel with its own SEO) and schedules it for its planned time.
  The list needs a column for the video file and the title; `No`, `Theme`, `Suggested date`, `Time (Bangladesh)` (the
  place in brackets is its time zone; without one, the Mac's), `Thumbnail file`, `Length (s)`, `Description`, `Tags` and
  `Hashtags` are used when they are there. It is read again when it changes and never written (`app/series.py`,
  `tests/test_series.py`).

`data/exported.db` holds `folders` (added or taken off) and `files` (path, size, time changed, checksum, length and
size of the picture); the pictures are in `data/exported-thumbs/`. `app/exported/` has the scanner, the matching and the
API under `/api/exported-items`; the tests are `tests/test_exported.py`.

### Platforms

Connect your channels, upload to them from this Mac and follow what is on them. YouTube works now; Facebook Pages
connect in Settings and take reels from here too, and to the Instagram account linked to a Page; TikTok is listed as
coming soon.
**YouTube** and **Facebook** at the top right switch between the two (`/platforms?site=facebook` opens Facebook).

**Facebook.** Your Pages are in a row at the top: the main Page first (it also opens first), then the most followed.
**Make main** is in a Page's settings here and on its row in Settings. A Page's card shows its cover, category,
followers, reels, videos and views, with **Sync with Facebook** (it only reads) and the Page's settings (its sign-in,
links to the Page, Business Suite and Insights). It syncs by itself when opened after 6 hours.

**Post a reel** opens a panel from the right, like YouTube's upload panel: pick one of your latest Reel Generator
reels or any video on this Mac, and the caption and title come from the reel's SEO (its other captions are a click
away). Then **Post now**, **Schedule** (the Page's best times are one click; any time 15 minutes to 29 days ahead)
or **Save as draft**. The upload queue sends it in the background (a cut-off upload carries on from where it
stopped) and Facebook publishes it; **Reels on their way** above the list shows the progress, with Cancel and Try
again, and the Page syncs by itself once a reel is up. Meta's limits are checked first: reels of 3 to 90 seconds,
and 30 a day per Page from apps. Reels go up public. The reel's Facebook
cover (or `name-thumbnail.jpg` next to the video) is sent too, once Facebook has processed the video; if Facebook
refuses it, the reel stays up and **Reels on their way** says why, with Try again. Facebook sometimes puts a frame of
the video in a cover's place minutes later, so the app looks again a few times over the next hour (and after a
scheduled reel goes up) and puts yours back. Exported Items has **Post reel** for each Page too.

**Also post to Instagram** (a switch in the panel, remembered) sends the video to the Page's linked Instagram
account as a reel that shows in the feed too. Like Meta Business Suite, Instagram takes the **same caption** as
Facebook or **its own**, and the **same time** as Facebook, **now**, or **its own time** (so a Facebook draft can
still go up on Instagram). Instagram's API has no drafts and can't schedule: for a scheduled post this Mac sends it
half an hour before and publishes it at its time, so the app must be running then (if it isn't, it posts as soon
as the app is back). Instagram's limits are checked first: captions up to 2,200 characters, 30 hashtags, and 100
posts a day from apps. Instagram takes reels of up to 25 Mbps, 300 MB and 1,920 pixels wide: for a video over that, the
app sends a lighter copy it makes for the upload and deletes afterwards (your file isn't changed). Instagram also
gives up on a long or heavy video after about half a minute, though it often finishes all the same: the app checks, and
sends a lighter copy if it didn't. If it still refuses, its reason is shown, and **Try again** sends the file again.
The reel's Instagram cover goes with it (Instagram reads covers from a web address, so the picture is put on the Page as
an unpublished photo that Facebook deletes after a day; nobody sees it there). Without a cover, a video that starts black
shows a frame from after the black. A posted reel's cover can only be changed in the Instagram app.

**Made or changed with AI** (in every upload panel: YouTube, Facebook and Instagram, and Exported Items' **Upload to
channels**; off at first, then remembered) makes each platform show viewers its AI label. They ask for it when realistic
people, places, events or voices were made or changed with AI. Stories can't carry it. It is saved with each upload
(`ai_label`), and moving a scheduled YouTube video keeps the label.

**Also share to the story** (one for the Page, one for Instagram, each remembered) shares the same video to the
story too, at that side's time and without the caption; stories show for 24 hours. Meta takes story videos of 3 to
60 seconds (Instagram: up to 100 MB), so the option is greyed out, with the reason, for a longer reel. Neither
side can schedule a story through the API, so this Mac posts a scheduled one at its time. Instagram posts and
stories show in **Reels on their way** with their mark and a Story tag, and on the Time Sheet; stories are left
out of the map of where reels are and of Exported Items.

Each video also says which file on this Mac it is. Reels posted from here are known; for the ones posted some other
way (by hand in Meta Business Suite, say), each sync looks for the file in Exported Items' list that is as long
(within a second) and shares at least three words of its caption with the file's name, YouTube title or reel
(`app/platforms/match.py`). Of several exports of one reel, the one with "facebook" in its name wins, then a
vertical one. A reel posted twice gets the same file both times, even when the repost's caption was rewritten or left
empty: the two have to be equally long (to the hundredth of a second), and parts of a series with different numbers in
their titles never count as reposts. When two different files fit as well, or two different videos fit one file,
nothing is guessed. Open a video and press **Find its file**
(or **Change**) to pick it yourself from the files about as long, or say **None of these**; a later sync never undoes
what you picked. The reels found this way show in Exported Items, on the map of where each reel is, and in
the upload panel's "Already up" note.

Three views:

- **Videos & reels**: every reel and video on the Page with its state (*Published*, *Not posted*, *Scheduled*,
  *Processing*, *Failed*), views, likes and comments, and the views it gained this week. Filter, search (press `/`)
  and sort (newest, most views, most views this week, most likes…); click one for its details and text.
  When the Page has an Instagram account, a switch at the top (**Facebook Page** / **Instagram**, shared with
  Performance) lists its posts the same way, each opening on Instagram, and **Coming up on Instagram** shows the reels
  this app posts there at a time (Cancel stops one). Reels scheduled in Meta Business Suite can't be listed: Meta
  shows apps only posts that are out, so they appear after they go up.
- **Best times**: the same planner as YouTube's (below), for this Page: its own audience, the reels already
  scheduled on it (from here or Meta Business Suite) counted in, and a time clicked opens **Post a reel** set to it.
  What's trending on YouTube is read through your YouTube channel.
- **Performance**: followers, views in the last 7 days, average views of a reel, and likes and comments; a chart of
  followers or views over time (hover for a day's number, or show it as a table); the most watched this week; and
  reels against videos. The app keeps one set of numbers a day, at each sync, so the chart fills in day by day.
  The same switch shows the Page's Instagram account: its followers, views (with
  `instagram_manage_insights`), likes and comments, and its most watched posts, which open on Instagram.

A scheduled reel has **Change time** too, in **Coming up** and in its panel: pick a free best time or any time (15
minutes to 29 days ahead) and it is moved on Facebook right away, then read back to be sure. It says so when another
reel goes out at about that time. If Facebook refuses (Meta's guides don't promise it for a reel scheduled somewhere
else), nothing changes and the panel links to that one reel in Meta Business Suite.

**The page.** Your channels are in a row at the top; click one to switch. Its card has **New upload**, **Sync with
YouTube** and channel settings, and below it are five views (each has its own address, for example
`/platforms#reels`):

- **Videos**: everything on the channel, sent from this app or not, with filters (public, scheduled, private,
  *Needs a look*…), search (press `/`) and sorting. Uploads in progress or failed are on top. Click a video for its
  details in a panel on the right. The **Upload time** pill shows only the videos of some days (today, yesterday, the
  last 7 or 30 days, coming up, or one date) and of an hour of the day, for example everything that goes out at 5 pm.
  It goes by when a video was uploaded or made public, and for a scheduled one by when it goes public.
  A scheduled video's panel has **Change time**: pick one of the channel's free best times or any time (15 minutes
  to 6 months ahead) and **Save new time** moves it on YouTube right away; the list and Best times follow at once.
  This is the one thing the app changes on YouTube besides uploading, and only the video's time (its status: the
  title, description and the rest stay as they are). It needs a sign-in that lets the app edit videos: the sign-in
  asks for it since this was added, and a channel signed in before that offers **Sign in again** (or Studio) when
  you press it. Channel settings say which a channel has. Clicking a scheduled short in **Best times** opens the
  same panel.
- **Playlists**: the channel's playlists, private ones too. Click one for its videos in order; a video's details say
  which playlists it is in.
- **Best times**: when to post, and what is planned. Click a time for the reason and **Schedule an upload**, which
  opens the upload panel with that time filled in. A day's times are worked out for the whole day and stay the same
  all day; today's that have gone by are greyed as passed. **Times** picks how they are chosen: **Best each day**
  (the default) works around the shorts already scheduled, which count as that day's uploads, and suggests the rest
  at least a few hours away from them; **Same every day** keeps one set of times for the whole week, the best over the
  7 days together; **My own times** are the times you type, every day (it starts from the times your shorts are
  already scheduled at). Each day still shows how strong each time is that day, and the upload panel's planned times
  follow the choice. Each day also lists every short already scheduled on it, at any
  time (from here or from YouTube Studio, as of the last sync), with how many more make your uploads a day; they are
  marked on the day's strip too, and one that went live, is still private past its time, or failed to upload says so.
  Click one for its details.
- **Trends**: what is trending on YouTube, for viewers in the country chosen for this channel. It loads only when you
  open it, because its searches use the day's quota. Topic Search shows the same list as topics.
- **Reels**: where each reel is (see below).

**Sync with YouTube** brings in what changed on YouTube itself: videos published, scheduled, renamed, made private or
deleted in YouTube Studio, plus views, likes, comments, subscribers and playlists.

- It only reads. It never changes or deletes anything on YouTube (only **Change time** does, when you press it).
- The line under the channel's name says when it last synced and what changed; click it for the full list, earlier
  syncs and **Sync all channels**.
- Opening a channel syncs it by itself when the last sync is more than 6 hours old.
- *Needs a look* collects problems: a scheduled video that is still private after its time, one that was deleted or
  rejected on YouTube, or a thumbnail that could not be set.
- If a sync fails (no connection, sign-in ended, quota used up), the page says why and keeps what it had: nothing is
  saved until the whole sync has worked.
- It costs about 4 of the 10,000 daily quota units for a channel with up to 50 videos, about 2 more for each 50
  after that, and 1 for each playlist (1 more per 50 videos in it). The newest 2,000 videos are read, and videos sent
  from this app are always checked.

**Setting up YouTube (once).** The app uses the official YouTube Data API v3 through a Google sign-in that *you*
own, so uploads go straight from this Mac to your channel. The Platforms page walks you through it with links:

1. Create a Google Cloud project (free, no billing).
2. Turn on **YouTube Data API v3** in it.
3. Set up the sign-in screen (Google Auth Platform): audience **External**, then **Publish app** so it is
   "In production". Left in "Testing", Google ends the sign-in after 7 days.
4. Create an OAuth client of type **Desktop app** and download its JSON file.
5. Drop the JSON file on the Platforms page, enter your channel's address, and press **Connect YouTube channel**.
   Google opens in your browser; sign in with the account that owns the channel (pick the brand account if it is
   one). Google may say it hasn't verified the app: it is your own app, so choose *Advanced → Go to …*.

**What to know.**

- Until Google audits your API project, YouTube keeps videos uploaded through it **private**. You can ask for the
  audit with [Google's form](https://support.google.com/youtube/contact/yt_api_form).
- The default quota allows about 100 uploads a day; it resets at midnight Pacific time.
- The client secret and the sign-in (refresh token) are kept in the macOS **Keychain** (service
  "Footage Analyzer platforms"). They are never written to a database, a log or the page, and Google's one-time
  sign-in code and the address of an unfinished upload are left out of the server log.
- Uploads are resumable: a lost connection or quitting the app carries on from what YouTube already has.
- You can connect **several channels**: press **Add channel** and choose another Google account or brand channel in
  Google's list. Each channel has its own sign-in, uploads and videos; click a channel at the top to switch.
  The channel whose address you entered is marked as the main one.
- Channel settings (the button next to **Sync with YouTube**) show when Google will end the sign-in. While your
  consent screen is in **Testing**, sign-ins end after 7 days; the settings say on which day, with a **Publish the
  app** link; publish it (Audience → Publish app), then **Sign in again** and they say **Stays signed in: no end
  date**. (Channels connected before this was added show nothing until their next sign-in.) The page also warns you
  in the last 2 days.
- The settings also show the email of the Google account that signed in for it (Google sends it when you connect; the
  app also asks for "your email address" on Google's page). Channels connected before this was added show **Sign in
  again to show it**.
- While the main channel isn't connected, the page says so; **How to connect it** has the steps to find the
  Google account that owns it: Google never tells an app which account owns a channel, but YouTube's account
  switcher lists every channel under its email. Access given only in YouTube Studio → Settings → Permissions doesn't
  work for apps; the brand account's owner has to add you as Owner or Manager.
- **Disconnect** tells Google to end the app's access to that channel and removes its sign-in from the Keychain and
  the synced copy of its videos from this Mac; the upload list and your other channels stay.

**New upload** (on the channel card) opens the upload panel from the right: your latest Reel Generator exports (or any
video on this Mac) and a preview on the left; title, description, tags (Enter or comma after each), "made for kids",
visibility and category on the right; the channel to upload to at the top. The footer says what's still missing, and
⌘ Return uploads. Closing the panel (Esc, Close or a click outside) keeps the draft; the button then says
**Continue upload**. Uploads carry on in the background and show at the top of **Videos**.

**Several videos at once:** tick them in the file picker (in one folder or more; Shift ticks a range, **Tick all** the
whole folder) or among the latest reels, then **Add**. They become a list: each has its own title, description, tags and
thumbnail, filled in as for one video, and the channel, "made for kids", visibility and category are shared. With
**Scheduled**, the times are the next free ones from Best times or a fixed gap in hours, and each can be changed. They
are queued in the list's order and upload one after another. One that can't be queued stays in the list with the reason;
the others aren't sent again. A click on a single video still opens the usual form.

When the video is a reel (found as described under Reel Generator → SEO), the panel also has:

- **Other titles** (click to use) and **Other descriptions** (the SEO's earlier ones), with the hashtags.
- **New titles**, **New description**, **New tags** and **Regenerate all SEO**: the AI writes that part again (about
  15 seconds; everything takes about a minute), with an optional instruction (*shorter*, *warmer*…). The result
  fills the form and is saved with the reel, so the Reel Generator shows it too. A reel with no SEO yet has
  **Write SEO for this reel**.
- **Thumbnail:** the reel's thumbnail, **Make one** or **Edit** (the same editor as in the Reel Generator), and
  **Send it with this upload**. YouTube only applies a Short's custom thumbnail after it has processed the video, so
  the app waits for that (looking every 20 seconds, for up to 2 hours) and then sends it. The upload shows
  *waiting for YouTube to finish processing*, then *Custom thumbnail set*, or why it wasn't (for example, an
  unverified channel). **Send thumbnail** in the details of an uploaded video sends the reel's current thumbnail,
  for example after you changed it. A copy of what was sent is kept in `data/platform-thumbnails/`.
- **Already uploaded:** where the reel already is (channel, privacy, when, a Watch link), so it isn't uploaded
  twice by mistake.

**Videos you made by hand.** A video that has no reel SEO is filled in from the files next to it:

```
01-no-hardship-lasts.mp4
01-no-hardship-lasts-upload.txt       the title, description and tags
01-no-hardship-lasts-thumbnail.jpg    the thumbnail (.jpg, .jpeg or .png)
```

In the text, each heading has a line of its own, with its text below: `TITLE`, `OTHER TITLES TO TRY` (shown as titles to
pick), `DESCRIPTION`, `TAGS`. `FACEBOOK CAPTION` is the caption for Facebook and Instagram: **Post a reel** and Exported
Items use it instead of the description, for a reel with its own SEO too. `CHAPTERS` and `CREDITS` stay in the description with their headings. `CHECK BEFORE
POSTING`, `BEFORE UPLOADING`, `UPLOADED …` and anything like `[ADD THE NAME]` are shown as a warning; the rest (pinned
comment, after uploading, sources) under **Your other notes in that file**. In a folder that holds one video, or versions
of one (`salah.mp4`, `salah-flux.mp4`), a plain `upload.txt` and `thumbnail.jpg` do too; `upload-full.txt` goes with
`…-full.mp4`, and `thumbnail-vertical.jpg` / `thumbnail-wide.jpg` are picked by the video's shape. A reel's own SEO and
thumbnail come first. What was read is kept in `file_details`, with the video's checksum, so a copy without the files
still gets it. It is read when you pick the video and whenever Exported Items looks through the folders; edit the text
file and the new text is used. The files are never changed. `app/platforms/details.py`, `tests/test_file_details.py`.

**Where your reels are.** The **Reels** view maps every reel against every connected channel: each cell shows the
upload's state (✓ with its privacy and a Watch link, uploading, failed with the reason on hover, or removed from or
rejected by YouTube, as of the last sync) and whether its thumbnail was set. Reels not uploaded yet have an
**Upload** link. Videos that aren't a reel are listed apart. **Remove from upload list**, in a video's details, makes
the app forget the upload in Videos but keeps it on this map; nothing changes on YouTube. The Reel Generator's reel
list marks uploaded reels **On YouTube**, **On Facebook** or both (hover for the channels and Pages). Uploads made before this was added are matched
to their reel the first time the map is shown.

The Reel Generator's reel list has an **Upload** button that opens the upload panel with the exported file chosen
(`/platforms?file=<path>`).

`data/platforms.db` holds `accounts` (connected channels: id, @handle, title, subscribers, status, and `can_edit`:
whether the YouTube sign-in lets the app change a scheduled time, or for Instagram whether it may post; `link_id`:
an Instagram account's Page), `uploads` (every
file sent: title, description, tags, privacy, progress, the YouTube video id, `reel_export_id` linking to
`reels.db` exports, `project_id` (the reel), the thumbnail sent and its state, and `hidden` for uploads taken off
the list), `videos` and `playlists` (the last synced copy of each channel's), `file_details` (what was written by hand
next to a video), `syncs` (the last 20 syncs of each channel and
what changed), `account_stats` (one row a day per channel or Page: followers, videos and views),
`video_stats` (one row a day per video: views, likes and comments, kept 120 days) and `settings` (the channel
address you expect). Facebook Pages are `accounts` too (`platform` = `facebook`, with their `category` and `cover`),
and their videos are in `videos` with `kind` (reel or video), `url`, `description` and their exact length. Reels
posted to a Page are `uploads` too (`privacy` public, `draft`, or private with `publish_at`; `session_url` holds
Facebook's id for a reel still being sent). `video_files` says which file on this Mac each video on a channel or
Page is: its checksum (as in Exported Items), the reel (`project_id`) and how it was found (`upload`, `match`, `hand`,
or `none` when you said none of them). `app/platforms/sync.py` does the syncing. Sources: YouTube Data API
[thumbnails.set](https://developers.google.com/youtube/v3/docs/thumbnails/set) and YouTube Help
[Add video thumbnails](https://support.google.com/youtube/answer/72431).

### Time Sheet

Open **Time Sheet** in the sidebar (`/time-sheet`) to see, day by day, everything that went out or goes out next on
every connected YouTube channel and Facebook Page:

- **The month**: each day lists its videos by time (8pm, 11:30am), marked with YouTube, Facebook or Instagram, with
  how many each platform has next to the date; the few a day shows include one of each platform's, so an Instagram
  reel isn't hidden behind a busy Facebook day's "+N more". Scheduled ones
  are outlined, published ones filled, and private or still-uploading ones grey. On a narrow window each day shows
  dots instead.
- **The day**: pick a day and its videos are shown as a timeline, with a **Now** line today, the channel or Page,
  Short, Reel or Video, the length and where each stands (Scheduled, Published, Private, Uploading, Upload failed or
  "Time passed, still private"). Use **←** and **→** for the day before or after, and **T** for today. The address
  keeps the day (`/time-sheet?day=2026-12-24`). Pills under the date show each channel and Page with how many it has
  that day: pick one to see only its timeline (**All** shows them together; the pick is remembered).
- **Sync**: reads every channel, Page and Instagram account again (it only reads) and says how many videos changed. The
  page does it by itself when it is opened or come back to and the last sync is over 10 minutes old, so times set in
  YouTube Studio or Business Suite show without asking; under the title it says when it last synced.
- **Checking passed times**: a time that passed after the last sync shows "Time passed, checking", not as late: the
  page syncs that channel or Page (it only reads) and shows what it says. Only one still private after a sync that
  came later is late.
- **On top**: how many are coming up (and in the next 7 days), the next one to go out, how many were published this
  month, and what needs a look (late or failed). Click one to open it.
- **Filters**: All, YouTube or Facebook; click a channel or Page to see only that one, and again (or **Show all
  channels**) for all; and Posted & scheduled, Scheduled, Published or
  Private & other, with how many of each this month. They are remembered. The days are posting times: a private video
  (one with no time to go public) is shown only under Private & other, on the day it was uploaded.
- **Click a video** and a panel slides in from the right with its picture, when it goes (or went) public and its
  details. A scheduled YouTube video has **Change time**, as on Platforms: pick one of the channel's free best times
  or any time, and it is moved on YouTube right away (a channel needs the sign-in that allows editing first; the
  panel offers **Sign in again**). A scheduled Facebook reel's **Change time** moves it on
  Facebook the same way. **Watch**, **Edit in Studio**, **Business Suite**
  and **Open this channel on Platforms** are there too.

It shows what the last sync found and the uploads from here that no sync has seen yet, so sync on Platforms to
bring in what was changed elsewhere. Nothing is sent to YouTube or Facebook except a **Change time** you save.
`GET /api/platforms/timesheet` (`app/platforms/timesheet.py`) gives the connected channels and Pages and every item
with its time (`at`) and `status`; the page is `app/static/tools/time-sheet/`.

### Image Generation library

`/image-generation` makes pictures and YouTube thumbnails on this Mac with [ComfyUI](https://www.comfy.org/) and
**FLUX.2 [klein] 4B**, the distilled 4-step model from Black Forest Labs. It is licensed Apache 2.0, so it's free
for commercial use, which a monetised channel needs. One model does all four jobs, and nothing leaves this Mac.

| Mode | What it does |
|---|---|
| **From a description** | A picture from a prompt, square, wide 16:9, vertical 9:16 or portrait 4:5 |
| **From pictures** | 1–4 reference pictures plus an instruction: *"make it night"*, *"put the man from picture 1 in the place from picture 2"* |
| **Copy a style** | A new picture in the look of one you like, or one of your pictures redrawn in that look |
| **YouTube thumbnail** | 1280 × 720 from what the video is about, a tone (the Reel Generator's moods), a vibe, and empty space left, right, top or bottom for the title; optionally a new thumbnail with the feel of one you have |

**Reading a design.** The vision model the Footage Analyzer uses (`qwen3-vl` in Ollama) reads a picture's style,
colours, lighting, mood, layout, background and any text on it. The result is kept with the picture and written
into the prompt, along with the picture itself as a reference. That is how a style or a thumbnail's feel carries
over to a new picture.

**Words go on afterwards.** The model is told not to draw text, because generated lettering is unreliable. On a
wide picture, **Use for a reel thumbnail** opens that reel's thumbnail editor with the picture as its background,
and the title, fonts and look are added there. It's saved with the reel like any thumbnail, so Platforms sends it
with the upload. **Fill in from a reel** in the thumbnail form takes the reel's SEO title, the start of what is
said, and its tone.

Each picture is made 1–4 times with different seeds. They're queued and made one at a time. While ComfyUI runs, the
app's own models wait (the GPU lock). When the queue is empty, ComfyUI is asked to unload its models so the
memory comes back. Pictures wait in the queue while ComfyUI is closed, and start once it is open.

#### Setting up ComfyUI

1. Install **ComfyUI Desktop** for Apple Silicon from [comfy.org/download](https://www.comfy.org/download). Open it
   and finish its setup, choosing MPS for the GPU.
2. Download the three model files (about 15.6 GB) into ComfyUI's `models` folder (usually `~/Documents/ComfyUI/models`):

   | File | Folder | Size |
   |---|---|---|
   | [flux-2-klein-4b.safetensors](https://huggingface.co/Comfy-Org/flux2-klein/resolve/main/split_files/diffusion_models/flux-2-klein-4b.safetensors) | `diffusion_models/` | 7.75 GB |
   | [qwen_3_4b.safetensors](https://huggingface.co/Comfy-Org/flux2-klein/resolve/main/split_files/text_encoders/qwen_3_4b.safetensors) | `text_encoders/` | 7.49 GB |
   | [flux2-vae.safetensors](https://huggingface.co/Comfy-Org/flux2-dev/resolve/main/split_files/vae/flux2-vae.safetensors) | `vae/` | 321 MB |

   Use these bf16 files: Apple's GPU can't run the fp8 versions.
3. Press **Check again** on the page. The page finds ComfyUI at `127.0.0.1:8000` (the Desktop app) or `127.0.0.1:8188`
   (started by hand). Another address can be set on the page or with `COMFYUI_URL`, but only on this Mac.

The page lists any missing model file, with its link and folder, and any node an older ComfyUI lacks. Excluded on
purpose: FLUX.2 [klein] 9B and FLUX.1 Kontext (non-commercial licences), and Qwen-Image-Edit (too big for 24 GB).

`data/images.db` holds `images`: every picture made or added, with its mode, status, the full prompt, the request
from the page, the reference ids, the design as read, size, seed and timing. The pictures are in `data/imagegen/`.
`tests/fake_comfy.py` is a stand-in ComfyUI for the tests (`tests/test_imagegen.py`) and for trying the page
without ComfyUI. Sources: [FLUX.2 [klein] 4B](https://huggingface.co/black-forest-labs/FLUX.2-klein-4B),
[ComfyUI's FLUX.2 klein guide](https://docs.comfy.org/tutorials/flux/flux-2-klein),
[ComfyUI server API](https://docs.comfy.org/development/api-development/overview).

---

## 🛠 Troubleshooting

| Problem | Fix |
|---|---|
| Sidebar says *Ollama is not running* | `brew services start ollama` |
| *Model not installed* | `ollama pull qwen3-vl:4b-instruct` |
| *Whisper model not found* | Run `./scripts/setup.sh`, or set `WHISPER_MODEL_DIR` in `.env` |
| Download failed: *Facebook marks this reel 18+* | Facebook only shows it to people who are logged in, and the downloader never logs in. **Retry failed** won't help; look for the same video on another page or site |
| Queue *Paused automatically: drive not connected* | Plug the drive in and press **Resume**; nothing was marked as failed |
| Bangla transcription is slow | Expected (~3× real time with large-v3); set `WHISPER_SLOW_MAX_SECONDS=60` to only do the first minute |
| Mac gets hot or loud on long runs | Normal under sustained AI load, and the Mac protects itself. To keep it cooler: leave the heat guard on and set a **rest between videos** (sidebar → *Mac temperature*), switch on **Low Power** mode (System Settings → Energy), keep the space around the Mac free, or use the 2B model |
| Out of memory / very slow on 8 GB | `./scripts/setup.sh --small` (2B model) |
| Spotlight doesn't find exported keywords | Use the Finder tags instead; Spotlight ignores keywords inside video files |
| Reel Generator: *Animated subtitles need the full ffmpeg build* | `brew install ffmpeg-full`, then reload the page |
| Reel Generator: *Waiting for the AI model* | Start Ollama (`brew services start ollama`); the footage suggestions carry on by themselves |

---

## 🗺 Roadmap

- [x] Desktop app (Tauri) with a settings screen and first-run checks: [`desktop/`](desktop)
- [x] `.dmg` download in [GitHub Releases](https://github.com/biplobsec21/local-ai-video-analyzer/releases/latest)
- [ ] Notarized by Apple (no right-click → Open needed)
- [ ] Translate Bangla/Arabic speech to English for richer summaries
- [ ] Run 2 videos in parallel on bigger Macs
- [ ] More vision models and a side-by-side model comparison view

Ideas and pull requests are welcome: open an issue.

---

## 🙏 Credits

[Qwen3-VL](https://github.com/QwenLM/Qwen3-VL) · [Ollama](https://ollama.com) · [whisper.cpp](https://github.com/ggml-org/whisper.cpp) ·
[OpenAI Whisper](https://github.com/openai/whisper) · [Silero VAD](https://github.com/snakers4/silero-vad) ·
[FFmpeg](https://ffmpeg.org) · [ExifTool](https://exiftool.org) · [FastAPI](https://fastapi.tiangolo.com) ·
demo clips from [Pexels](https://www.pexels.com).

Also by the same author: **[AI Caption Studio](https://github.com/biplobsec21/ai-caption-studio)**, free offline animated captions for Reels, Shorts and TikTok.

## 📄 License

[MIT](LICENSE): free for personal and commercial use.

<div align="center"><br><b>⭐ If Footage Analyzer helps you, star the repo so more creators can find it.</b></div>
