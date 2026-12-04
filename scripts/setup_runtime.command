#!/bin/zsh
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
source "$root/packaging/runtime.zsh"
requirements="$root/requirements.txt"
runtime="$(studio_runtime_dir "$requirements")"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"

if [[ -f "$runtime/.ready" && -x "$runtime/bin/python" ]]; then
  printf 'Runtime ready: %s\n' "$runtime"
  exit 0
fi

if ! command -v python3.12 >/dev/null; then
  printf '%s\n' 'Install Python 3.12 first (for example: brew install python@3.12).' >&2
  exit 1
fi

mkdir -p "$(dirname "$runtime")"
if ! mkdir "$runtime"; then
  printf 'An incomplete or active setup exists at %s. If setup is not running, move that folder aside before retrying.\n' "$runtime" >&2
  exit 1
fi

python3.12 -m venv "$runtime"
"$runtime/bin/python" -m pip install --disable-pip-version-check --no-cache-dir -r "$requirements"
"$runtime/bin/python" -c 'import fastapi, faster_whisper, uvicorn, webview'
touch "$runtime/.ready"
printf 'Runtime ready: %s\n' "$runtime"
