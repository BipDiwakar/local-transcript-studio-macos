#!/bin/zsh
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
output="${1:-$root/dist}"
mkdir -p "$output"
output="$(cd "$output" && pwd)"
name="Local Transcript Studio.app"
destination="$output/$name"

if [[ -e "$destination" || -L "$destination" ]]; then
  printf 'A bundle already exists at %s. Choose a different output folder.\n' "$destination" >&2
  exit 1
fi

stage="$(mktemp -d "$output/.studio-build.XXXXXX")"
trap 'rm -r "$stage"' EXIT
bundle="$stage/$name"
resources="$bundle/Contents/Resources"
project="$resources/app"
mkdir -p "$bundle/Contents/MacOS" "$project/assets" "$project/transcribe_local" "$project/web"

clang -Wall -Wextra -Werror "$root/mac_launcher.c" -o "$bundle/Contents/MacOS/LocalTranscriptStudio"
install -m 644 "$root/packaging/Info.plist" "$bundle/Contents/Info.plist"
install -m 644 "$root/assets/AppIcon.icns" "$resources/AppIcon.icns"
install -m 755 "$root/packaging/launch_app.command" "$resources/launch_app.command"
install -m 644 "$root/packaging/runtime.zsh" "$resources/runtime.zsh"
install -m 644 "$root/desktop_launcher.py" "$root/requirements.txt" "$project/"
install -m 644 "$root/assets/app_logo.png" "$project/assets/"
install -m 644 "$root/transcribe_local/"*.py "$project/transcribe_local/"
install -m 644 "$root/web/index.html" "$root/web/styles.css" "$root/web/app.js" "$project/web/"

plutil -lint "$bundle/Contents/Info.plist"
codesign --force --sign - "$bundle"
codesign --verify --deep --strict "$bundle"
mv -n "$bundle" "$output/"
if [[ -e "$bundle" ]]; then
  printf 'Could not move the build into %s without overwriting a file.\n' "$output" >&2
  exit 1
fi
printf 'Built: %s\n' "$destination"
