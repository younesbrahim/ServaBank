# syntax=docker/dockerfile:1.7
# Build the React/TypeScript SPA and place its static assets inside FastAPI.
FROM node:22-alpine AS frontend-build
WORKDIR /workspace
COPY VERSION ./VERSION
COPY frontend/ ./frontend/
WORKDIR /workspace/frontend
RUN --mount=type=cache,id=bankservices-npm,target=/root/.npm \
    set -eu; \
    if [ -f package-lock.json ]; then \
      npm ci --no-audit --no-fund --fetch-retries=5 --fetch-retry-mintimeout=20000 --fetch-retry-maxtimeout=120000 --fetch-timeout=300000; \
    else \
      npm install --no-audit --no-fund --fetch-retries=5 --fetch-retry-mintimeout=20000 --fetch-retry-maxtimeout=120000 --fetch-timeout=300000; \
    fi; \
    npm run build

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY VERSION ./VERSION
COPY requirements.txt .
# Use the canonical PyPI index explicitly and retry transient CDN/DNS failures.
# Production does not use Uvicorn reload or WebSockets, so requirements.txt keeps
# Uvicorn's minimal HTTP runtime instead of downloading optional native extras
# such as uvloop, watchfiles, httptools and websockets. Keep TLS and artifact
# integrity verification enabled; never bypass PyPI's published hashes.
RUN python -m pip install --isolated --disable-pip-version-check --no-cache-dir --only-binary=:all: \
    --index-url https://pypi.org/simple --retries 20 --timeout 180 \
    -r requirements.txt && python -m pip check
COPY app ./app
COPY scripts ./scripts
COPY --from=frontend-build /workspace/app/static/react ./app/static/react
RUN python -m compileall -q app scripts && mkdir -p /app/data /app/backups && useradd --create-home --uid 10001 bankapp && chown -R bankapp:bankapp /app
USER bankapp
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health/ready', timeout=3)" || exit 1
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--limit-concurrency", "80", "--backlog", "1024", "--timeout-keep-alive", "5", "--timeout-graceful-shutdown", "30"]
