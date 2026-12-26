#!/usr/bin/env bash
set -euo pipefail

cd "$(git rev-parse --show-toplevel)"
previous_image=$(docker inspect -f '{{.Image}}' dataagent 2>/dev/null || true)
previous_revision=$(docker inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' dataagent 2>/dev/null || true)
if [[ -z "$previous_revision" || "$previous_revision" == "<no value>" ]]; then
    previous_revision=${DATAAGENT_PREVIOUS_REVISION:-}
fi
git pull --ff-only

DATAAGENT_UID=$(id -u)
DATAAGENT_GID=$(id -g)
DATAAGENT_REVISION=$(git rev-parse HEAD)
DATAAGENT_IMAGE="dataagent:$(git rev-parse --short=12 HEAD)"
export DATAAGENT_UID DATAAGENT_GID DATAAGENT_IMAGE DATAAGENT_REVISION

docker compose build --pull dataagent

if [[ -n "$previous_image" ]]; then
    rollback_image="dataagent:rollback-${previous_image#sha256:}"
    docker image tag "$previous_image" "$rollback_image"
fi

app_update=(docker compose up -d --no-build --pull never --no-deps --wait --wait-timeout 90 dataagent)
if "${app_update[@]}"; then
    docker compose ps dataagent
    exit 0
fi

if [[ -z "$previous_image" ]]; then
    printf >&2 'Deployment failed. No previous DataAgent image was available.\n'
    exit 1
fi

printf >&2 'Deployment failed. Restoring the previous DataAgent image using the current Compose configuration.\n'
if DATAAGENT_IMAGE="$rollback_image" DATAAGENT_REVISION="$previous_revision" "${app_update[@]}"; then
    printf >&2 'The previous DataAgent image is healthy.\n'
else
    printf >&2 'The previous DataAgent image could not be restored to a healthy state.\n'
fi
exit 1
