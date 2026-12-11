#!/bin/zsh
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$root"
python="${1:-python3.12}"
scratch="$(mktemp -d)"
trap 'rm -r "$scratch"' EXIT

export HOME="$scratch/home"
export HF_HOME="$HOME/.cache/huggingface"
export HF_HUB_CACHE="$HF_HOME/hub"
export HF_HUB_OFFLINE=1
mkdir -p "$HOME"

"$python" -B scripts/check_setup.py
node --check web/app.js
"$python" -B -m pytest -q -p no:cacheprovider
zsh scripts/build_macos_app.command "$scratch/dist"
"$python" -B scripts/smoke_macos.py "$scratch/dist/Local Transcript Studio.app"
zsh scripts/build_macos_app.command --preview "$scratch/dist"
"$python" -B scripts/smoke_macos.py "$scratch/dist/Transcript Studio Upgrade Preview.app"
