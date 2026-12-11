#!/bin/zsh
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
source "$root/packaging/runtime.zsh"
if ! python="$(studio_find_python "$root/requirements.txt")"; then
  printf '%s\n' 'Set up the Studio runtime first with zsh scripts/setup_runtime.command.' >&2
  exit 1
fi

"$python" -m pip install --disable-pip-version-check --no-cache-dir -r "$root/requirements-live.txt"
"$python" -c 'import sentencepiece'
