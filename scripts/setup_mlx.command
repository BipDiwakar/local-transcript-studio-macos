#!/bin/zsh
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
source "$root/packaging/runtime.zsh"
if [[ "$(uname -s)" != Darwin || "$(uname -m)" != arm64 ]]; then
  printf '%s\n' 'Optional MLX acceleration requires an Apple Silicon Mac.' >&2
  exit 1
fi
if ! python="$(studio_find_python "$root/requirements.txt")"; then
  printf '%s\n' 'Set up the base runtime first with zsh scripts/setup_runtime.command.' >&2
  exit 1
fi
"$python" -m pip install --disable-pip-version-check --no-cache-dir -r "$root/requirements-mlx.txt"
"$python" -c 'import mlx.core as mx, mlx_whisper; assert mx.metal.is_available()'
