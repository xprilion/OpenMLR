#!/bin/bash
# Run the built app with the host's local models and LaTeX tools.
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo_root"
export PATH="$repo_root/backend/.venv/bin:/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

if [[ ! -f frontend/dist/index.html ]]; then
  echo "Build the frontend before starting the service." >&2
  exit 1
fi

exec "$repo_root/backend/.venv/bin/python" -m uvicorn openmlr.app:app \
  --app-dir "$repo_root/backend" \
  --host "${OPENMLR_BIND_ADDRESS:-127.0.0.1}" \
  --port "${OPENMLR_PORT:-3000}"
