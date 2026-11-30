#!/usr/bin/env bash
set -euo pipefail

site=/etc/nginx/sites-enabled/doska
snippet=/etc/nginx/snippets/doska-api.conf
source_snippet="${1:?Path to nginx API snippet required}"
backup=$(mktemp)
cp "$site" "$backup"

restore() {
  cp "$backup" "$site"
  nginx -t && systemctl reload nginx || true
}
trap 'rm -f "$backup" "$source_snippet"' EXIT

install -m 644 "$source_snippet" "$snippet"
python3 - "$site" <<'PY'
from pathlib import Path
import sys

path = Path(sys.argv[1])
config = path.read_text()
include = '    include /etc/nginx/snippets/doska-api.conf;\n\n'
if include not in config:
    marker = '    location / {\n'
    if marker not in config:
        raise SystemExit('Could not find the main location in nginx configuration')
    path.write_text(config.replace(marker, include + marker, 1))
PY

if ! nginx -t || ! systemctl reload nginx; then
  echo 'Nginx update failed; restoring previous configuration.' >&2
  restore
  exit 1
fi

echo 'Nginx API proxy enabled.'
