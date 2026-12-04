#!/bin/zsh
set -euo pipefail

resources="$(cd "$(dirname "$0")" && pwd)"
if (( $# == 0 )); then
  umask 077
  log_dir="$HOME/Library/Logs/Local Transcript Studio"
  mkdir -p "$log_dir"
  exec >> "$log_dir/desktop.log" 2>&1
fi
source "$resources/runtime.zsh"
if ! python="$(studio_find_python "$resources/app/requirements.txt")"; then
  printf '%s\n' 'Studio needs its Python runtime. Run scripts/setup_runtime.command from the source checkout.' >&2
  exit 1
fi
exec "$python" -B "$resources/app/desktop_launcher.py" "$@"
