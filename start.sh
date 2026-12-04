#!/usr/bin/env bash
# One-command launcher: creates a venv on first run, installs deps, starts the server.
set -e
cd "$(dirname "$0")"

command -v ffmpeg >/dev/null || { echo "ffmpeg not found. Install it: brew install ffmpeg"; exit 1; }

# The venv lives OUTSIDE the project folder on purpose. If this project sits in ~/Documents with iCloud
# "Optimize Mac Storage" on, macOS evicts the venv's thousands of files and every import then waits on a
# download (startup/transcription hangs for minutes). Override with VENV_DIR=... if you like.
VENV="${VENV_DIR:-$HOME/.venvs/ai_video_analyzer}"

if [ ! -x "$VENV/bin/python" ]; then
  mkdir -p "$(dirname "$VENV")"
  python3 -m venv "$VENV"
fi
"$VENV/bin/pip" install -q -r requirements.txt

[ -f .env ] || { cp .env.example .env; echo "Created .env - add your API key to it, then re-run ./start.sh"; exit 0; }

echo "Open http://127.0.0.1:8000"
exec "$VENV/bin/uvicorn" app.main:app --host 127.0.0.1 --port 8000
