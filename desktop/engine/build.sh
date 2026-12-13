#!/usr/bin/env bash
# Build the Footage Analyzer engine (the Python web app) into a single executable with PyInstaller,
# and put it where Tauri expects a sidecar: src-tauri/binaries/footage-engine-<target-triple>.
#
#   ./engine/build.sh                    uses the repository this folder is in (desktop/..)
#   ENGINE_SRC=/path/to/engine ./engine/build.sh
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
DESK="$(dirname "$HERE")"
ENGINE_SRC="$(cd "${ENGINE_SRC:-$DESK/..}" && pwd)"
TRIPLE="$(rustc -vV | sed -n 's/^host: //p')"
OUT="$DESK/src-tauri/binaries"

[ -f "$ENGINE_SRC/app/main.py" ] || { echo "Engine source not found at $ENGINE_SRC (set ENGINE_SRC)" >&2; exit 1; }
mkdir -p "$OUT" "$HERE/build"

echo "==> Building the engine from $ENGINE_SRC for $TRIPLE"
cd "$ENGINE_SRC"
uv run --with pyinstaller pyinstaller \
  --noconfirm --clean --onefile --log-level WARN \
  --name footage-engine \
  --distpath "$HERE/dist" --workpath "$HERE/build" --specpath "$HERE/build" \
  --paths "$ENGINE_SRC" \
  --add-data "$ENGINE_SRC/app/static:app/static" \
  --add-data "$ENGINE_SRC/app/screentext.swift:app" \
  --collect-submodules uvicorn \
  --collect-submodules app \
  --hidden-import python_multipart --hidden-import multipart \
  --collect-submodules yt_dlp --collect-all yt_dlp_ejs \
  "$HERE/run_engine.py"

cp "$HERE/dist/footage-engine" "$OUT/footage-engine-$TRIPLE"
echo "==> $(du -h "$OUT/footage-engine-$TRIPLE" | cut -f1)  $OUT/footage-engine-$TRIPLE"
