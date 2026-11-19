#!/usr/bin/env bash
# Usage: ./run.sh            (optional: export GOOGLE_MAPS_API_KEY=... for Google Maps + live Weather API)
set -e
cd "$(dirname "$0")/backend"
pip install -q -r requirements.txt
exec python3 -m uvicorn app.main:app --host 0.0.0.0 --port 8000
