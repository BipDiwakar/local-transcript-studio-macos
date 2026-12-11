from __future__ import annotations

import threading
import os
from types import SimpleNamespace

import numpy as np

from transcribe_local import live
from transcribe_local.live import LiveTranscriber, SAMPLE_RATE, deduplicate_overlap, split_buffer_at_low_energy


def test_clearing_drops_text_from_a_decode_already_in_progress(monkeypatch):
    events = []
    transcriber = LiveTranscriber(event_callback=events.append)
    samples = np.full(SAMPLE_RATE, 3000, dtype=np.int16).tobytes()
    transcriber.ingest_pcm_bytes(samples)
    decoding = threading.Event()
    finish = threading.Event()

    def decode(*args, **kwargs):
        decoding.set()
        assert finish.wait(3)
        return "Text from before clear.", "en"

    monkeypatch.setattr(transcriber, "_decode_samples", decode)
    worker = threading.Thread(target=transcriber._commit_current_buffer, kwargs={"split_tail": False})
    worker.start()
    try:
        assert decoding.wait(3)
        transcriber.clear()
    finally:
        finish.set()
        worker.join(timeout=3)
    assert not worker.is_alive()
    assert not transcriber.full_text and not transcriber.segments
    assert events[-1] == {"type": "cleared"}


def test_deduplicate_overlap_removes_repeated_boundary_words():
    committed = "We are testing the local live transcription pipeline"
    candidate = "live transcription pipeline with low latency updates."
    assert deduplicate_overlap(committed, candidate) == "with low latency updates."


def test_deduplicate_overlap_no_match():
    committed = "First sentence ended."
    candidate = "Second sentence started."
    assert deduplicate_overlap(committed, candidate) == "Second sentence started."


def test_split_buffer_at_low_energy_prefers_quiet_gap():
    sr = SAMPLE_RATE
    loud_a = np.full(int(4.0 * sr), 0.3, dtype=np.float32)
    quiet = np.full(int(0.3 * sr), 0.0001, dtype=np.float32)
    loud_b = np.full(int(0.8 * sr), 0.3, dtype=np.float32)
    combined = np.concatenate([loud_a, quiet, loud_b])

    commit_part, overlap_tail = split_buffer_at_low_energy(combined, search_tail_sec=2.0, keep_overlap_sec=0.2)
    assert len(commit_part) < len(combined)
    # Split should land within or near the quiet region (~4.0s to 4.3s)
    assert int(3.9 * sr) <= len(commit_part) <= int(4.4 * sr)
    assert len(overlap_tail) > 0


def test_live_transcriber_ingest_pcm_tracks_speech_and_silence():
    events = []
    lt = LiveTranscriber(event_callback=events.append)

    speech_pcm = (np.sin(np.linspace(0, 40, 1600)) * 8000).astype(np.int16).tobytes()
    silence_pcm = np.zeros(1600, dtype=np.int16).tobytes()

    for _ in range(8):
        lt.ingest_pcm_bytes(speech_pcm)
    assert lt._speech_detected is True
    assert lt._buffered_samples == 8 * 1600

    for _ in range(12):
        lt.ingest_pcm_bytes(silence_pcm)
    assert lt._silence_elapsed >= 1.1
    assert any(e["type"] == "level" for e in events)


def test_quiet_speech_commits_after_first_pause_without_partial_decode(monkeypatch):
    events = []
    transcriber = LiveTranscriber(event_callback=events.append)
    silence = bytes(live.CHUNK_SAMPLES * 2)
    quiet_pcm = (np.sin(np.linspace(0, 40, live.CHUNK_SAMPLES)) * 235).astype(np.int16).tobytes()
    for _ in range(6):
        transcriber.ingest_pcm_bytes(silence)
    for _ in range(9):
        transcriber.ingest_pcm_bytes(quiet_pcm)
    for _ in range(8):
        transcriber.ingest_pcm_bytes(silence)
    calls = []

    def decode(samples, *, beam_size):
        calls.append((len(samples), beam_size))
        transcriber._stop_event.set()
        return "Quiet speech.", "en"

    monkeypatch.setattr(transcriber, "_decode_samples", decode)
    worker = threading.Thread(target=transcriber._worker_loop, daemon=True)
    worker.start()
    worker.join(timeout=2)
    assert not worker.is_alive()
    assert len(calls) == 1 and calls[0][1] == 2
    assert [event["segment"]["text"] for event in events if event["type"] == "committed"] == ["Quiet speech."]


def test_slow_decoder_does_not_hold_stop_or_publish_stale_caption(monkeypatch):
    events = []
    transcriber = LiveTranscriber(event_callback=events.append)
    transcriber.ingest_pcm_bytes(np.full(SAMPLE_RATE, 3000, dtype=np.int16).tobytes())
    decoding = threading.Event()
    finish = threading.Event()

    def decode(*args, **kwargs):
        decoding.set()
        assert finish.wait(3)
        return "Too late.", "en"

    monkeypatch.setattr(transcriber, "_decode_samples", decode)
    monkeypatch.setattr(live, "DECODE_STOP_GRACE_SEC", 0.05)
    transcriber._worker_thread = threading.Thread(
        target=transcriber._commit_current_buffer, kwargs={"split_tail": False}, daemon=True
    )
    transcriber._worker_thread.start()
    try:
        assert decoding.wait(2)
        assert transcriber.stop(wait_for_decoder=True) is False
        assert transcriber._worker_thread.is_alive()
    finally:
        finish.set()
        transcriber.wait_for_decoder()
    assert not any(event["type"] == "committed" for event in events)


def test_backlogged_speech_stays_bounded_and_keeps_ordered_timestamps(monkeypatch):
    events = []
    transcriber = LiveTranscriber(event_callback=events.append)
    speech = np.full(live.CHUNK_SAMPLES, 3000, dtype=np.int16).tobytes()
    for _ in range(220):
        transcriber.ingest_pcm_bytes(speech)
    assert transcriber._buffered_samples <= live.MAX_BACKLOG_SEC * SAMPLE_RATE
    assert sum(event["type"] == "capture_warning" for event in events) == 1
    windows = []

    def decode(samples, *, beam_size):
        windows.append(len(samples))
        return ("First phrase." if len(windows) == 1 else "Next statement."), "en"

    monkeypatch.setattr(transcriber, "_decode_samples", decode)
    transcriber._commit_current_buffer(split_tail=True)
    transcriber._commit_current_buffer(split_tail=True)
    assert max(windows) <= live.MAX_WINDOW_SEC * SAMPLE_RATE
    assert transcriber.segments[0]["start"] < transcriber.segments[1]["start"]
    assert abs(transcriber.segments[0]["end"] - transcriber.segments[1]["start"] - live.OVERLAP_KEEP_SEC) < 0.02


def test_microphone_reports_listening_only_after_pcm_arrives():
    events = []
    transcriber = LiveTranscriber(event_callback=events.append)
    reader, writer = os.pipe()
    with os.fdopen(reader, "rb") as source, os.fdopen(writer, "wb", buffering=0) as mic:
        transcriber._process = SimpleNamespace(stdout=source)
        worker = threading.Thread(target=transcriber._reader_loop, daemon=True)
        worker.start()
        assert not events
        mic.write(bytes(live.CHUNK_SAMPLES * 2))
        mic.close()
        worker.join(timeout=2)
    assert not worker.is_alive()
    assert [event["type"] for event in events] == ["status", "level", "error"]
    assert events[0]["state"] == "listening"


def test_microphone_with_no_audio_exits_with_actionable_error(monkeypatch):
    events = []
    transcriber = LiveTranscriber(event_callback=events.append)
    monkeypatch.setattr(live, "MIC_FRAME_TIMEOUT_SEC", 0.05)
    reader, writer = os.pipe()
    with os.fdopen(reader, "rb") as source, os.fdopen(writer, "wb") as _mic:
        transcriber._process = SimpleNamespace(stdout=source)
        worker = threading.Thread(target=transcriber._reader_loop, daemon=True)
        worker.start()
        worker.join(timeout=2)
    assert not worker.is_alive()
    assert transcriber._stop_event.is_set()
    assert events[0]["type"] == "error" and "No microphone audio" in events[0]["message"]


def test_separate_live_phrases_can_repeat_the_same_words(monkeypatch):
    transcriber = LiveTranscriber(event_callback=lambda event: None)
    speech = np.full(SAMPLE_RATE, 3000, dtype=np.int16).tobytes()
    monkeypatch.setattr(transcriber, "_decode_samples", lambda *args, **kwargs: ("Please repeat that.", "en"))
    for _ in range(2):
        transcriber.ingest_pcm_bytes(speech)
        transcriber._commit_current_buffer(split_tail=False)
    assert [segment["text"] for segment in transcriber.segments] == ["Please repeat that.", "Please repeat that."]


def test_efficiency_live_reuses_model_on_two_threads(monkeypatch):
    models = []

    def get_model(name, *, cpu_threads):
        models.append((name, cpu_threads))
        return SimpleNamespace(transcribe=lambda *args, **kwargs: ([SimpleNamespace(text="Speech.")],
                                                                  SimpleNamespace(language="pt")))

    monkeypatch.setattr(live, "get_model", get_model)
    transcriber = LiveTranscriber(engine="efficiency", language_code="pt", event_callback=lambda event: None)
    assert transcriber._decode_samples(np.ones(SAMPLE_RATE, dtype=np.float32), beam_size=2) == ("Speech.", "pt")
    assert models == [("small", 2)]
