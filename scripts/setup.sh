#!/usr/bin/env bash
# One-time setup for Footage Analyzer on macOS (Apple Silicon).
# Installs ffmpeg, exiftool, whisper.cpp, Ollama and uv with Homebrew, then downloads the AI models.
#
#   ./scripts/setup.sh            vision model (Qwen3-VL 4B) + Whisper turbo + voice detection (~5 GB)
#   ./scripts/setup.sh --bangla   also Whisper large-v3 (+3.1 GB): accurate Bangla, better language detection
#   ./scripts/setup.sh --small    use the lighter Qwen3-VL 2B vision model (for 8 GB Macs)
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# Reuse settings from .env (e.g. WHISPER_MODEL_DIR pointing at models you already have)
if [ -f "$ROOT/.env" ]; then set -a; . "$ROOT/.env"; set +a; fi

VISION="${VISION_MODEL:-qwen3-vl:4b-instruct}"
LARGE=0
for arg in "$@"; do
  case "$arg" in
    --bangla|--large) LARGE=1 ;;
    --small) VISION="qwen3-vl:2b-instruct" ;;
    -h|--help) sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "Unknown option: $arg (try --help)" >&2; exit 1 ;;
  esac
done

MODELS="${WHISPER_MODEL_DIR:-$ROOT/data/models}"
VAD_DIR="$ROOT/data/models"
HF="https://huggingface.co"

step() { printf '\n\033[1;32m==>\033[0m %s\n' "$1"; }

# Download a file once (resumable, retried on dropped connections).
download() {
  local dir=$1 name=$2 url=$3 file
  file="$dir/$name"
  mkdir -p "$dir"
  if [ -s "$file" ]; then echo "    $name: already downloaded"; return; fi
  echo "    $name"
  curl -L --fail --progress-bar -C - --retry 10 --retry-all-errors --retry-delay 3 -o "$file.part" "$url"
  mv "$file.part" "$file"
}

# ---------- checks ----------
[ "$(uname -s)" = "Darwin" ] || { echo "This script is for macOS. On Linux, follow the manual steps in the README." >&2; exit 1; }
[ "$(uname -m)" = "arm64" ] || echo "Warning: this is not an Apple Silicon Mac. It may work, but it will be slow."
command -v brew >/dev/null 2>&1 || { echo "Homebrew is required. Install it from https://brew.sh and run this again." >&2; exit 1; }

# ---------- tools ----------
step "Installing tools with Homebrew: ffmpeg, exiftool, whisper-cpp, ollama, uv"
# "package:command" — skip anything already on the PATH, however it was installed.
for pair in ffmpeg:ffmpeg exiftool:exiftool whisper-cpp:whisper-cli ollama:ollama uv:uv; do
  pkg="${pair%%:*}" cmd="${pair##*:}"
  if command -v "$cmd" >/dev/null 2>&1; then echo "    $pkg: already installed"; else brew install "$pkg"; fi
done

step "Starting Ollama"
brew services start ollama >/dev/null 2>&1 || true
for _ in $(seq 1 30); do curl -s http://127.0.0.1:11434/api/tags >/dev/null && break; sleep 1; done
curl -s http://127.0.0.1:11434/api/tags >/dev/null || { echo "Ollama did not start. Try: brew services restart ollama" >&2; exit 1; }

# ---------- models ----------
step "Downloading the vision model $VISION with Ollama (4b: 3.3 GB, 2b: 1.9 GB)"
ollama pull "$VISION"

step "Downloading Whisper speech models into $MODELS"
download "$MODELS" ggml-large-v3-turbo.bin "$HF/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-turbo.bin"
if [ "$LARGE" = 1 ]; then
  download "$MODELS" ggml-large-v3.bin "$HF/ggerganov/whisper.cpp/resolve/main/ggml-large-v3.bin"
else
  echo "    ggml-large-v3.bin: skipped (add --bangla for accurate Bangla speech)"
fi

step "Downloading the voice-activity model (stops Whisper inventing words over music)"
download "$VAD_DIR" ggml-silero-v5.1.2.bin "$HF/ggml-org/whisper-vad/resolve/main/ggml-silero-v5.1.2.bin"

# ---------- app ----------
step "Installing Python packages"
cd "$ROOT"
uv sync

if [ "$VISION" != "qwen3-vl:4b-instruct" ] && ! grep -q '^VISION_MODEL=' .env 2>/dev/null; then
  printf 'VISION_MODEL=%s\nTEXT_MODEL=%s\n' "$VISION" "$VISION" >> .env
  echo "    Saved VISION_MODEL=$VISION in .env"
fi

step "All set. Start the app with:  ./scripts/start.sh"
