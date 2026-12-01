#!/usr/bin/env bash
set -euo pipefail

archive="${1:?API archive path required}"
api_dir="${2:?Existing Docker Compose directory required}"

if [[ ! -f "$archive" || ! -f "$api_dir/compose.yaml" || ! -d "$api_dir/server" ]]; then
  echo 'API archive or existing Compose project was not found. No files were changed.' >&2
  exit 1
fi
command -v docker >/dev/null
command -v curl >/dev/null

stage=$(mktemp -d)
backup=$(mktemp -d)
trap 'rm -rf "$stage" "$backup"; rm -f "$archive" /tmp/activate-api.sh' EXIT
tar -xzf "$archive" -C "$stage"
test -f "$stage/compose.yaml"
test -f "$stage/server/Dockerfile"
test -f "$stage/server/app.py"

cp -a "$api_dir/compose.yaml" "$backup/compose.yaml"
cp -a "$api_dir/server" "$backup/server"
cp -a "$stage/server/." "$api_dir/server/"
cp "$stage/compose.yaml" "$api_dir/compose.yaml"

cd "$api_dir"
healthy=false
if docker compose config -q && docker compose up -d --build api gotenberg; then
  for attempt in {1..30}; do
    if curl -fsS --max-time 2 http://127.0.0.1:8000/api/health >/dev/null \
      && docker compose exec -T api python -c \
        'import os, urllib.request; urllib.request.urlopen(os.environ["GOTENBERG_URL"] + "/health", timeout=2).close()' \
        >/dev/null 2>&1; then
      healthy=true
      break
    fi
    sleep 2
  done
fi

if [[ "$healthy" != true ]]; then
  echo 'API or Gotenberg failed health check; restoring the previous files and container.' >&2
  docker compose stop gotenberg >/dev/null 2>&1 || true
  cp -a "$backup/server/." "$api_dir/server/"
  cp "$backup/compose.yaml" "$api_dir/compose.yaml"
  docker compose up -d --build api || true
  exit 1
fi

echo "API and Gotenberg updated and healthy in $api_dir"
