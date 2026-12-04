#!/usr/bin/env bash
# One-command launcher: creates a venv on first run, installs deps, starts the server.
set -e
cd "$(dirname "$0")"

command -v ffmpeg >/dev/null || { echo "ffmpeg not found. Install it: brew install ffmpeg"; exit 1; }

if [ ! -d .venv ]; then
  python3 -m venv .venv
fi
.venv/bin/pip install -q -r requirements.txt

[ -f .env ] || { cp .env.example .env; echo "Created .env - add your API key to it, then re-run ./start.sh"; exit 0; }

echo "Open http://127.0.0.1:8000"
exec .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
