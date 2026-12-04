studio_runtime_dir() {
  local digest
  digest="$(shasum -a 256 "$1" | cut -c1-16)"
  printf '%s/Library/Application Support/Local Transcript Studio/runtime-py312-%s-%s\n' \
    "$HOME" "$(uname -m)" "$digest"
}

studio_find_python() {
  local runtime
  if [[ -n "${LTS_RUNTIME_PYTHON:-}" ]]; then
    [[ "$LTS_RUNTIME_PYTHON" = /* && -x "$LTS_RUNTIME_PYTHON" ]] || return 1
    printf '%s\n' "$LTS_RUNTIME_PYTHON"
    return
  fi
  runtime="$(studio_runtime_dir "$1")"
  [[ -f "$runtime/.ready" && -x "$runtime/bin/python" ]] || return 1
  printf '%s\n' "$runtime/bin/python"
}
