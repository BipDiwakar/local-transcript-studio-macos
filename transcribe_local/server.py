from __future__ import annotations

import asyncio
import errno
import hashlib
import logging
import math
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, File, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, StrictBool, ValidationError
from starlette.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import cloud
from .config import DEFAULT_MAX_FILE_MB, EFFICIENCY_ENGINE, ENGINES, LANGUAGES, LIVE_MODELS, QUALITY_PRESETS
from .exporters import docx_bytes, pdf_bytes, srt_bytes, txt_bytes, vtt_bytes
from .formatting import cleanup_transcript, meeting_notes, refine_transcript_format, reliability_warnings, timestamped_text
from .live import LiveTranscriber
from .live_translation import DIRECTIONS, LocalTranslator, runtime_available as translation_runtime_available
from .profile import APP_TITLE
from .media import (
    MediaError,
    analyze_audio,
    extract_audio,
    format_duration,
    human_size,
    inspect_media,
    list_audio_input_devices,
    probe_audio_stream,
    validate_extension,
)
from .storage import (
    APP_SUPPORT_DIR,
    clear_session,
    delete_project,
    delete_vocab_profile,
    directory_size,
    export_folder,
    export_path,
    huggingface_cache_dir,
    invalidate_model_cache_scan,
    list_projects,
    load_project,
    load_session,
    load_settings,
    load_vocab_profiles,
    model_cache_entries,
    remove_cached_model,
    runtime_size,
    rename_project,
    save_project,
    save_session,
    save_settings,
    save_vocab_profile,
)
from .transcription import (
    CancelledTranscriptionError,
    build_hotwords,
    build_initial_prompt,
    clear_model_cache,
    mlx_runtime_installed,
    transcribe_audio,
)


_LOG = logging.getLogger(__name__)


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


@dataclass
class TranscriptionJob:
    job_id: str
    status: str = "running"
    progress: float = 0.0
    stage: str = "Preparing audio"
    started_at: float = field(default_factory=time.perf_counter)
    elapsed_sec: float = 0.0
    error: str | None = None
    result: dict[str, Any] | None = None
    cancel_event: threading.Event = field(default_factory=threading.Event)


_TEMP_MEDIA = tempfile.TemporaryDirectory(prefix="local_transcript_studio_media-")
TEMP_MEDIA_ROOT = Path(_TEMP_MEDIA.name)
_MEDIA_STORE: dict[str, UploadedMedia] = {}
_JOBS: dict[str, TranscriptionJob] = {}
_CLOUD_CHECKPOINTS: dict[tuple, dict[int, dict]] = {}
_STATE_LOCK = threading.Lock()
_PROJECTS_LOCK = threading.Lock()
_VOCAB_LOCK = threading.Lock()
_TRANSLATION_DOWNLOAD = threading.Lock()
_INFERENCE_SLOT = threading.Lock()
_TERMINAL_STATES = {"completed", "cancelled", "failed"}
_MAX_RECENT_JOBS = 12
_LIVE_TRANSLATION_STOP_GRACE_SEC = 2.0


class TranscribeRequest(BaseModel):
    media_id: str
    language_label: str = "English"
    quality_label: str = "Balanced"
    engine: str = "faster-whisper"
    key_terms: str = ""
    normalize: bool | None = None
    mode: Literal["offline", "online"] = "offline"
    cloud_model: str = cloud.MODELS[0]
    upload_consent: StrictBool = False


class TranslationDownloadPayload(BaseModel):
    source: Literal["pt", "en"]


class SessionPayload(BaseModel):
    transcript_text: str = ""
    source_filename: str = ""
    selected_language_label: str = "English"
    segments: list[dict[str, Any]] = []
    key_terms: str = ""
    project_name: str = ""
    current_project_file: str = ""
    notes_text: str = ""


class TextTransformPayload(BaseModel):
    text: str


class ProjectSavePayload(BaseModel):
    name: str
    transcript_text: str = ""
    source_filename: str = ""
    selected_language_label: str = "English"
    segments: list[dict[str, Any]] = []
    key_terms: str = ""
    notes_text: str = ""


class ProjectRenamePayload(BaseModel):
    name: str


class VocabSavePayload(BaseModel):
    name: str
    terms: str


class SettingsPayload(BaseModel):
    engine: str | None = None
    language_label: str | None = None
    quality_label: str | None = None
    live_model: str | None = None
    mic_device_index: str | None = None


class ExportSegment(BaseModel):
    start: float
    end: float
    text: str


class ExportPayload(BaseModel):
    export_type: Literal["txt", "docx", "pdf", "srt", "vtt", "all"]
    template: Literal["Clean Transcript", "Timestamped", "Meeting Notes"] = "Clean Transcript"
    filename: str = "transcription"
    language: str = "English"
    text: str = ""
    segments: list[ExportSegment] = []


class ClipboardPayload(BaseModel):
    text: str


class OpenFolderPayload(BaseModel):
    target: Literal["exports", "app_data", "models", "projects"] = "exports"


class LiveStartPayload(BaseModel):
    device_index: str = "0"
    model_name: str = "small"
    engine: str = "faster-whisper"
    language_label: str = "English"
    key_terms: str = ""
    translate: StrictBool = False


app = FastAPI(title=APP_TITLE, version="2.0.0")
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])


def _is_same_origin(origin: str | None, scheme: str, host: str) -> bool:
    scheme = {"ws": "http", "wss": "https"}.get(scheme, scheme)
    return origin is None or origin == f"{scheme}://{host}"


@app.middleware("http")
async def check_request_origin(request: Request, call_next):
    origin = request.headers.get("origin")
    if not _is_same_origin(origin, request.url.scheme, request.url.netloc):
        return JSONResponse({"detail": "This API only accepts same-origin browser requests."}, status_code=403)
    return await call_next(request)


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/cloud/key")
def api_cloud_key() -> dict[str, bool]:
    try:
        return {"configured": bool(cloud.get_key())}
    except cloud.CloudError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


def _update_cloud_key(key: str | None) -> dict[str, bool]:
    if not _INFERENCE_SLOT.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="Stop transcription before changing the Groq key.")
    try:
        if key is None:
            cloud.remove_key()
            _CLOUD_CHECKPOINTS.clear()
            return {"configured": False}
        cloud.save_key(key)
        _CLOUD_CHECKPOINTS.clear()
        if not cloud.get_key():
            raise CloudError("Could not verify the saved Groq key. Try again.")
        return {"configured": True}
    except cloud.CloudError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        _INFERENCE_SLOT.release()


@app.post("/api/cloud/key")
async def api_save_cloud_key(request: Request) -> dict[str, bool]:
    try:
        payload = await request.json()
    except ValueError:
        payload = None
    key = payload.get("key") if isinstance(payload, dict) else None
    if not isinstance(key, str):
        raise HTTPException(status_code=400, detail="Enter a valid Groq API key.")
    return await asyncio.to_thread(_update_cloud_key, key.strip())


@app.delete("/api/cloud/key")
def api_remove_cloud_key() -> dict[str, bool]:
    return _update_cloud_key(None)


def _translator() -> LocalTranslator:
    return LocalTranslator(APP_SUPPORT_DIR / "translation-models")


@app.get("/api/live/translation")
def api_live_translation() -> dict[str, Any]:
    translator = _translator()
    return {
        "runtime": translation_runtime_available(),
        "installed": {language: translator.installed(language) for language in DIRECTIONS},
    }


@app.post("/api/live/translation/download")
def api_download_translation(payload: TranslationDownloadPayload) -> dict[str, Any]:
    if not translation_runtime_available():
        raise HTTPException(status_code=409, detail="Run the optional Live translation setup first, then reopen Studio.")
    if not _TRANSLATION_DOWNLOAD.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="A translation pack download is already running.")
    try:
        _translator().install(payload.source)
    except Exception as exc:
        _LOG.exception("Unable to install translation pack")
        raise HTTPException(status_code=502, detail="Could not install the translation pack. Check your connection, available disk space, and existing pack folder before retrying.") from exc
    finally:
        _TRANSLATION_DOWNLOAD.release()
    return api_live_translation()


@app.post("/api/session")
def update_session(payload: SessionPayload) -> dict[str, Any]:
    return save_session(payload.model_dump())


@app.post("/api/session/clear")
def reset_session() -> dict[str, str]:
    clear_session()
    return {"status": "cleared"}


@app.post("/api/text/clean")
def clean_text(payload: TextTransformPayload) -> dict[str, str]:
    return {"text": cleanup_transcript(payload.text)}


@app.post("/api/text/format")
def format_text(payload: TextTransformPayload) -> dict[str, str]:
    return {"text": refine_transcript_format(payload.text)}


@app.post("/api/text/notes")
def generate_notes(payload: TextTransformPayload) -> dict[str, str]:
    return {"notes": meeting_notes(payload.text)}


@app.get("/api/projects")
def api_list_projects() -> dict[str, Any]:
    return {"projects": list_projects()}


@app.get("/api/projects/{project_file}")
def api_load_project(project_file: str) -> dict[str, Any]:
    try:
        return load_project(project_file)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Project not found.") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="The saved project is not valid.") from exc


@app.post("/api/projects")
def api_save_project(payload: ProjectSavePayload) -> dict[str, Any]:
    with _PROJECTS_LOCK:
        return save_project(payload.name, payload.model_dump())


@app.patch("/api/projects/{project_file}")
def api_rename_project(project_file: str, payload: ProjectRenamePayload) -> dict[str, Any]:
    try:
        with _PROJECTS_LOCK:
            return rename_project(project_file, payload.name)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Project not found.") from exc
    except FileExistsError as exc:
        raise HTTPException(status_code=409, detail="A project with that name already exists.") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/projects/{project_file}")
def api_delete_project(project_file: str) -> dict[str, bool]:
    with _PROJECTS_LOCK:
        deleted = delete_project(project_file)
    if not deleted:
        raise HTTPException(status_code=404, detail="Project not found.")
    return {"deleted": True}


@app.get("/api/vocab")
def api_list_vocab() -> dict[str, Any]:
    return {"profiles": load_vocab_profiles()}


@app.post("/api/vocab")
def api_save_vocab(payload: VocabSavePayload) -> dict[str, Any]:
    if not payload.name.strip() or not payload.terms.strip():
        raise HTTPException(status_code=400, detail="Both profile name and terms are required.")
    with _VOCAB_LOCK:
        return {"profiles": save_vocab_profile(payload.name, payload.terms)}


@app.delete("/api/vocab/{name}")
def api_delete_vocab(name: str) -> dict[str, Any]:
    with _VOCAB_LOCK:
        return {"profiles": delete_vocab_profile(name)}


@app.post("/api/settings")
def api_save_settings(payload: SettingsPayload) -> dict[str, Any]:
    updates = payload.model_dump(exclude_none=True)
    choices = {"engine": ENGINES, "language_label": LANGUAGES, "quality_label": QUALITY_PRESETS, "live_model": LIVE_MODELS}
    for key, allowed in choices.items():
        if key in updates and updates[key] not in allowed:
            raise HTTPException(status_code=400, detail=f"Unknown setting for {key}.")
    device = updates.get("mic_device_index")
    if device is not None and (not device.isascii() or not device.isdecimal()):
        raise HTTPException(status_code=400, detail="Select an available microphone.")
    return {"settings": save_settings(updates)}


def _write_export(filename: str, extension: str, data: bytes) -> dict[str, str]:
    dest = export_path(filename, extension)
    while True:
        try:
            file = dest.open("xb")
        except FileExistsError:
            dest = dest.with_name(f"{dest.stem}-{uuid.uuid4().hex[:8]}{dest.suffix}")
            continue
        try:
            with file:
                file.write(data)
        except OSError:
            with suppress(OSError):
                dest.unlink()
            raise
        break
    return {"type": extension, "name": dest.name, "path": str(dest)}


@app.post("/api/export")
def export_transcript(payload: ExportPayload) -> dict[str, Any]:
    if not payload.text.strip() and not payload.segments:
        raise HTTPException(status_code=400, detail="Nothing to export yet.")

    for segment in payload.segments:
        if not (0 <= segment.start <= segment.end and math.isfinite(segment.end * 1000)):
            raise HTTPException(status_code=422, detail="Caption timestamps must be finite and in order.")

    body = payload.text
    if payload.template == "Timestamped" and payload.segments:
        body = timestamped_text(payload.segments)
    elif payload.template == "Meeting Notes":
        body = f"{meeting_notes(payload.text)}\n\nTranscript\n\n{payload.text}"

    documents = {"txt": txt_bytes, "docx": docx_bytes, "pdf": pdf_bytes}
    subtitles = {"srt": srt_bytes, "vtt": vtt_bytes}
    targets = [*documents, *subtitles] if payload.export_type == "all" else [payload.export_type]
    created_at = datetime.now()
    files = []
    try:
        folder = export_folder()
        for extension in targets:
            if extension in subtitles:
                data = subtitles[extension](payload.segments, payload.text)
            else:
                data = documents[extension](payload.filename, payload.language, body, created_at)
            files.append(_write_export(payload.filename, extension, data))
    except (OSError, ValueError) as exc:
        for file in files:
            with suppress(OSError):
                Path(file["path"]).unlink()
        if isinstance(exc, OSError) and exc.errno == errno.ENOSPC:
            raise HTTPException(507, "Not enough disk space to finish the export.") from exc
        raise HTTPException(500, "Could not finish saving the export. Check the folder and try again.") from exc
    return {"folder": str(folder), "files": files}


@app.post("/api/clipboard")
def copy_to_clipboard(payload: ClipboardPayload) -> dict[str, str]:
    if not payload.text.strip():
        raise HTTPException(status_code=400, detail="Nothing to copy.")
    try:
        subprocess.run(["pbcopy"], input=payload.text, text=True, capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        raise HTTPException(status_code=503, detail="The Mac clipboard is unavailable.") from exc
    return {"status": "copied"}


@app.post("/api/open-folder")
def open_folder(payload: OpenFolderPayload) -> dict[str, str]:
    folders = {
        "exports": export_folder,
        "app_data": lambda: APP_SUPPORT_DIR,
        "models": huggingface_cache_dir,
        "projects": lambda: APP_SUPPORT_DIR / "projects",
    }
    try:
        target = folders[payload.target]()
        target.mkdir(parents=True, exist_ok=True)
        subprocess.run(["open", str(target)], capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        raise HTTPException(status_code=503, detail="Could not open the folder in Finder.") from exc
    return {"opened": str(target)}


@app.get("/api/storage")
def api_storage() -> dict[str, Any]:
    runtime_bytes = runtime_size(APP_SUPPORT_DIR)
    user_data_bytes = max(directory_size(APP_SUPPORT_DIR) - runtime_bytes, 0)
    entries = model_cache_entries()
    model_bytes = sum(int(entry["size"]) for entry in entries)
    return {
        "metrics": {
            "user_data_human": human_size(user_data_bytes),
            "runtime_human": human_size(runtime_bytes),
            "models_human": human_size(model_bytes),
            "hf_total_human": human_size(directory_size(huggingface_cache_dir())),
        },
        "models": [{**entry, "size_human": human_size(int(entry["size"]))} for entry in entries],
    }


@app.delete("/api/storage/model/{repo_id}")
def api_remove_model(repo_id: str) -> dict[str, Any]:
    if not _INFERENCE_SLOT.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="Stop transcription before removing a model.")
    try:
        entry = next((item for item in model_cache_entries(force_refresh=True) if item["id"] == repo_id), None)
        if entry is None:
            raise HTTPException(status_code=404, detail="Cached transcription model not found.")
        if entry.get("shared"):
            raise HTTPException(status_code=403, detail="Shared models cannot be removed from this Studio cache.")
        clear_model_cache()
        if not remove_cached_model(repo_id):
            raise HTTPException(status_code=404, detail="Cached transcription model not found.")
    finally:
        _INFERENCE_SLOT.release()
    return {"removed": True}


@app.post("/api/storage/clear-temp")
def api_clear_temp() -> dict[str, str]:
    if not _INFERENCE_SLOT.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="Stop transcription before clearing temporary media.")
    try:
        with _STATE_LOCK:
            media_ids = tuple(_MEDIA_STORE)
            _MEDIA_STORE.clear()
            _JOBS.clear()
            _CLOUD_CHECKPOINTS.clear()
        for media_id in media_ids:
            shutil.rmtree(TEMP_MEDIA_ROOT / media_id, ignore_errors=True)
        clear_model_cache()
        invalidate_model_cache_scan()
    finally:
        _INFERENCE_SLOT.release()
    return {"status": "cleared"}


def _cache_flags(model: str, available: set[tuple[str, str]]) -> dict[str, bool]:
    return {engine: (model, "faster-whisper" if engine == EFFICIENCY_ENGINE else engine) in available
            for engine in ENGINES}


def _preset_payload(available: set[tuple[str, str]]) -> list[dict[str, Any]]:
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
                "cached": _cache_flags(model_name, available),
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
    mlx_ready = mlx_runtime_installed()
    available = {(item["model"], item["engine"]) for item in model_cache_entries() if item["complete"]}
    return {
        "session": session,
        "settings": settings,
        "languages": list(LANGUAGES.keys()),
        "presets": _preset_payload(available),
        "engines": [
            {
                "id": eng_id,
                "label": label,
                "available": eng_id != "mlx-whisper" or mlx_ready,
            }
            for eng_id, label in ENGINES.items()
        ],
        "live_models": [
            {
                "id": model_id,
                "label": label,
                "cached": _cache_flags(model_id, available),
            }
            for model_id, label in LIVE_MODELS.items()
        ],
        "vocab_profiles": load_vocab_profiles(),
        "cloud_models": list(cloud.MODELS),
        "live_translation": api_live_translation(),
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
        if total_bytes == 0 or not probe_audio_stream(dest)["codec_name"]:
            raise MediaError("The file does not contain a readable audio track.")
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


def _process_recording(
    job: TranscriptionJob, media: UploadedMedia, req: TranscribeRequest, *, cloud_key: str | None = None,
) -> dict[str, Any]:
    preset = QUALITY_PRESETS[req.quality_label]
    normalize = bool(preset["normalize"]) if req.normalize is None else req.normalize

    def on_progress(pct: float, label: str) -> None:
        with _STATE_LOCK:
            job.progress = max(0.0, min(1.0, float(pct)))
            job.stage = label
            job.elapsed_sec = round(time.perf_counter() - job.started_at, 2)

    with tempfile.TemporaryDirectory(prefix="lts-job-") as tmp:
        if job.cancel_event.is_set():
            raise CancelledTranscriptionError()
        audio_wav = Path(tmp) / "audio.wav"
        on_progress(0.04, "Extracting 16 kHz speech track")
        quiet = bool(media.audio_quality.get("needs_normalization", False))
        extract_audio(media.file_path, audio_wav, normalize=normalize, quiet_audio=quiet)
        if cloud_key is not None:
            prompt = (build_hotwords(req.key_terms) or "")[:220]
            cache_id = (
                media.media_id, req.cloud_model, req.language_label, prompt, normalize,
                hashlib.sha256(cloud_key.encode()).digest(),
            )
            previous = _CLOUD_CHECKPOINTS.get(cache_id, {})
            _CLOUD_CHECKPOINTS.clear()
            _CLOUD_CHECKPOINTS[cache_id] = previous
            result = cloud.transcribe_cloud(
                audio_wav, key=cloud_key, model=req.cloud_model, language=LANGUAGES[req.language_label],
                prompt=prompt, progress=on_progress, cancel=job.cancel_event, checkpoint=previous,
            )
            if not job.cancel_event.is_set():
                _CLOUD_CHECKPOINTS.clear()
        else:
            result = transcribe_audio(
                audio_wav,
                model_name=str(preset["model"]),
                language_code=LANGUAGES[req.language_label],
                engine=req.engine,
                initial_prompt=build_initial_prompt(req.key_terms),
                hotwords=build_hotwords(req.key_terms),
                beam_size=int(preset["beam"]),
                progress_callback=on_progress,
                cancel_event=job.cancel_event,
                duration_hint=media.duration_seconds,
            )

    elapsed = round(time.perf_counter() - job.started_at, 2)
    return {
        "text": result.text,
        "segments": [{"start": seg.start, "end": seg.end, "text": seg.text} for seg in result.segments],
        "segment_count": result.segment_count,
        "detected_language": result.detected_language or "",
        "detected_probability": result.detected_probability,
        "engine_used": result.engine_used,
        "elapsed_sec": elapsed,
        "rtf": round(elapsed / max(media.duration_seconds or elapsed, 0.1), 3),
        "warnings": reliability_warnings(result.text, result.detected_probability),
        "source_filename": media.original_name,
        "selected_language_label": req.language_label,
    }


def _run_job(job: TranscriptionJob, media: UploadedMedia, req: TranscribeRequest, cloud_key: str | None = None) -> None:
    status, stage = "completed", "Complete"
    result = None
    error = None
    try:
        if cloud_key is None:
            result = _process_recording(job, media, req)
            invalidate_model_cache_scan()
        else:
            result = _process_recording(job, media, req, cloud_key=cloud_key)
    except CancelledTranscriptionError:
        status, stage = "cancelled", "Cancelled"
    except Exception as exc:
        status, stage = "failed", "Failed"
        error = str(exc)
    finally:
        try:
            clear_model_cache()
        except Exception:
            _LOG.exception("Unable to clear the speech model cache")
        with _STATE_LOCK:
            if job.cancel_event.is_set():
                status, stage, error = "cancelled", "Cancelled", None
            if status == "completed":
                job.result = result
                job.progress = 1.0
            job.status, job.stage, job.error = status, stage, error
            job.elapsed_sec = round(time.perf_counter() - job.started_at, 2)
            while len(_JOBS) > _MAX_RECENT_JOBS:
                _JOBS.pop(next(iter(_JOBS)))
            _INFERENCE_SLOT.release()


@app.post("/api/transcribe/start")
def start_transcription(req: TranscribeRequest) -> dict[str, str]:
    if req.quality_label not in QUALITY_PRESETS:
        raise HTTPException(status_code=400, detail=f"Unknown quality preset: {req.quality_label}")
    if req.language_label not in LANGUAGES:
        raise HTTPException(status_code=400, detail=f"Unknown language: {req.language_label}")
    if req.engine not in ENGINES:
        raise HTTPException(status_code=400, detail=f"Unknown engine: {req.engine}")
    if req.mode == "offline" and req.engine == "mlx-whisper" and not mlx_runtime_installed():
        raise HTTPException(status_code=400, detail="Apple Silicon acceleration is optional. Choose a CPU engine or install the MLX runtime.")
    if req.mode == "online":
        if not req.upload_consent:
            raise HTTPException(status_code=400, detail="Confirm sharing the audio and vocabulary with Groq first.")
        if req.cloud_model not in cloud.MODELS:
            raise HTTPException(status_code=400, detail="Choose a supported Groq model.")

    job = TranscriptionJob(job_id=uuid.uuid4().hex)
    with _STATE_LOCK:
        media = _MEDIA_STORE.get(req.media_id)
        if not media or not media.file_path.is_file():
            raise HTTPException(status_code=404, detail="Uploaded media not found. Please select the file again.")
        if req.mode == "online" and (media.duration_seconds or 0) > cloud.MAX_RECORDING_SECONDS:
            raise HTTPException(status_code=400, detail="Online mode accepts up to two hours. Choose Offline for longer files.")
        if not _INFERENCE_SLOT.acquire(blocking=False):
            raise HTTPException(status_code=409, detail="Another transcription is already running.")
        _JOBS[job.job_id] = job
    try:
        cloud_key = None
        if req.mode == "online":
            try:
                cloud_key = cloud.get_key()
            except cloud.CloudError as exc:
                raise HTTPException(status_code=503, detail=str(exc)) from exc
            if not cloud_key:
                raise HTTPException(status_code=400, detail="Add a Groq API key in Settings to use Online.")
        threading.Thread(target=_run_job, args=(job, media, req, cloud_key), daemon=True).start()
    except BaseException:
        with _STATE_LOCK:
            _JOBS.pop(job.job_id, None)
            _INFERENCE_SLOT.release()
        raise
    return {"job_id": job.job_id}


def _job_snapshot(job: TranscriptionJob) -> dict[str, Any]:
    with _STATE_LOCK:
        return {
            "job_id": job.job_id,
            "status": job.status,
            "progress": job.progress,
            "stage": job.stage,
            "elapsed_sec": job.elapsed_sec,
            "error": job.error,
            "result": job.result,
        }


@app.get("/api/transcribe/status/{job_id}")
def get_job_status(job_id: str) -> dict[str, Any]:
    with _STATE_LOCK:
        job = _JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")
    return _job_snapshot(job)


@app.post("/api/transcribe/cancel/{job_id}")
def cancel_transcription(job_id: str) -> dict[str, str]:
    with _STATE_LOCK:
        job = _JOBS.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found.")
        if job.status in _TERMINAL_STATES:
            return {"status": job.status}
        job.cancel_event.set()
    return {"status": "cancelling"}


@app.websocket("/api/transcribe/ws/{job_id}")
async def transcribe_ws(websocket: WebSocket, job_id: str) -> None:
    origin = websocket.headers.get("origin")
    if not _is_same_origin(origin, websocket.url.scheme, websocket.url.netloc):
        await websocket.close(code=1008)
        return

    await websocket.accept()
    with _STATE_LOCK:
        job = _JOBS.get(job_id)
    if not job:
        await websocket.send_json({"status": "failed", "error": "Job not found."})
        await websocket.close()
        return

    last_sent = None
    try:
        while True:
            snapshot = _job_snapshot(job)
            marker = (snapshot["status"], round(snapshot["progress"], 3), snapshot["stage"])
            if marker != last_sent:
                await websocket.send_json(snapshot)
                last_sent = marker
            if snapshot["status"] in _TERMINAL_STATES:
                await websocket.close()
                return
            try:
                message = await asyncio.wait_for(websocket.receive(), timeout=0.12)
            except TimeoutError:
                continue
            if message["type"] == "websocket.disconnect":
                return
    except WebSocketDisconnect:
        return


@app.websocket("/api/live")
async def live_ws(websocket: WebSocket) -> None:
    if not _is_same_origin(websocket.headers.get("origin"), websocket.url.scheme, websocket.url.netloc):
        await websocket.close(code=1008)
        return
    await websocket.accept()
    loop = asyncio.get_running_loop()
    events: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
    capture: LiveTranscriber | None = None
    shutdown: asyncio.Task[bool] | None = None
    translations: asyncio.Queue[tuple[int, dict[str, Any]] | None] = asyncio.Queue(maxsize=8)
    translation_task: asyncio.Task[None] | None = None
    generation = 0
    warned = False

    def translation_warning(message: str) -> None:
        nonlocal warned
        if not warned:
            emit({"type": "translation_warning", "message": message})
            warned = True

    async def translate_captions(translator: LocalTranslator, language: str) -> None:
        while (item := await translations.get()) is not None:
            started, segment = item
            try:
                text = await asyncio.to_thread(translator.translate, segment["text"], language)
            except Exception:
                if started == generation:
                    translation_warning("A caption could not be translated. The original is still available.")
                continue
            if started == generation and text.strip():
                emit({"type": "translated", "segment": {**segment, "text": text}, "language": DIRECTIONS[language]})

    def emit(event: dict[str, Any]) -> None:
        events.put_nowait(event)

    def emit_capture(event: dict[str, Any]) -> None:
        def enqueue() -> None:
            nonlocal generation, warned
            if event.get("state") == "stopped":
                return
            emit(event)
            kind = event.get("type")
            if kind == "cleared":
                generation += 1
                warned = False
                while not translations.empty():
                    translations.get_nowait()
            elif kind == "committed" and translation_task is not None and "segment" in event:
                try:
                    translations.put_nowait((generation, event["segment"]))
                except asyncio.QueueFull:
                    translation_warning("Translation fell behind and skipped a caption. Original captions are still available.")
            elif kind == "error":
                events.put_nowait(None)

        loop.call_soon_threadsafe(enqueue)

    async def send_events() -> None:
        while (event := await events.get()) is not None:
            await websocket.send_json(event)
        await websocket.close()

    async def stop_capture() -> bool:
        nonlocal capture, shutdown
        if capture is not None:
            active, capture = capture, None

            def release_slot() -> None:
                try:
                    clear_model_cache()
                except Exception:
                    _LOG.exception("Unable to clear the Live speech model cache")
                finally:
                    _INFERENCE_SLOT.release()

            def finish_late() -> None:
                active.wait_for_decoder()
                release_slot()

            def finish() -> bool:
                try:
                    drained = active.stop(wait_for_decoder=True)
                except Exception:
                    _LOG.exception("Unable to stop Live capture cleanly")
                    drained = False
                if drained is False:
                    # The mic is closed, but never start a second decoder while the old one unwinds.
                    threading.Thread(target=finish_late, daemon=True).start()
                    return False
                release_slot()
                return True

            shutdown = asyncio.create_task(asyncio.to_thread(finish))
        return await asyncio.shield(shutdown) if shutdown is not None else True

    async def receive_commands() -> bool:
        nonlocal capture, translation_task
        while True:
            try:
                message = await websocket.receive_json()
            except WebSocketDisconnect:
                return False
            except ValueError:
                message = None
            if not isinstance(message, dict):
                emit({"type": "error", "message": "Invalid Live command."})
                continue
            action = message.get("action")
            if action == "stop":
                had_capture = capture is not None
                drained = await stop_capture()
                if not drained:
                    emit({"type": "capture_warning", "message": "Live stopped before the last phrase could finish. Completed captions are kept."})
                if translation_task is not None:
                    try:
                        async with asyncio.timeout(_LIVE_TRANSLATION_STOP_GRACE_SEC):
                            await translations.put(None)
                            await asyncio.shield(translation_task)
                    except TimeoutError:
                        translation_task.cancel()
                        translation_warning("Translation did not finish in time. Original captions are still available.")
                if had_capture:
                    emit({"type": "status", "state": "stopped"})
                events.put_nowait(None)
                return True
            if capture is not None and action == "pause":
                capture.pause()
            elif capture is not None and action == "resume":
                capture.resume()
            elif capture is not None and action == "clear":
                capture.clear()
            if action != "start":
                continue

            try:
                options = LiveStartPayload.model_validate(message)
            except ValidationError:
                emit({"type": "error", "message": "Invalid microphone or model settings."})
                continue
            if (
                options.language_label not in LANGUAGES
                or options.model_name not in LIVE_MODELS
                or options.engine not in ENGINES
                or not options.device_index.isascii()
                or not options.device_index.isdecimal()
            ):
                emit({"type": "error", "message": "Select an available microphone, language, and model."})
                continue
            language = LANGUAGES[options.language_label]
            translator = None
            if options.translate:
                translator = _translator()
                if language not in DIRECTIONS or not translation_runtime_available() or not translator.installed(language):
                    emit({"type": "error", "message": "Select English or Portuguese and install that translation pack first."})
                    continue
            if not _INFERENCE_SLOT.acquire(blocking=False):
                emit({"type": "error", "message": "Finish the current transcription before starting Live."})
                continue
            try:
                capture = LiveTranscriber(
                    device_index=options.device_index,
                    model_name=options.model_name,
                    engine=options.engine,
                    language_code=LANGUAGES[options.language_label],
                    key_terms=options.key_terms,
                    event_callback=emit_capture,
                )
                if translator is not None:
                    translation_task = asyncio.create_task(translate_captions(translator, language))
                capture.start()
            except Exception:
                _LOG.exception("Unable to start Live capture")
                if capture is None:
                    _INFERENCE_SLOT.release()
                else:
                    await stop_capture()
                emit({"type": "error", "message": "Could not start the microphone. Check FFmpeg and macOS microphone permissions."})

    sender = asyncio.create_task(send_events())
    receiver = asyncio.create_task(receive_commands())
    try:
        done, _ = await asyncio.wait((receiver, sender), return_when=asyncio.FIRST_COMPLETED)
        if sender in done or await receiver:
            await sender
    except (WebSocketDisconnect, OSError):
        pass
    finally:
        try:
            for task in (receiver, sender):
                if not task.done():
                    task.cancel()
            await asyncio.gather(receiver, sender, return_exceptions=True)
        finally:
            if translation_task is not None:
                translation_task.cancel()
                await asyncio.gather(translation_task, return_exceptions=True)
            await stop_capture()


_PROJECT_ROOT = Path(__file__).resolve().parent.parent
app.mount("/assets", StaticFiles(directory=_PROJECT_ROOT / "assets"), name="assets")
app.mount("/", StaticFiles(directory=_PROJECT_ROOT / "web", html=True), name="web")
