# Stage 1: Build Vite/React frontend cleanly on native arch (arm64 / amd64)
FROM node:22-slim AS web-builder
WORKDIR /app/web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

# Stage 2: Minimal Python runtime serving API + built static UI
FROM python:3.12-slim AS runtime
WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY src/ ./src/
COPY configs/ ./configs/
COPY experiments/agent_cases_v1.jsonl ./experiments/agent_cases_v1.jsonl
COPY --from=web-builder /app/web/dist ./web/dist

ENV PYTHONPATH=/app/src \
    PYTHONUNBUFFERED=1

EXPOSE 8765

CMD ["python", "-X", "utf8", "-m", "dataagent", "serve", "--host", "0.0.0.0", "--port", "8765"]
