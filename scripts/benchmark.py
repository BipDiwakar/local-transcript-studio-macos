"""Measure local transcription on a supplied audio or video file."""

import argparse
import json
import os
import platform
import resource
import sys
import tempfile
import time
import unicodedata
import wave
from pathlib import Path
from importlib.metadata import PackageNotFoundError, version

from transcribe_local.config import ENGINES, LANGUAGES, QUALITY_PRESETS


def words(text: str) -> list[str]:
    text = unicodedata.normalize("NFC", text.casefold())
    return "".join(char if char.isalnum() or unicodedata.category(char).startswith("M") else " "
                   for char in text).split()


def word_error_rate(reference: str, hypothesis: str) -> float | None:
    expected, actual = words(reference), words(hypothesis)
    if not expected:
        return None
    row = list(range(len(actual) + 1))
    for i, word in enumerate(expected, 1):
        previous = row[0]
        row[0] = i
        for j, candidate in enumerate(actual, 1):
            old = row[j]
            row[j] = min(row[j - 1] + 1, old + 1, previous + (word != candidate))
            previous = old
    return row[-1] / len(expected)


def describe_environment() -> dict:
    packages = {}
    for package in ("faster-whisper", "ctranslate2", "mlx-whisper", "huggingface-hub"):
        try:
            packages[package] = version(package)
        except PackageNotFoundError:
            continue
    return {
        "system": platform.system(),
        "architecture": platform.machine(),
        "python": platform.python_version(),
        "packages": packages,
    }


def benchmark(recording: Path, *, preset: str, language: str, engine: str, reference: str | None = None) -> dict:
    from transcribe_local.media import extract_audio
    from transcribe_local.transcription import is_mlx_available, transcribe_audio

    if engine == "mlx-whisper" and not is_mlx_available():
        raise RuntimeError("MLX is unavailable; choose faster-whisper to benchmark the CPU.")
    config = QUALITY_PRESETS[preset]
    with tempfile.TemporaryDirectory(prefix="studio-benchmark-") as directory:
        audio = Path(directory) / "audio.wav"
        started = time.perf_counter()
        extract_audio(recording, audio, normalize=bool(config["normalize"]))
        prep_time = time.perf_counter() - started
        with wave.open(str(audio), "rb") as wav:
            duration = wav.getnframes() / wav.getframerate()
        if not duration:
            raise ValueError("The input contains no audio.")
        started = time.perf_counter()
        result = transcribe_audio(
            audio, model_name=str(config["model"]), engine=engine,
            language_code=LANGUAGES[language], beam_size=int(config["beam"]),
            duration_hint=duration,
        )
        elapsed = time.perf_counter() - started
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    rss_mib = rss / (1024 ** 2 if sys.platform == "darwin" else 1024)
    report = {
        "model": config["model"],
        "preset": preset,
        "engine": result.engine_used,
        "audio_seconds": round(duration, 3),
        "prepare_seconds": round(prep_time, 3),
        "transcribe_seconds": round(elapsed, 3),
        "real_time_factor": round(elapsed / duration, 3),
        "peak_process_rss_mib": round(rss_mib, 1),
        "segments": result.segment_count,
        "beam_size": config["beam"],
        "language": language,
        "normalization": config["normalize"],
    }
    if reference is not None:
        error = word_error_rate(reference, result.text)
        report["word_error_rate"] = round(error, 4) if error is not None else None
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recording", type=Path)
    parser.add_argument("--preset", choices=QUALITY_PRESETS, default="Balanced")
    parser.add_argument("--language", choices=LANGUAGES, default="English")
    parser.add_argument("--engine", choices=ENGINES, default="faster-whisper")
    parser.add_argument("--allow-model-download", action="store_true")
    parser.add_argument("--reference", type=Path, help="Optional UTF-8 reference transcript")
    args = parser.parse_args()
    if not args.recording.is_file():
        parser.error("Choose an existing recording.")
    if not args.allow_model_download:
        os.environ["HF_HUB_OFFLINE"] = "1"
    try:
        reference = args.reference.read_text(encoding="utf-8") if args.reference else None
        result = benchmark(args.recording, preset=args.preset, language=args.language, engine=args.engine,
                           reference=reference)
    except Exception as exc:
        parser.exit(1, f"Benchmark failed: {exc}\nUse a cached model, or opt in with --allow-model-download.\n")
    result["model_download_allowed"] = args.allow_model_download
    result["environment"] = describe_environment()
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
