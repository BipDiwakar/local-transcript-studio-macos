from __future__ import annotations

import threading
from pathlib import Path

import pytest

from transcribe_local.transcription import (
    CancelledTranscriptionError,
    build_hotwords,
    build_initial_prompt,
    optimal_cpu_threads,
    transcribe_audio,
)


def test_prompt_and_thread_helpers():
    prompt = build_initial_prompt("Orchid, API\nKPI")
    assert prompt is not None and "Orchid, API, KPI" in prompt
    assert build_hotwords("Orchid, API") == "Orchid, API"
    assert build_initial_prompt("  \n ") is None
    assert 4 <= optimal_cpu_threads() <= 8


def test_transcribe_cancellation_before_start(tmp_path: Path):
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(CancelledTranscriptionError):
        transcribe_audio(
            tmp_path / "dummy.wav",
            model_name="tiny",
            language_code="en",
            cancel_event=cancel,
        )
