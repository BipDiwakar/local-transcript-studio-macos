from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import MLX_MODEL_REPOS, QUALITY_PRESETS


APP_SUPPORT_DIR = Path.home() / "Library" / "Application Support" / "Local Transcript Studio"
SESSION_PATH = APP_SUPPORT_DIR / "session.json"
VOCAB_PATH = APP_SUPPORT_DIR / "vocabulary_profiles.json"
SETTINGS_PATH = APP_SUPPORT_DIR / "settings.json"
PROJECTS_DIR = APP_SUPPORT_DIR / "projects"
EXPORT_DIR = Path.home() / "Downloads" / "Local Transcript Studio Exports"

DEFAULT_SETTINGS: dict[str, str] = {
    "engine": "faster-whisper",
    "language_label": "English",
    "quality_label": "Balanced",
    "live_model": "small",
    "mic_device_index": "0",
}

_MODEL_SCAN_CACHE: dict[str, Any] = {"ts": 0.0, "entries": []}
_MODEL_SCAN_TTL_SECONDS = 10.0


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


def huggingface_cache_dir() -> Path:
    from huggingface_hub.constants import HF_HUB_CACHE

    return Path(HF_HUB_CACHE)


def directory_size(path: Path) -> int:
    if not path.exists():
        return 0
    total = 0
    seen: set[tuple[int, int]] = set()
    for item in path.rglob("*"):
        try:
            if item.is_symlink() or not item.is_file():
                continue
            stat = item.stat()
            identity = (stat.st_dev, stat.st_ino)
            if identity not in seen:
                seen.add(identity)
                total += stat.st_size
        except OSError:
            continue
    return total


def runtime_size(support_dir: Path) -> int:
    if not support_dir.is_dir():
        return 0
    return sum(
        directory_size(folder)
        for folder in support_dir.iterdir()
        if (folder.name == "runtime" or folder.name.startswith("runtime-py312-"))
        and not folder.is_symlink() and folder.is_dir()
    )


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


def load_vocab_profiles() -> dict[str, str]:
    raw = _read_json(VOCAB_PATH, {})
    if not isinstance(raw, dict):
        return {}
    return {str(k): str(v) for k, v in raw.items() if str(k).strip()}


def save_vocab_profile(name: str, terms: str) -> dict[str, str]:
    clean_name = name.strip()
    clean_terms = terms.strip()
    if not clean_name or not clean_terms:
        return load_vocab_profiles()
    profiles = load_vocab_profiles()
    profiles[clean_name] = clean_terms
    _atomic_write_json(VOCAB_PATH, profiles)
    return profiles


def delete_vocab_profile(name: str) -> dict[str, str]:
    profiles = load_vocab_profiles()
    if name in profiles:
        profiles.pop(name)
        _atomic_write_json(VOCAB_PATH, profiles)
    return profiles


def project_path(name: str) -> Path:
    return PROJECTS_DIR / f"{safe_download_stem(name)}.json"


def list_projects() -> list[dict[str, Any]]:
    PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
    projects: list[dict[str, Any]] = []
    for path in PROJECTS_DIR.glob("*.json"):
        payload = _read_json(path, {})
        if not isinstance(payload, dict):
            payload = {}
        transcript_text = str(payload.get("transcript_text") or "")
        segments = payload.get("segments") or []
        projects.append(
            {
                "file": path.name,
                "name": str(payload.get("name") or path.stem),
                "saved_at": str(payload.get("saved_at") or ""),
                "source_filename": str(payload.get("source_filename") or ""),
                "selected_language_label": str(payload.get("selected_language_label") or "English"),
                "word_count": len(transcript_text.split()) if transcript_text.strip() else 0,
                "segment_count": len(segments) if isinstance(segments, list) else 0,
                "preview": transcript_text[:160].replace("\n", " ").strip(),
            }
        )
    return sorted(projects, key=lambda item: item["saved_at"], reverse=True)


def save_project(name: str, data: dict[str, Any]) -> dict[str, Any]:
    PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
    source_name = Path(str(data.get("source_filename") or "")).stem
    project_name = name.strip() or source_name or "Untitled Transcript"
    payload = {
        "name": project_name,
        "saved_at": datetime.now().isoformat(timespec="seconds"),
        "transcript_text": str(data.get("transcript_text", "")),
        "source_filename": str(data.get("source_filename", "")),
        "selected_language_label": str(data.get("selected_language_label", "English")),
        "segments": list(data.get("segments") or []),
        "key_terms": str(data.get("key_terms", "")),
        "notes_text": str(data.get("notes_text", "")),
    }
    path = project_path(project_name)
    _atomic_write_json(path, payload)
    return {"file": path.name, "path": str(path), **payload}


def load_project(project_file: str) -> dict[str, Any]:
    safe_name = Path(project_file).name
    path = PROJECTS_DIR / safe_name
    if not path.exists():
        path = project_path(project_file)
    if not path.exists():
        raise FileNotFoundError(f"Project not found: {project_file}")
    payload = _read_json(path, {})
    if not isinstance(payload, dict):
        raise ValueError(f"Invalid project file: {project_file}")
    return {"file": path.name, "name": payload.get("name") or path.stem, **payload}


def rename_project(project_file: str, new_name: str) -> dict[str, Any]:
    clean_name = new_name.strip()
    if not clean_name:
        raise ValueError("Project name cannot be empty.")
    safe_name = Path(project_file).name
    old_path = PROJECTS_DIR / safe_name
    if not old_path.exists():
        raise FileNotFoundError(f"Project not found: {project_file}")

    payload = _read_json(old_path, {})
    if not isinstance(payload, dict):
        payload = {}
    payload["name"] = clean_name
    payload["saved_at"] = datetime.now().isoformat(timespec="seconds")

    new_path = project_path(clean_name)
    if new_path != old_path and new_path.exists():
        raise FileExistsError(new_path.name)
    _atomic_write_json(new_path, payload)
    if new_path.resolve() != old_path.resolve() and old_path.exists():
        old_path.unlink()
    return {"file": new_path.name, **payload}


def delete_project(project_file: str) -> bool:
    safe_name = Path(project_file).name
    path = PROJECTS_DIR / safe_name
    if path.exists():
        path.unlink()
        return True
    return False


def _has_complete_weights(repo_dir: Path, engine: str) -> bool:
    snapshots = repo_dir / "snapshots"
    if not snapshots.exists():
        return False
    if engine == "faster-whisper":
        required, target_names = ("config.json", "tokenizer.json"), ("model.bin",)
    else:
        required, target_names = ("config.json",), ("weights.npz", "model.safetensors", "weights.safetensors")
    for snap in snapshots.iterdir():
        if not snap.is_dir():
            continue
        try:
            if all((snap / name).stat().st_size > 0 for name in required) and any(
                (snap / name).is_file() and (snap / name).stat().st_size > 1024 * 1024
                for name in target_names
            ):
                return True
        except OSError:
            continue
    return False


def invalidate_model_cache_scan() -> None:
    _MODEL_SCAN_CACHE["ts"] = 0.0
    _MODEL_SCAN_CACHE["entries"] = []


def model_cache_entries(*, force_refresh: bool = False) -> list[dict[str, Any]]:
    now = time.monotonic()
    if not force_refresh and (now - float(_MODEL_SCAN_CACHE["ts"])) < _MODEL_SCAN_TTL_SECONDS:
        return list(_MODEL_SCAN_CACHE["entries"])

    hf_dir = huggingface_cache_dir()
    if not hf_dir.exists():
        return []

    labels_by_model = {str(preset["model"]): label for label, preset in QUALITY_PRESETS.items()}
    mlx_model_by_repo_dir = {
        f"models--{repo.replace('/', '--')}": model for model, repo in MLX_MODEL_REPOS.items()
    }

    entries: list[dict[str, Any]] = []
    fw_prefix = "models--Systran--faster-whisper-"

    for path in hf_dir.iterdir():
        if not path.is_dir():
            continue
        name = path.name
        engine: str | None = None
        model_name: str | None = None

        if name.startswith(fw_prefix):
            engine = "faster-whisper"
            model_name = name.removeprefix(fw_prefix)
        elif name == "models--mobiuslabsgmbh--faster-whisper-large-v3-turbo":
            engine = "faster-whisper"
            model_name = "large-v3-turbo"
        elif name in mlx_model_by_repo_dir:
            engine = "mlx-whisper"
            model_name = mlx_model_by_repo_dir[name]

        if not engine or not model_name:
            continue

        entries.append(
            {
                "id": name,
                "label": labels_by_model.get(model_name, model_name),
                "model": model_name,
                "engine": engine,
                "path": str(path),
                "size": directory_size(path),
                "complete": _has_complete_weights(path, engine),
            }
        )

    entries.sort(key=lambda item: int(item["size"]), reverse=True)
    _MODEL_SCAN_CACHE["ts"] = now
    _MODEL_SCAN_CACHE["entries"] = entries
    return list(entries)


def is_model_cached(model_name: str, engine: str = "faster-whisper") -> bool:
    for entry in model_cache_entries():
        if entry["model"] == model_name and entry["engine"] == engine and entry["complete"]:
            return True
    return False


def remove_cached_model(repo_dir_name: str) -> bool:
    safe_name = Path(repo_dir_name).name
    target = huggingface_cache_dir() / safe_name
    if not safe_name or safe_name != repo_dir_name or target.is_symlink() or not target.is_dir():
        return False
    shutil.rmtree(target)
    invalidate_model_cache_scan()
    return True
