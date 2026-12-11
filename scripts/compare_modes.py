"""Compare the two file modes with the same audio and optional reference text."""

import argparse
import json
import os
import resource
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path

from scripts.benchmark import word_error_rate
from transcribe_local.config import ENGINES, LANGUAGES, QUALITY_PRESETS


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recording", type=Path)
    parser.add_argument("--mode", choices=["offline", "online"], required=True)
    parser.add_argument("--language", choices=["Portuguese", "English"], required=True)
    parser.add_argument("--preset", choices=QUALITY_PRESETS, default="Balanced")
    parser.add_argument("--offline-engine", choices=ENGINES, default="faster-whisper")
    parser.add_argument("--cloud-model", default="whisper-large-v3")
    parser.add_argument("--reference", type=Path)
    parser.add_argument("--allow-groq-upload", action="store_true")
    args = parser.parse_args()
    if not args.recording.is_file():
        parser.error("Choose an existing recording.")
    if args.mode == "online" and not args.allow_groq_upload:
        parser.error("Use --allow-groq-upload only for audio you can share using a confirmed Free plan key.")

    os.environ["HF_HUB_OFFLINE"] = "1"
    from transcribe_local import cloud
    from transcribe_local.media import extract_audio
    from transcribe_local.transcription import transcribe_audio

    if args.cloud_model not in cloud.MODELS:
        parser.error("Choose whisper-large-v3 or whisper-large-v3-turbo.")
    preset, language = QUALITY_PRESETS[args.preset], LANGUAGES[args.language]
    key = None
    try:
        reference = args.reference.read_text(encoding="utf-8") if args.reference else None
        if args.mode == "online":
            key = cloud.get_key()
            if not key:
                parser.error("Save your own Groq API key in Studio Settings first.")
        start = time.perf_counter()
        with tempfile.TemporaryDirectory(prefix="studio-mode-comparison-") as directory:
            audio = Path(directory) / "audio.wav"
            extract_audio(args.recording, audio, normalize=bool(preset["normalize"]))
            prepared = time.perf_counter()
            with wave.open(str(audio), "rb") as wav:
                duration = wav.getnframes() / wav.getframerate()
            if duration <= 0:
                raise ValueError("The recording has no audio.")
            if key:
                result = cloud.transcribe_cloud(
                    audio, key=key, model=args.cloud_model, language=language, prompt="",
                    progress=lambda *_: None, cancel=threading.Event(), checkpoint={},
                )
            else:
                result = transcribe_audio(
                    audio, model_name=str(preset["model"]), language_code=language,
                    beam_size=int(preset["beam"]), engine=args.offline_engine, duration_hint=duration,
                )
            finished = time.perf_counter()
    except Exception as exc:
        parser.exit(1, f"Comparison failed: {exc}\n")
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    report = {
        "mode": args.mode, "engine": result.engine_used, "language": args.language,
        "audio_seconds": round(duration, 2), "prepare_seconds": round(prepared - start, 2),
        "transcribe_seconds": round(finished - prepared, 2), "total_seconds": round(finished - start, 2),
        "peak_process_rss_mib": round(rss / (1024 ** 2 if sys.platform == "darwin" else 1024), 1),
        "segments": result.segment_count,
    }
    if reference is not None:
        error = word_error_rate(reference, result.text)
        report["word_error_rate"] = round(error, 4) if error is not None else None
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
