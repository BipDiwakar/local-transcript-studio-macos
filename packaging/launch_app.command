#!/bin/zsh
set -euo pipefail

resources="$(cd "$(dirname "$0")" && pwd)"
source "$resources/runtime.zsh"
if ! python="$(studio_find_python "$resources/app/requirements.txt")"; then
  printf '%s\n' 'Studio needs its Python runtime. Run scripts/setup_runtime.command from the source checkout.' >&2
  exit 1
fi
exec "$python" -B "$resources/app/desktop_launcher.py" "$@"
