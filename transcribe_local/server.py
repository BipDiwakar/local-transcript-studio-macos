from __future__ import annotations

import shutil
import tempfile
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .config import DEFAULT_MAX_FILE_MB, ENGINES, LANGUAGES, LIVE_MODELS, QUALITY_PRESETS
from .media import MediaError, analyze_audio, format_duration, human_size, inspect_media, list_audio_input_devices, validate_extension
from .storage import is_model_cached, load_session, load_settings, load_vocab_profiles
from .transcription import is_mlx_available


@dataclass
class UploadedMedia:
    media_id: str
    file_path: Path
    original_name: str
    extension: str
    size_bytes: int
    duration_seconds: float | None
    is_video: bool
    audio_quality: dict[str, Any]


_TEMP_MEDIA = tempfile.TemporaryDirectory(prefix="local_transcript_studio_media-")
TEMP_MEDIA_ROOT = Path(_TEMP_MEDIA.name)
_MEDIA_STORE: dict[str, UploadedMedia] = {}
_STATE_LOCK = threading.Lock()


app = FastAPI(title="Local Transcript Studio", version="2.0.0")
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])


@app.middleware("http")
async def check_request_origin(request: Request, call_next):
    origin = request.headers.get("origin")
    if origin is not None and origin != f"{request.url.scheme}://{request.url.netloc}":
        return JSONResponse({"detail": "This API only accepts same-origin browser requests."}, status_code=403)
    return await call_next(request)


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


def _preset_payload() -> list[dict[str, Any]]:
    items = []
    for label, cfg in QUALITY_PRESETS.items():
        model_name = str(cfg["model"])
        items.append(
            {
                "label": label,
                "model": model_name,
                "beam": int(cfg["beam"]),
                "normalize": bool(cfg["normalize"]),
                "size": str(cfg["size"]),
                "ram_warning": bool(cfg.get("ram_warning", False)),
                "description": str(cfg.get("description", "")),
                "cached": {
                    "faster-whisper": is_model_cached(model_name, "faster-whisper"),
                    "mlx-whisper": is_model_cached(model_name, "mlx-whisper"),
                },
            }
        )
    return items


@app.get("/api/devices")
def audio_devices() -> dict[str, Any]:
    return {"audio_devices": list_audio_input_devices()}


@app.get("/api/bootstrap")
def bootstrap() -> dict[str, Any]:
    settings = load_settings()
    session = load_session()
    mlx_ready = is_mlx_available()
    return {
        "session": session,
        "settings": settings,
        "languages": list(LANGUAGES.keys()),
        "presets": _preset_payload(),
        "engines": [
            {
                "id": eng_id,
                "label": label,
                "available": True if eng_id == "faster-whisper" else mlx_ready,
            }
            for eng_id, label in ENGINES.items()
        ],
        "live_models": [
            {
                "id": model_id,
                "label": label,
                "cached": {
                    "faster-whisper": is_model_cached(model_id, "faster-whisper"),
                    "mlx-whisper": is_model_cached(model_id, "mlx-whisper"),
                },
            }
            for model_id, label in LIVE_MODELS.items()
        ],
        "vocab_profiles": load_vocab_profiles(),
        "max_file_mb": DEFAULT_MAX_FILE_MB,
    }


@app.post("/api/media/upload")
def upload_media(file: UploadFile = File(...)) -> dict[str, Any]:
    filename = Path(file.filename or "recording.wav").name
    try:
        validate_extension(filename)
    except MediaError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    media_id = uuid.uuid4().hex[:12]
    media_dir = TEMP_MEDIA_ROOT / media_id
    media_dir.mkdir(parents=True, exist_ok=True)
    dest = media_dir / filename

    total_bytes = 0
    max_bytes = DEFAULT_MAX_FILE_MB * 1024 * 1024
    try:
        with dest.open("wb") as out:
            while chunk := file.file.read(1024 * 1024):
                total_bytes += len(chunk)
                if total_bytes > max_bytes:
                    raise HTTPException(
                        status_code=413,
                        detail=f"File exceeds local limit of {DEFAULT_MAX_FILE_MB} MB.",
                    )
                out.write(chunk)
    except Exception:
        shutil.rmtree(media_dir, ignore_errors=True)
        raise

    try:
        details = inspect_media(dest, filename)
        quality = analyze_audio(dest)
    except MediaError as exc:
        shutil.rmtree(media_dir, ignore_errors=True)
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    item = UploadedMedia(
        media_id=media_id,
        file_path=dest,
        original_name=details.name,
        extension=details.extension,
        size_bytes=details.size_bytes,
        duration_seconds=details.duration_seconds,
        is_video=details.is_video,
        audio_quality=quality,
    )
    with _STATE_LOCK:
        _MEDIA_STORE[media_id] = item

    return {
        "media_id": media_id,
        "name": item.original_name,
        "extension": item.extension.upper(),
        "size_bytes": item.size_bytes,
        "size_human": human_size(item.size_bytes),
        "duration_seconds": item.duration_seconds,
        "duration_human": format_duration(item.duration_seconds),
        "is_video": item.is_video,
        "audio_quality": item.audio_quality,
        "audio_url": f"/api/media/{media_id}/audio",
    }


@app.get("/api/media/{media_id}/audio")
def stream_media_audio(media_id: str) -> FileResponse:
    with _STATE_LOCK:
        item = _MEDIA_STORE.get(media_id)
    if not item or not item.file_path.is_file():
        raise HTTPException(status_code=404, detail="Media file no longer available.")
    return FileResponse(
        item.file_path,
        filename=item.original_name,
        content_disposition_type="inline",
        headers={"Cache-Control": "no-store"},
    )
