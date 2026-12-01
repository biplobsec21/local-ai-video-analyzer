#!/usr/bin/env bash
# Start Footage Analyzer and open it in your browser.   PORT=9000 ./scripts/start.sh to change the port.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PORT="${PORT:-8765}"

# Make sure Ollama is running (the app also shows its status in the sidebar).
if ! curl -s http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
  brew services start ollama >/dev/null 2>&1 || (ollama serve >/dev/null 2>&1 &)
fi

( sleep 2; open "http://127.0.0.1:$PORT" 2>/dev/null || xdg-open "http://127.0.0.1:$PORT" 2>/dev/null || true ) &
echo "Footage Analyzer: http://127.0.0.1:$PORT  (Ctrl+C to stop)"
cd "$ROOT"
exec uv run uvicorn app.main:app --host 127.0.0.1 --port "$PORT"
