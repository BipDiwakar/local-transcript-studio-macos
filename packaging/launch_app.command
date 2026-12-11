#!/bin/zsh
set -euo pipefail

resources="$(cd "$(dirname "$0")" && pwd)"
if [[ -f "$resources/preview" ]]; then
  export LTS_PROFILE=preview
  profile="$HOME/Library/Application Support/Transcript Studio Upgrade Preview"
  export HF_HOME="$profile/huggingface"
  export HF_HUB_CACHE="$HF_HOME/hub"
  log_dir="$profile/logs"
else
  unset LTS_PROFILE
  log_dir="$HOME/Library/Logs/Local Transcript Studio"
fi
if (( $# == 0 )); then
  umask 077
  mkdir -p "$log_dir"
  exec >> "$log_dir/desktop.log" 2>&1
fi
source "$resources/runtime.zsh"
if ! python="$(studio_find_python "$resources/app/requirements.txt")"; then
  printf '%s\n' 'Studio needs its Python runtime. Run scripts/setup_runtime.command from the source checkout.' >&2
  exit 1
fi
exec "$python" -B "$resources/app/desktop_launcher.py" "$@"
