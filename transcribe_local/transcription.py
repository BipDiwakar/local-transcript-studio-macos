from __future__ import annotations

import contextlib
import gc
import importlib.util
import os
import platform
import re
import sys
import threading
import wave
from dataclasses import dataclass, replace
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Callable

import numpy as np

from .config import EFFICIENCY_ENGINE, EFFICIENCY_THREADS, MLX_MODEL_REPOS
from .formatting import assemble_paragraphs

if TYPE_CHECKING:
    from faster_whisper import BatchedInferencePipeline, WhisperModel


ProgressCallback = Callable[[float, str], None]


class CancelledTranscriptionError(RuntimeError):
    """Raised when a transcription job is cancelled by the user."""


@dataclass(frozen=True)
class TranscriptSegment:
    start: float
    end: float
    text: str


@dataclass(frozen=True)
class TranscriptResult:
    text: str
    detected_language: str | None
    detected_probability: float | None
    segment_count: int
    segments: tuple[TranscriptSegment, ...] = ()
    retried_with_language: str | None = None
    retry_reason: str | None = None
    engine_used: str = "faster-whisper"


_MODEL_LOCK = threading.Lock()
_MLX_PROBE_LOCK = threading.Lock()
_LOADED_FASTER_MODEL: tuple[str, int, WhisperModel] | None = None
_WINDOW_SECONDS = 90
_SAMPLE_RATE = 16000


def optimal_cpu_threads() -> int:
    """Choose thread count tuned for Apple Silicon P-cores or general CPUs."""
    cores = os.cpu_count() or 4
    if platform.machine().lower() == "arm64":
        # M1/M-series perform best keeping decoding on performance cores (4-6 threads).
        return min(max(4, cores // 2), 6)
    return min(max(4, cores), 8)


def is_mlx_available() -> bool:
    with _MLX_PROBE_LOCK:
        return _probe_mlx_available()


def mlx_runtime_installed() -> bool:
    return (
        platform.system() == "Darwin"
        and platform.machine().lower() == "arm64"
        and importlib.util.find_spec("mlx") is not None
        and importlib.util.find_spec("mlx_whisper") is not None
    )


@cache
def _probe_mlx_available() -> bool:
    if not mlx_runtime_installed():
        return False
    try:
        import mlx.core as mx  # type: ignore
        import mlx_whisper  # type: ignore  # noqa: F401

        return bool(mx.metal.is_available())
    except Exception:
        return False


def build_initial_prompt(key_terms: str) -> str | None:
    cleaned_terms = ", ".join(term.strip() for term in re.split(r"[,\n]", key_terms) if term.strip())
    if not cleaned_terms:
        return None
    return (
        "Transcribe the audio accurately with proper punctuation and capitalization. "
        f"Key names and terms: {cleaned_terms}."
    )


def build_hotwords(key_terms: str) -> str | None:
    cleaned_terms = ", ".join(term.strip() for term in re.split(r"[,\n]", key_terms) if term.strip())
    return cleaned_terms or None


def clear_model_cache() -> None:
    global _LOADED_FASTER_MODEL
    with _MODEL_LOCK:
        _LOADED_FASTER_MODEL = None
        mlx_transcribe = sys.modules.get("mlx_whisper.transcribe")
        holder = getattr(mlx_transcribe, "ModelHolder", None)
        if holder is not None:
            holder.model = holder.model_path = None
        mlx = sys.modules.get("mlx.core")
        if mlx is not None:
            with contextlib.suppress(Exception):
                mlx.clear_cache()
    gc.collect()


def get_model(model_name: str, *, cpu_threads: int | None = None) -> WhisperModel:
    global _LOADED_FASTER_MODEL
    threads = cpu_threads if cpu_threads is not None else optimal_cpu_threads()
    with _MODEL_LOCK:
        if _LOADED_FASTER_MODEL is not None and _LOADED_FASTER_MODEL[:2] == (model_name, threads):
            return _LOADED_FASTER_MODEL[2]

        # Explicitly release previous model before allocating new weights (important on 8 GB RAM).
        _LOADED_FASTER_MODEL = None
        gc.collect()

        from faster_whisper import WhisperModel

        model = WhisperModel(
            model_name,
            device="cpu",
            compute_type="int8",
            cpu_threads=threads,
            num_workers=1,
        )
        _LOADED_FASTER_MODEL = (model_name, threads, model)
        return model


def _transcribe_windows(audio_path, decode, language, progress, cancel_event):
    try:
        audio = wave.open(str(audio_path), "rb")
    except (wave.Error, EOFError):
        return decode(audio_path, language, progress)

    with audio:
        total = audio.getnframes()
        max_frames = _SAMPLE_RATE * _WINDOW_SECONDS
        if (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) != (1, 2, _SAMPLE_RATE) or total <= max_frames:
            return decode(audio_path, language, progress)

        segments = []
        count = 0
        start = 0
        detected = None
        detected_probability = None
        first_detection = None
        first_probability = None
        engine = "faster-whisper"
        while start < total:
            if cancel_event and cancel_event.is_set():
                raise CancelledTranscriptionError("Transcription cancelled.")
            samples = np.frombuffer(audio.readframes(max_frames), dtype="<i2")
            if not len(samples):
                break
            length = len(samples)
            if length == max_frames and start + length < total:
                # Prefer a quiet boundary instead of cutting a word at exactly 90 seconds.
                frame = _SAMPLE_RATE // 20
                tail = samples[-frame * 30:].astype(np.int32).reshape(-1, frame)
                length -= (len(tail) - int(np.abs(tail).mean(axis=1).argmin())) * frame - frame // 2
                audio.setpos(start + length)
            window = samples[:length].astype(np.float32)
            window /= 32768.0

            def window_progress(value, label):
                if progress:
                    progress((start + length * value) / total, label)

            result = decode(window, language or detected, window_progress)
            if detected is None and result.text.strip():
                if first_detection is None:
                    first_detection = result.detected_language
                    first_probability = result.detected_probability
                if result.detected_probability is None or result.detected_probability >= 0.6:
                    detected = result.detected_language
                    detected_probability = result.detected_probability
            offset = start / _SAMPLE_RATE
            for segment in result.segments:
                segments.append(TranscriptSegment(offset + segment.start, offset + segment.end, segment.text))
            if not result.segments and result.text.strip():
                segments.append(TranscriptSegment(offset, (start + length) / _SAMPLE_RATE, result.text))
            engine = result.engine_used
            count += result.segment_count
            start += length
        return TranscriptResult(
            text=assemble_paragraphs(segments), detected_language=detected or first_detection or language,
            detected_probability=detected_probability if detected else first_probability, segment_count=count,
            segments=tuple(segments), engine_used=engine,
        )


def transcribe_audio(
    audio_path: Path,
    *,
    model_name: str,
    language_code: str | None,
    engine: str = "faster-whisper",
    initial_prompt: str | None = None,
    hotwords: str | None = None,
    beam_size: int = 5,
    auto_fallback_language: str | None = None,
    accepted_auto_languages: set[str] | None = None,
    progress_callback: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
    duration_hint: float | None = None,
) -> TranscriptResult:
    if cancel_event and cancel_event.is_set():
        raise CancelledTranscriptionError("Transcription cancelled.")

    if engine == "mlx-whisper" and not is_mlx_available():
        raise RuntimeError("Optional Apple Silicon acceleration is not ready. Choose a CPU engine or complete MLX setup.")
    chosen_engine = engine

    if progress_callback:
        engine_label = {
            "mlx-whisper": "Apple Silicon GPU", EFFICIENCY_ENGINE: "Efficiency, 2 CPU threads",
        }.get(chosen_engine, "local speech model")
        progress_callback(0.08, f"Loading {model_name} ({engine_label}). First download may take a moment.")

    threads = EFFICIENCY_THREADS if engine == EFFICIENCY_ENGINE else None
    model = get_model(model_name, cpu_threads=threads) if engine != "mlx-whisper" else None
    batched = None
    if model is not None:
        from faster_whisper import BatchedInferencePipeline

        batched = BatchedInferencePipeline(model=model)
    if progress_callback:
        progress_callback(0.18, "Transcribing with Apple Silicon GPU" if model is None else "Analyzing speech segments")

    def decode(source, language, progress):
        if model is None:
            result = _run_mlx_transcription(
                source, model_name=model_name, language_code=language,
                initial_prompt=initial_prompt, progress_callback=None,
                cancel_event=cancel_event,
            )
            if progress:
                progress(1.0, "Processed audio window")
            return result
        return _run_faster_whisper_transcription(
            model, batched, source, language_code=language, initial_prompt=initial_prompt,
            hotwords=hotwords, beam_size=beam_size, progress_callback=progress,
            progress_start=0, progress_span=0.96, cancel_event=cancel_event,
            duration_hint=duration_hint if isinstance(source, Path) else len(source) / _SAMPLE_RATE,
        )

    def report(value, label):
        if progress_callback:
            progress_callback(0.18 + 0.80 * value, label)

    result = _transcribe_windows(audio_path, decode, language_code, report, cancel_event)

    retry_reason = _retry_reason(
        result,
        requested_language=language_code,
        accepted_auto_languages=accepted_auto_languages,
    )
    if retry_reason and auto_fallback_language:
        if progress_callback:
            progress_callback(0.12, f"Auto-detect looked unreliable; retrying as {auto_fallback_language}")
        fallback = _transcribe_windows(audio_path, decode, auto_fallback_language, report, cancel_event)
        if progress_callback:
            progress_callback(1.0, "Transcription complete")
        return TranscriptResult(
            text=fallback.text,
            detected_language=fallback.detected_language,
            detected_probability=fallback.detected_probability,
            segment_count=fallback.segment_count,
            segments=fallback.segments,
            retried_with_language=auto_fallback_language,
            retry_reason=retry_reason,
            engine_used=chosen_engine,
        )

    if progress_callback:
        progress_callback(1.0, "Transcription complete")
    return replace(result, engine_used=chosen_engine)


def _run_faster_whisper_transcription(
    model: WhisperModel,
    batched: BatchedInferencePipeline,
    audio_path: Path | np.ndarray,
    *,
    language_code: str | None,
    initial_prompt: str | None,
    hotwords: str | None,
    beam_size: int,
    progress_callback: ProgressCallback | None,
    progress_start: float,
    progress_span: float,
    cancel_event: threading.Event | None = None,
    duration_hint: float | None = None,
) -> TranscriptResult:
    vad_params = {
        "threshold": 0.45,
        "min_speech_duration_ms": 200,
        "min_silence_duration_ms": 500,
        "speech_pad_ms": 400,
    }

    common_kwargs = {
        "language": language_code,
        "beam_size": beam_size,
        "best_of": max(1, min(beam_size, 5)),
        "initial_prompt": initial_prompt,
        "hotwords": hotwords,
        "condition_on_previous_text": True,
        "prompt_reset_on_temperature": 0.5,
        "temperature": (0.0, 0.2, 0.4, 0.6, 0.8, 1.0),
        "compression_ratio_threshold": 2.4,
        "log_prob_threshold": -1.0,
        "no_speech_threshold": 0.55,
        "repetition_penalty": 1.0,
        "no_repeat_ngram_size": 0,
        "hallucination_silence_threshold": 1.5,
        "language_detection_threshold": 0.6,
        "language_detection_segments": 3,
        "vad_filter": True,
        "vad_parameters": vad_params,
    }

    source = str(audio_path) if isinstance(audio_path, Path) else audio_path
    if duration_hint is None or duration_hint >= 30:
        segments, info = batched.transcribe(source, batch_size=2, without_timestamps=False, **common_kwargs)
    else:
        segments, info = model.transcribe(source, **common_kwargs)

    transcript_segments: list[TranscriptSegment] = []
    count = 0
    duration = max(float(getattr(info, "duration", 0.0) or duration_hint or 1.0), 1.0)

    for segment in segments:
        if cancel_event and cancel_event.is_set():
            raise CancelledTranscriptionError("Transcription cancelled.")
        cleaned = segment.text.strip()
        if cleaned:
            transcript_segments.append(
                TranscriptSegment(start=float(segment.start), end=float(segment.end), text=cleaned)
            )
        count += 1
        if progress_callback:
            progress = min(0.96, progress_start + (float(segment.end) / duration) * progress_span)
            progress_callback(progress, f"Transcribed {segment.end / 60:.1f} min / {duration / 60:.1f} min")

    if progress_callback:
        progress_callback(1.0, "Transcription complete")

    assembled = assemble_paragraphs(transcript_segments)
    return TranscriptResult(
        text=assembled,
        detected_language=getattr(info, "language", None),
        detected_probability=getattr(info, "language_probability", None),
        segment_count=count,
        segments=tuple(transcript_segments),
        engine_used="faster-whisper",
    )


def _run_mlx_transcription(
    audio_path: Path | np.ndarray,
    *,
    model_name: str,
    language_code: str | None,
    initial_prompt: str | None,
    progress_callback: ProgressCallback | None,
    cancel_event: threading.Event | None = None,
) -> TranscriptResult:
    import mlx_whisper  # type: ignore

    if cancel_event and cancel_event.is_set():
        raise CancelledTranscriptionError("Transcription cancelled.")

    repo = MLX_MODEL_REPOS.get(model_name, f"mlx-community/whisper-{model_name}-mlx")
    if progress_callback:
        progress_callback(0.25, f"Transcribing with Apple Silicon GPU ({model_name})")

    kwargs = {
        "path_or_hf_repo": repo,
        "temperature": (0.0, 0.2, 0.4, 0.6, 0.8, 1.0),
        "compression_ratio_threshold": 2.4,
        "logprob_threshold": -1.0,
        "no_speech_threshold": 0.55,
        "condition_on_previous_text": True,
        "initial_prompt": initial_prompt,
        "hallucination_silence_threshold": 1.5,
        "verbose": False,
    }
    if language_code:
        kwargs["language"] = language_code

    raw = mlx_whisper.transcribe(str(audio_path) if isinstance(audio_path, Path) else audio_path, **kwargs)

    if cancel_event and cancel_event.is_set():
        raise CancelledTranscriptionError("Transcription cancelled.")

    transcript_segments: list[TranscriptSegment] = []
    for seg in raw.get("segments", []) or []:
        text = str(seg.get("text", "")).strip()
        if text:
            transcript_segments.append(
                TranscriptSegment(
                    start=float(seg.get("start", 0.0)),
                    end=float(seg.get("end", 0.0)),
                    text=text,
                )
            )

    if progress_callback:
        progress_callback(1.0, "Transcription complete")

    assembled = assemble_paragraphs(transcript_segments) if transcript_segments else str(raw.get("text", "")).strip()
    return TranscriptResult(
        text=assembled,
        detected_language=raw.get("language"),
        detected_probability=None,
        segment_count=len(transcript_segments),
        segments=tuple(transcript_segments),
        engine_used="mlx-whisper",
    )


def _retry_reason(
    result: TranscriptResult,
    *,
    requested_language: str | None,
    accepted_auto_languages: set[str] | None,
) -> str | None:
    if requested_language is not None:
        return None

    if accepted_auto_languages and result.detected_language:
        if result.detected_language not in accepted_auto_languages:
            return f"detected unsupported language '{result.detected_language}'"

    if _looks_repetitive(result.text):
        return "detected repetitive hallucination"

    return None


def _looks_repetitive(text: str) -> bool:
    words = [word.strip(".,!?;:()[]{}\"'").lower() for word in text.split()]
    words = [word for word in words if word]
    if len(words) < 80:
        return False

    unique_ratio = len(set(words)) / len(words)
    if unique_ratio < 0.18:
        return True

    repeated_trigrams = 0
    seen: dict[tuple[str, str, str], int] = {}
    for index in range(len(words) - 2):
        trigram = (words[index], words[index + 1], words[index + 2])
        seen[trigram] = seen.get(trigram, 0) + 1
        if seen[trigram] >= 6:
            repeated_trigrams += 1

    return repeated_trigrams >= 3
