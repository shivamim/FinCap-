#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")"
[ -d .venv ] || python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
echo 'Open http://127.0.0.1:8000 in your browser.'
exec python -m uvicorn app:app --host 127.0.0.1 --port 8000
