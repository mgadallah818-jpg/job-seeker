#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

if [ ! -d ".venv" ]; then
  echo "Creating Python virtual environment..."
  python3 -m venv .venv
  .venv/bin/pip install -r requirements.txt
fi

echo "Starting FastAPI backend on http://127.0.0.1:8000 ..."
.venv/bin/uvicorn backend.api:app --host 127.0.0.1 --port 8000 --reload &
BACKEND_PID=$!

trap 'echo "Stopping backend..."; kill $BACKEND_PID 2>/dev/null || true' EXIT

# Wait until backend /health responds (up to 15s)
for _ in $(seq 1 30); do
  if curl -fsS http://127.0.0.1:8000/health >/dev/null 2>&1; then
    break
  fi
  sleep 0.5
done

echo "Starting Streamlit UI on http://localhost:8501 ..."
.venv/bin/streamlit run app.py --server.port 8501 --server.headless true
