#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
if [[ ! -f .env ]]; then echo "Copy .env.example to .env and configure secrets first."; exit 1; fi
command -v python3 >/dev/null 2>&1 || { echo "Python 3.12+ is required."; exit 1; }
python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)' || { echo "Python 3.12+ is required by the pinned runtime dependencies (including Starlette 1.10)."; exit 1; }
[[ -f VERSION ]] || { echo "VERSION file is missing."; exit 1; }
REACT_RELEASE_VERSION="$(tr -d '\r\n' < VERSION)"
[[ -n "$REACT_RELEASE_VERSION" ]] || { echo "VERSION file is empty."; exit 1; }
python3 scripts/setup_windows_env.py --mode local
REACT_BUILD_VERSION=""
[[ -f app/static/react/.bankservices-build-version ]] && REACT_BUILD_VERSION="$(cat app/static/react/.bankservices-build-version)"
[[ -f app/static/react/index.html ]] || REACT_BUILD_VERSION=""
if [[ "$REACT_BUILD_VERSION" != "$REACT_RELEASE_VERSION" ]]; then
  command -v node >/dev/null 2>&1 || { echo "Node.js 20+ is required to build the React interface."; exit 1; }
  command -v npm >/dev/null 2>&1 || { echo "npm is required to build the React interface."; exit 1; }
  echo "Installing React dependencies and building the single-page interface..."
  (
    cd frontend
    if [[ -f package-lock.json ]]; then
      npm ci --no-audit --no-fund
    else
      npm install --no-audit --no-fund
    fi
    npm run build
  )
  printf '%s\n' "$REACT_RELEASE_VERSION" > app/static/react/.bankservices-build-version
fi
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
APP_HOST="$(sed -n 's/^BANKSERVICES_BIND_ADDRESS=//p' .env | tail -n 1)"
APP_HOST="${APP_HOST:-127.0.0.1}"
APP_PORT="$(sed -n 's/^BANKSERVICES_HOST_PORT=//p' .env | tail -n 1)"
APP_PORT="${APP_PORT:-8000}"
python -m uvicorn app.main:app --host "$APP_HOST" --port "$APP_PORT" --limit-concurrency 80 --backlog 1024 --timeout-keep-alive 5 --timeout-graceful-shutdown 30
