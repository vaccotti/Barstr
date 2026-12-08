#!/usr/bin/env bash
# Run the Barstr bot from the repository root.
set -euo pipefail
cd "$(dirname "$0")"

if [[ -f venv/bin/activate ]]; then
  # shellcheck disable=SC1091
  source venv/bin/activate
elif [[ -f .venv/bin/activate ]]; then
  # shellcheck disable=SC1091
  source .venv/bin/activate
fi

if [[ -n "${PYTHON:-}" ]]; then
  exec "$PYTHON" main.py "$@"
fi
if command -v python >/dev/null 2>&1; then
  exec python main.py "$@"
fi
exec python3 main.py "$@"
