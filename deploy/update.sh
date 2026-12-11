#!/usr/bin/env bash
set -euo pipefail

git pull --ff-only
docker compose up -d --build --remove-orphans
docker compose exec -T caddy caddy reload --config /etc/caddy/Caddyfile || true
docker image prune -f
