from __future__ import annotations

import gc
import os
import platform
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from faster_whisper import BatchedInferencePipeline, WhisperModel

from .config import MLX_MODEL_REPOS
from .formatting import assemble_paragraphs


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
_LOADED_FASTER_MODEL: tuple[str, WhisperModel, BatchedInferencePipeline] | None = None


def optimal_cpu_threads() -> int:
    """Choose thread count tuned for Apple Silicon P-cores or general CPUs."""
    cores = os.cpu_count() or 4
    if platform.machine().lower() == "arm64":
        # M1/M-series perform best keeping decoding on performance cores (4-6 threads).
        return min(max(4, cores // 2), 6)
    return min(max(4, cores), 8)


def is_mlx_available() -> bool:
    if platform.system() != "Darwin" or platform.machine().lower() != "arm64":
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
    gc.collect()


def get_model(model_name: str) -> WhisperModel:
    """Return a cached WhisperModel instance, unloading any different cached model first."""
    model, _ = _get_faster_whisper_pair(model_name)
    return model


def _get_faster_whisper_pair(model_name: str) -> tuple[WhisperModel, BatchedInferencePipeline]:
    global _LOADED_FASTER_MODEL
    with _MODEL_LOCK:
        if _LOADED_FASTER_MODEL is not None and _LOADED_FASTER_MODEL[0] == model_name:
            return _LOADED_FASTER_MODEL[1], _LOADED_FASTER_MODEL[2]

        # Explicitly release previous model before allocating new weights (important on 8 GB RAM).
        _LOADED_FASTER_MODEL = None
        gc.collect()

        threads = optimal_cpu_threads()
        model = WhisperModel(
            model_name,
            device="cpu",
            compute_type="int8",
            cpu_threads=threads,
            num_workers=1,
        )
        batched = BatchedInferencePipeline(model=model)
        _LOADED_FASTER_MODEL = (model_name, model, batched)
        return model, batched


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

    chosen_engine = engine if (engine == "mlx-whisper" and is_mlx_available()) else "faster-whisper"

    if progress_callback:
        engine_label = "Apple Silicon GPU" if chosen_engine == "mlx-whisper" else "local speech model"
        progress_callback(0.08, f"Loading {model_name} ({engine_label}). First download may take a moment.")

    if chosen_engine == "mlx-whisper":
        result = _run_mlx_transcription(
            audio_path,
            model_name=model_name,
            language_code=language_code,
            initial_prompt=initial_prompt,
            progress_callback=progress_callback,
            cancel_event=cancel_event,
        )
    else:
        model, batched = _get_faster_whisper_pair(model_name)
        if progress_callback:
            progress_callback(0.18, "Analyzing speech segments")
        result = _run_faster_whisper_transcription(
            model,
            batched,
            audio_path,
            language_code=language_code,
            initial_prompt=initial_prompt,
            hotwords=hotwords,
            beam_size=beam_size,
            progress_callback=progress_callback,
            progress_start=0.18,
            progress_span=0.77,
            cancel_event=cancel_event,
            duration_hint=duration_hint,
        )

    retry_reason = _retry_reason(
        result,
        requested_language=language_code,
        accepted_auto_languages=accepted_auto_languages,
    )
    if retry_reason and auto_fallback_language:
        if progress_callback:
            progress_callback(0.12, f"Auto-detect looked unreliable; retrying as {auto_fallback_language}")
        if chosen_engine == "mlx-whisper":
            fallback = _run_mlx_transcription(
                audio_path,
                model_name=model_name,
                language_code=auto_fallback_language,
                initial_prompt=initial_prompt,
                progress_callback=progress_callback,
                cancel_event=cancel_event,
            )
        else:
            model, batched = _get_faster_whisper_pair(model_name)
            fallback = _run_faster_whisper_transcription(
                model,
                batched,
                audio_path,
                language_code=auto_fallback_language,
                initial_prompt=initial_prompt,
                hotwords=hotwords,
                beam_size=beam_size,
                progress_callback=progress_callback,
                progress_start=0.18,
                progress_span=0.77,
                cancel_event=cancel_event,
                duration_hint=duration_hint,
            )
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

    return result


def _run_faster_whisper_transcription(
    model: WhisperModel,
    batched: BatchedInferencePipeline,
    audio_path: Path,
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
    use_batched = duration_hint is None or duration_hint >= 30.0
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

    if use_batched:
        segments, info = batched.transcribe(
            str(audio_path),
            batch_size=8,
            without_timestamps=False,
            **common_kwargs,
        )
    else:
        segments, info = model.transcribe(
            str(audio_path),
            **common_kwargs,
        )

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
    audio_path: Path,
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

    raw = mlx_whisper.transcribe(str(audio_path), **kwargs)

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
