#!/bin/zsh
set -euo pipefail

resources="$(cd "$(dirname "$0")" && pwd)"
runtime="${LTS_RUNTIME_PYTHON:-$HOME/Library/Application Support/Local Transcript Studio/runtime/bin/python}"
if [[ ! -x "$runtime" ]]; then
  printf '%s\n' 'Studio needs its Python runtime before it can open.' >&2
  exit 1
fi
exec "$runtime" -B "$resources/app/desktop_launcher.py" "$@"
