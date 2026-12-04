#!/bin/zsh
set -euo pipefail

root="$(cd "$(dirname "$0")" && pwd)"
source "$root/packaging/runtime.zsh"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"

if [[ -z "${LTS_RUNTIME_PYTHON:-}" && -x "$root/.venv/bin/python" ]]; then
  python="$root/.venv/bin/python"
elif ! python="$(studio_find_python "$root/requirements.txt")"; then
  printf '%s\n' 'Run zsh scripts/setup_runtime.command to prepare the Studio runtime.' >&2
  exit 1
fi

exec "$python" -B "$root/desktop_launcher.py" "$@"
