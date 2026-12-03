#!/usr/bin/env bash
# Regenerate requirements.lock with exact, hashed versions (needs network; run on your machine or via the
# "Update lockfile" GitHub workflow). Requires: pip install uv
set -euo pipefail
cd "$(dirname "$0")/.."
uv pip compile pyproject.toml --extra dev --extra desktop --extra voice \
  --python-version 3.12 --generate-hashes -o requirements.lock
echo "Wrote requirements.lock. Install reproducibly with: pip install --require-hashes -r requirements.lock"
