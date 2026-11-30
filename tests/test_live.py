from __future__ import annotations

import numpy as np

from transcribe_local.live import LiveTranscriber, SAMPLE_RATE, deduplicate_overlap, split_buffer_at_low_energy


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
