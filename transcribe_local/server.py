from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .config import DEFAULT_MAX_FILE_MB, ENGINES, LANGUAGES, LIVE_MODELS, QUALITY_PRESETS
from .media import list_audio_input_devices
from .storage import is_model_cached, load_session, load_settings, load_vocab_profiles
from .transcription import is_mlx_available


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
