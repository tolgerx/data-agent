# Stage 1: Build Vite/React frontend cleanly on native arch (arm64 / amd64)
FROM node:22-slim AS web-builder
WORKDIR /app/web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

# Build the patched SQLite library used by the web runtime only.
FROM python:3.12-slim-trixie AS sqlite-builder
WORKDIR /build
RUN apt-get update \
    && apt-get install -y --no-install-recommends gcc libc6-dev \
    && rm -rf /var/lib/apt/lists/*
RUN python -c 'import hashlib, io, urllib.request, zipfile; blob = urllib.request.urlopen("https://sqlite.org/2026/sqlite-amalgamation-3550000.zip", timeout=60).read(); assert hashlib.sha3_256(blob).hexdigest() == "d1ae05ff834bde94ce8d795034d3727ea12fae09711b96703539ba580b824214"; zipfile.ZipFile(io.BytesIO(blob)).extractall()' \
    && gcc -O2 -fPIC -shared -DSQLITE_ENABLE_COLUMN_METADATA \
        -Wl,-soname,libsqlite3.so.0 -o /build/libsqlite3.so.0 \
        sqlite-amalgamation-3550000/sqlite3.c -lm -pthread

# Minimal Python runtime serving API + built static UI.
FROM python:3.12-slim-trixie AS runtime
ARG DATAAGENT_UID=1000
ARG DATAAGENT_GID=1000
WORKDIR /app
COPY --from=sqlite-builder /build/libsqlite3.so.0 /opt/sqlite/libsqlite3.so.0
ENV LD_LIBRARY_PATH=/opt/sqlite
RUN python -c 'import sqlite3; assert sqlite3.sqlite_version == "3.55.0"' \
    && groupadd --gid "$DATAAGENT_GID" dataagent \
    && useradd --no-create-home --uid "$DATAAGENT_UID" --gid "$DATAAGENT_GID" dataagent \
    && install -d -m 0700 -o dataagent -g dataagent /app/state \
    && install -m 0600 -o dataagent -g dataagent /dev/null /app/state/.initialized

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY src/ ./src/
COPY configs/ ./configs/
COPY experiments/agent_cases_v1.jsonl ./experiments/agent_cases_v1.jsonl
COPY --from=web-builder /app/web/dist ./web/dist

ENV PYTHONPATH=/app/src \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

USER dataagent
EXPOSE 8765

CMD ["python", "-X", "utf8", "-m", "dataagent", "serve", "--host", "0.0.0.0", "--port", "8765"]
