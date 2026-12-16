#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

if [ ! -d ".venv" ]; then
  echo "Creating Python virtual environment..."
  python3 -m venv .venv
  .venv/bin/pip install -r requirements.txt
fi

echo "Starting FastAPI backend on http://127.0.0.1:8000 ..."
.venv/bin/uvicorn backend.api:app --host 127.0.0.1 --port 8000 &
BACKEND_PID=$!

trap 'echo "Stopping backend..."; kill $BACKEND_PID 2>/dev/null || true' EXIT

sleep 2
echo "Starting Streamlit UI on http://localhost:8501 ..."
.venv/bin/streamlit run app.py --server.port 8501
