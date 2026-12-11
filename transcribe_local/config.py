from __future__ import annotations

from dataclasses import dataclass


SUPPORTED_EXTENSIONS = {
    "mp3",
    "wav",
    "m4a",
    "aac",
    "flac",
    "ogg",
    "mp4",
    "mov",
    "mkv",
    "webm",
}

VIDEO_EXTENSIONS = {"mp4", "mov", "mkv", "webm"}

LANGUAGES = {
    "Auto-detect": None,
    "English": "en",
    "Portuguese": "pt",
    "Nepali": "ne",
    "Hindi": "hi",
    "Spanish": "es",
    "French": "fr",
    "German": "de",
    "Italian": "it",
    "Arabic": "ar",
    "Chinese": "zh",
    "Japanese": "ja",
    "Korean": "ko",
    "Russian": "ru",
    "Bengali": "bn",
    "Urdu": "ur",
    "Gujarati": "gu",
    "Marathi": "mr",
    "Tamil": "ta",
    "Telugu": "te",
}

MODEL_OPTIONS = {
    "Tiny - fastest, lowest accuracy": "tiny",
    "Base - fast, light": "base",
    "Small - recommended starter": "small",
    "Medium - more accurate, slower": "medium",
    "Large v3 - best accuracy, slowest": "large-v3",
}

QUALITY_PRESETS: dict[str, dict[str, object]] = {
    "Ultra Fast": {
        "model": "tiny",
        "beam": 1,
        "normalize": False,
        "size": "~75 MB",
        "ram_warning": False,
        "description": "Fastest draft mode; good for quick speech checks.",
    },
    "Fast Draft": {
        "model": "base",
        "beam": 2,
        "normalize": False,
        "size": "~145 MB",
        "ram_warning": False,
        "description": "Quick turnaround for clean recordings.",
    },
    "Balanced": {
        "model": "small",
        "beam": 3,
        "normalize": True,
        "size": "~460 MB",
        "ram_warning": False,
        "description": "Recommended balance of speed, accuracy, and memory.",
    },
    "Turbo": {
        "model": "large-v3-turbo",
        "beam": 4,
        "normalize": True,
        "size": "~1.6 GB",
        "ram_warning": False,
        "description": "Fast multilingual accuracy with large-v3-turbo.",
    },
    "High Accuracy": {
        "model": "medium",
        "beam": 5,
        "normalize": True,
        "size": "~1.5 GB",
        "ram_warning": False,
        "description": "High accuracy for accented or noisy audio.",
    },
    "Best Accuracy": {
        "model": "large-v3",
        "beam": 5,
        "normalize": True,
        "size": "~3.0 GB",
        "ram_warning": True,
        "description": "Maximum accuracy; heavy memory use on 8 GB Macs.",
    },
}

MLX_MODEL_REPOS: dict[str, str] = {
    "tiny": "mlx-community/whisper-tiny-mlx",
    "base": "mlx-community/whisper-base-mlx",
    "small": "mlx-community/whisper-small-mlx",
    "medium": "mlx-community/whisper-medium-mlx",
    "large-v3-turbo": "mlx-community/whisper-large-v3-turbo",
    "large-v3": "mlx-community/whisper-large-v3-mlx",
}

EFFICIENCY_ENGINE = "efficiency"
EFFICIENCY_THREADS = 2

ENGINES: dict[str, str] = {
    "faster-whisper": "CPU Optimized (faster-whisper)",
    EFFICIENCY_ENGINE: "Efficiency (2 CPU threads)",
    "mlx-whisper": "Apple Silicon GPU (MLX)",
}

LIVE_MODELS: dict[str, str] = {
    "tiny": "Tiny (Lowest latency)",
    "small": "Small (Higher accuracy)",
}

DEFAULT_MAX_FILE_MB = 2048


@dataclass(frozen=True)
class FileDetails:
    name: str
    extension: str
    size_bytes: int
    duration_seconds: float | None
    is_video: bool
