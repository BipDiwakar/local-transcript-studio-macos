from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

APP_SUPPORT_DIR = Path.home() / "Library" / "Application Support" / "Local Transcript Studio"
SESSION_PATH = APP_SUPPORT_DIR / "session.json"
SETTINGS_PATH = APP_SUPPORT_DIR / "settings.json"
RUNTIME_DIR = APP_SUPPORT_DIR / "runtime"
EXPORT_DIR = Path.home() / "Downloads" / "Local Transcript Studio Exports"

DEFAULT_SETTINGS: dict[str, str] = {
    "engine": "faster-whisper",
    "language_label": "English",
    "quality_label": "Balanced",
    "live_model": "small",
    "mic_device_index": "0",
}


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(payload, ensure_ascii=False, indent=2)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.stem}-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(data)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def safe_download_stem(filename: str) -> str:
    stem = Path(filename).stem or "transcription"
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", stem).strip("-._")
    return cleaned or "transcription"


def export_folder() -> Path:
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    return EXPORT_DIR


def export_path(filename: str, extension: str) -> Path:
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return export_folder() / f"{safe_download_stem(filename)}-{timestamp}.{extension}"


def load_session() -> dict[str, Any]:
    raw = _read_json(SESSION_PATH, {})
    if not isinstance(raw, dict):
        return {}
    transcript_text = str(raw.get("transcript_text") or "")
    if not transcript_text.strip():
        # Normalize broken/stale sessions that have orphaned segments or project names without text.
        return {
            "transcript_text": "",
            "source_filename": "",
            "selected_language_label": str(raw.get("selected_language_label") or "English"),
            "segments": [],
            "key_terms": str(raw.get("key_terms") or ""),
            "project_name": "",
            "current_project_file": "",
            "notes_text": "",
        }
    return raw


def save_session(payload: dict[str, Any]) -> dict[str, Any]:
    merged = {
        "transcript_text": str(payload.get("transcript_text", "")),
        "source_filename": str(payload.get("source_filename", "")),
        "selected_language_label": str(payload.get("selected_language_label", "English")),
        "segments": list(payload.get("segments") or []),
        "key_terms": str(payload.get("key_terms", "")),
        "project_name": str(payload.get("project_name", "")),
        "current_project_file": str(payload.get("current_project_file", "")),
        "notes_text": str(payload.get("notes_text", "")),
    }
    _atomic_write_json(SESSION_PATH, merged)
    return merged


def clear_session() -> None:
    if SESSION_PATH.exists():
        SESSION_PATH.unlink()


def load_settings() -> dict[str, str]:
    raw = _read_json(SETTINGS_PATH, {})
    merged = dict(DEFAULT_SETTINGS)
    if isinstance(raw, dict):
        for key, default_val in DEFAULT_SETTINGS.items():
            val = raw.get(key)
            if isinstance(val, str) and val.strip():
                merged[key] = val.strip()
            else:
                merged[key] = default_val
    return merged


def save_settings(updates: dict[str, str]) -> dict[str, str]:
    current = load_settings()
    for key in DEFAULT_SETTINGS:
        if key in updates and isinstance(updates[key], str) and updates[key].strip():
            current[key] = updates[key].strip()
    _atomic_write_json(SETTINGS_PATH, current)
    return current
