from __future__ import annotations

import threading
import subprocess
import sys
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest
import numpy as np

from transcribe_local import transcription


def test_importing_server_does_not_load_the_cpu_decoder():
    subprocess.run(
        [sys.executable, "-B", "-c",
         "import sys; import transcribe_local.server; "
         "assert not {'faster_whisper', 'docx', 'reportlab', 'mlx'}.intersection(sys.modules)"],
        check=True,
    )


def test_cpu_model_cache_respects_efficiency_thread_count(monkeypatch):
    models = []

    def make_model(name, *, cpu_threads, **kwargs):
        models.append((name, cpu_threads))
        return object()

    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=make_model))
    monkeypatch.setattr(transcription, "_LOADED_FASTER_MODEL", None)
    monkeypatch.setattr(transcription, "optimal_cpu_threads", lambda: 4)
    one = transcription.get_model("small")
    two = transcription.get_model("small", cpu_threads=2)
    assert two is not one
    assert transcription.get_model("small", cpu_threads=2) is two
    assert models == [("small", 4), ("small", 2)]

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


def test_long_pcm_is_bounded_with_contiguous_offsets(tmp_path, monkeypatch):
    monkeypatch.setattr(transcription, "_WINDOW_SECONDS", 2)
    path = tmp_path / "long.wav"
    rate = 16000
    samples = np.full(rate * 5, 1024, dtype="<i2")
    samples[rate:rate + 800] = 0
    with wave.open(str(path), "wb") as output:
        output.setparams((1, 2, rate, 0, "NONE", ""))
        output.writeframes(samples.tobytes())

    def decode(window, language, progress):
        assert window.dtype == np.float32
        assert len(window) <= rate * 2
        calls.append((window, language))
        progress(1, "Decoded")
        segment = transcription.TranscriptSegment(0, len(window) / rate, "Test")
        return transcription.TranscriptResult("Test", "en", 0.9, 1, (segment,))

    calls, updates = [], []
    result = transcription._transcribe_windows(path, decode, None, lambda p, _: updates.append(p), None)
    assert len(calls) > 1
    assert [language for _, language in calls] == [None] + ["en"] * (len(calls) - 1)
    np.testing.assert_array_equal(np.concatenate([window for window, _ in calls]), samples / 32768)
    assert result.segments[0].start == 0
    assert result.segments[-1].end == pytest.approx(5)
    assert all(a.end == pytest.approx(b.start) for a, b in zip(result.segments, result.segments[1:]))
    assert updates == sorted(updates) and updates[-1] == 1
