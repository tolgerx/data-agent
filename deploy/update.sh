#!/usr/bin/env bash
set -euo pipefail

cd "$(git rev-parse --show-toplevel)"
root=$PWD
previous_image=$(docker inspect -f '{{.Image}}' dataagent 2>/dev/null || true)
previous_revision=$(docker inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' dataagent 2>/dev/null || true)
if [[ -z "$previous_revision" || "$previous_revision" == "<no value>" ]]; then
    previous_revision=${DATAAGENT_PREVIOUS_REVISION:-$(git rev-parse HEAD)}
fi
git pull --ff-only

DATAAGENT_UID=$(id -u)
DATAAGENT_GID=$(id -g)
DATAAGENT_REVISION=$(git rev-parse HEAD)
DATAAGENT_IMAGE="dataagent:$(git rev-parse --short=12 HEAD)"
export DATAAGENT_UID DATAAGENT_GID DATAAGENT_IMAGE DATAAGENT_REVISION

docker compose build --pull dataagent

rollback_dir=$(mktemp -d)
trap 'rm -f "$rollback_dir/compose.yml" "$rollback_dir/image.yml"; rmdir "$rollback_dir"' EXIT
if [[ -n "$previous_image" ]]; then
    rollback_image="dataagent:rollback-$(date +%s)"
    docker image tag "$previous_image" "$rollback_image"
    git show "$previous_revision:docker-compose.yml" > "$rollback_dir/compose.yml"
    printf 'services:\n  dataagent:\n    image: %s\n' "$rollback_image" > "$rollback_dir/image.yml"
fi

if docker compose up -d --no-build --wait --wait-timeout 90; then
    docker compose ps
    exit 0
fi

printf >&2 'Deployment failed. Attempting to restore the previous service image.\n'
if [[ -n "$previous_image" ]]; then
    rollback=(docker compose --project-directory "$root" -f "$rollback_dir/compose.yml" -f "$rollback_dir/image.yml")
    export DATAAGENT_REVISION="$previous_revision"
    "${rollback[@]}" up -d --no-build --wait --wait-timeout 90 || true
fi
exit 1
