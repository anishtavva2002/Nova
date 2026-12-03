#!/usr/bin/env bash
# Nova setup for Linux/macOS: core CLI + dev tools. Voice/desktop extras are opt-in:
#   bash scripts/setup.sh --voice --desktop
set -euo pipefail
cd "$(dirname "$0")/.."
extras="dev"
for arg in "$@"; do
  case "$arg" in
    --voice) extras="$extras,voice" ;;
    --desktop) extras="$extras,desktop" ;;
    *) echo "Unknown option: $arg" >&2; exit 2 ;;
  esac
done
PY="${PYTHON:-python3}"
"$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' \
  || { echo "Nova requires Python 3.11 or newer." >&2; exit 1; }
"$PY" -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -e ".[${extras}]"
echo
echo "Nova setup complete."
echo "Launch: .venv/bin/nova --unified"
echo "Tests:  .venv/bin/python -m pytest"
