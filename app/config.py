"""Settings: environment variables, or a `.env` file next to pyproject.toml (see `.env.example`)."""

import os
import shutil
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
PROJECT_DIR = APP_DIR.parent


def _load_env_file(path: Path) -> None:
    """Read KEY=VALUE lines from .env; real environment variables win."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_env_file(PROJECT_DIR / ".env")

DATA_DIR = Path(os.environ.get("ANALYZER_DATA_DIR", PROJECT_DIR / "data")).expanduser()
DB_PATH = DATA_DIR / "library.db"
FRAMES_DIR = DATA_DIR / "frames"
THUMBS_DIR = DATA_DIR / "thumbs"
UPLOADS_DIR = DATA_DIR / "uploads"

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
VISION_MODEL = os.environ.get("VISION_MODEL", "qwen3-vl:4b-instruct")
# Model for writing captions from the analysis (text only). The vision model works fine for this.
TEXT_MODEL = os.environ.get("TEXT_MODEL", VISION_MODEL)
# Search by meaning in Topic Search. It works without it, by words.
EMBED_MODEL = os.environ.get("EMBED_MODEL", "embeddinggemma")
# The YouTube SEO also uses it to rank searches and titles by how close they are to what is said (SEO_MEANING=0: off).
SEO_MEANING = os.environ.get("SEO_MEANING", "1") != "0"
# Where "Export videos" puts the renamed copies with metadata.
EXPORT_DIR = Path(os.environ.get("EXPORT_DIR", Path.home() / "Movies" / "Footage Analyzer Export")).expanduser()
OLLAMA_TIMEOUT = float(os.environ.get("OLLAMA_TIMEOUT", "300"))

FRAME_COUNT = int(os.environ.get("FRAME_COUNT", "6"))
FRAME_MAX_SIDE = int(os.environ.get("FRAME_MAX_SIDE", "512"))
# "sheet": tile the frames into one grid image (Phase 2 benchmark: ~3x faster, same accuracy).
# "frames": send each frame as its own image (each image costs ~1,000 tokens whatever its size).
FRAME_LAYOUT = os.environ.get("FRAME_LAYOUT", "sheet")

VIDEO_EXTENSIONS = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi"}
AUDIO_EXTENSIONS = {".mp3", ".m4a", ".wav", ".aac", ".flac", ".ogg", ".opus"}

# ---------- Reel Generator ----------
# Uploaded narrations, waveforms and render work folders, one folder per project (reels.db is next to it).
REELS_DIR = DATA_DIR / "reels"
# Where finished reels go unless another folder is picked.
REEL_EXPORT_DIR = Path(os.environ.get("REEL_EXPORT_DIR", Path.home() / "Movies" / "Reel Generator")).expanduser()
# An ffmpeg that can burn subtitles (has libass). The standard Homebrew ffmpeg has no `ass` filter;
# `brew install ffmpeg-full` does. Set REEL_FFMPEG to use a different build.
REEL_FFMPEG = os.environ.get("REEL_FFMPEG", "")
REEL_FFMPEG_CANDIDATES = ["/opt/homebrew/opt/ffmpeg-full/bin/ffmpeg", "/usr/local/opt/ffmpeg-full/bin/ffmpeg"]
_libass_ffmpeg: list = []


def _has_ass_filter(binary: str) -> bool:
    import subprocess

    try:
        res = subprocess.run([binary, "-hide_banner", "-filters"], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return any(line.split()[1:2] == ["ass"] for line in res.stdout.splitlines() if len(line.split()) > 1)


def ffmpeg_libass() -> str | None:
    """Path of an ffmpeg that has the libass `ass` filter, or None (checked once, then remembered)."""
    if not _libass_ffmpeg:
        found = None
        if REEL_FFMPEG:
            found = REEL_FFMPEG if _has_ass_filter(REEL_FFMPEG) else None
        else:
            for binary in [*REEL_FFMPEG_CANDIDATES, shutil.which("ffmpeg")]:
                if binary and Path(binary).exists() and _has_ass_filter(binary):
                    found = binary
                    break
        _libass_ffmpeg.append(found)
    return _libass_ffmpeg[0]


FFMPEG_HINT = "Animated subtitles need the full ffmpeg build. Install it with: brew install ffmpeg-full"

# ---------- audio transcription (whisper.cpp) ----------
WHISPER_CLI = os.environ.get("WHISPER_CLI") or shutil.which("whisper-cli") or "whisper-cli"


# Folder with the whisper.cpp models (ggml-large-v3-turbo.bin, optional ggml-large-v3.bin).
# Default: data/models (scripts/setup.sh downloads them there). Point WHISPER_MODEL_DIR at an existing
# folder to reuse models you already have (e.g. from AI Caption Studio) instead of downloading again.
WHISPER_MODEL_DIR = Path(os.environ.get("WHISPER_MODEL_DIR", DATA_DIR / "models")).expanduser()
WHISPER_MODEL = os.environ.get("WHISPER_MODEL", "large-v3-turbo")
# Languages where turbo is weak get the full model (learned in AI Caption Studio: Bangla).
WHISPER_MODEL_BY_LANG = {"bn": os.environ.get("WHISPER_MODEL_BN", "large-v3")}
# Silero voice activity detection: skips music and silence so Whisper doesn't invent words.
WHISPER_VAD_MODEL = Path(os.environ.get("WHISPER_VAD_MODEL", DATA_DIR / "models" / "ggml-silero-v5.1.2.bin"))
TRANSCRIBE = os.environ.get("TRANSCRIBE", "1") != "0"
# How much of a video to transcribe, in seconds. 0 = the whole video (default).
# WHISPER_SLOW_MAX_SECONDS is the limit for Bangla, which uses the slower large-v3 (~2-3x real time),
# so a 3-minute Bangla talk takes ~8 minutes. Set e.g. 60 to only do the first minute.
WHISPER_MAX_SECONDS = int(os.environ.get("WHISPER_MAX_SECONDS", "0"))
WHISPER_SLOW_MAX_SECONDS = int(os.environ.get("WHISPER_SLOW_MAX_SECONDS", "0"))

# A video that fails is retried automatically, up to this many tries in total.
MAX_ATTEMPTS = int(os.environ.get("MAX_ATTEMPTS", "3"))
# Stop the Mac from idle-sleeping while the queue is running (macOS `caffeinate`).
KEEP_AWAKE = os.environ.get("KEEP_AWAKE", "1") != "0"

for _d in (DATA_DIR, FRAMES_DIR, THUMBS_DIR, UPLOADS_DIR, REELS_DIR):
    _d.mkdir(parents=True, exist_ok=True)
