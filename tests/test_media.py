from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from transcribe_local.media import (
    MediaError,
    analyze_audio,
    extract_audio,
    format_duration,
    human_size,
    inspect_media,
    list_audio_input_devices,
    probe_audio_stream,
    validate_extension,
)


def test_media_helpers_and_validation():
    assert validate_extension("clip.MP4") == "mp4"
    with pytest.raises(MediaError):
        validate_extension("notes.txt")
    assert human_size(1536) == "1.5 KB"
    assert format_duration(3665) == "1:01:05"


def test_inspect_analyze_and_extract_wav(tmp_path: Path):
    src = tmp_path / "tone.wav"
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=1.5",
            "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(src),
        ],
        capture_output=True,
        check=True,
    )
    details = inspect_media(src, "tone.wav")
    assert details.duration_seconds is not None and details.duration_seconds > 1.0
    stream = probe_audio_stream(src)
    assert stream == {"codec_name": "pcm_s16le", "sample_rate": 16000, "channels": 1}

    quality = analyze_audio(src)
    assert quality["quality"] in {"Good", "Needs boost", "Unknown"}

    out_fast = tmp_path / "fast.wav"
    extract_audio(src, out_fast, normalize=False)
    assert out_fast.exists() and out_fast.stat().st_size == src.stat().st_size

    out_norm = tmp_path / "norm.wav"
    extract_audio(src, out_norm, normalize=True, quiet_audio=True)
    assert out_norm.exists() and out_norm.stat().st_size > 1000


def test_list_audio_input_devices():
    devices = list_audio_input_devices()
    assert isinstance(devices, list)
    for dev in devices:
        assert "index" in dev and "name" in dev
