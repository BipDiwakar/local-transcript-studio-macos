from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

from .config import FileDetails, SUPPORTED_EXTENSIONS, VIDEO_EXTENSIONS


class MediaError(RuntimeError):
    """Raised when a media file cannot be inspected or converted."""


def find_media_binary(name: str) -> str:
    found = shutil.which(name)
    if found:
        return found

    for directory in ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"):
        candidate = Path(directory) / name
        if candidate.exists():
            return str(candidate)

    raise MediaError(
        f"{name} is not installed or is not available to the app. "
        "Install ffmpeg with: brew install ffmpeg"
    )


def extension_for(path_or_name: str) -> str:
    return Path(path_or_name).suffix.lower().lstrip(".")


def validate_extension(filename: str) -> str:
    extension = extension_for(filename)
    if extension not in SUPPORTED_EXTENSIONS:
        supported = ", ".join(sorted(SUPPORTED_EXTENSIONS))
        raise MediaError(f"Unsupported file type '.{extension}'. Supported formats: {supported}.")
    return extension


def human_size(size_bytes: int) -> str:
    value = float(size_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{value:.1f} GB"


def format_duration(seconds: float | None) -> str:
    if seconds is None:
        return "Unknown"
    total = int(round(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def probe_duration(path: Path) -> float | None:
    try:
        ffprobe = find_media_binary("ffprobe")
    except MediaError:
        return None

    command = [
        ffprobe,
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "json",
        str(path),
    ]
    try:
        result = subprocess.run(command, capture_output=True, text=True, check=True)
        payload = json.loads(result.stdout)
        duration = payload.get("format", {}).get("duration")
        return float(duration) if duration is not None else None
    except (FileNotFoundError, subprocess.CalledProcessError, json.JSONDecodeError, ValueError):
        return None


def probe_audio_stream(path: Path) -> dict[str, str | int | None]:
    """Return codec_name, sample_rate, and channels for the first audio stream."""
    try:
        ffprobe = find_media_binary("ffprobe")
    except MediaError:
        return {"codec_name": None, "sample_rate": None, "channels": None}

    command = [
        ffprobe,
        "-v",
        "error",
        "-select_streams",
        "a:0",
        "-show_entries",
        "stream=codec_name,sample_rate,channels",
        "-of",
        "json",
        str(path),
    ]
    try:
        result = subprocess.run(command, capture_output=True, text=True, check=True)
        streams = json.loads(result.stdout).get("streams", [])
        if not streams:
            return {"codec_name": None, "sample_rate": None, "channels": None}
        stream = streams[0]
        return {
            "codec_name": stream.get("codec_name"),
            "sample_rate": int(stream["sample_rate"]) if stream.get("sample_rate") else None,
            "channels": int(stream["channels"]) if stream.get("channels") else None,
        }
    except (FileNotFoundError, subprocess.CalledProcessError, json.JSONDecodeError, ValueError):
        return {"codec_name": None, "sample_rate": None, "channels": None}


def inspect_media(path: Path, original_name: str) -> FileDetails:
    extension = validate_extension(original_name)
    return FileDetails(
        name=original_name,
        extension=extension,
        size_bytes=path.stat().st_size,
        duration_seconds=probe_duration(path),
        is_video=extension in VIDEO_EXTENSIONS,
    )


def analyze_audio(path: Path, *, max_seconds: int = 120) -> dict[str, object]:
    """Inspect volume levels on up to the first `max_seconds` of audio."""
    ffmpeg = find_media_binary("ffmpeg")
    command = [
        ffmpeg,
        "-t",
        str(max_seconds),
        "-i",
        str(path),
        "-vn",
        "-af",
        "volumedetect",
        "-f",
        "null",
        "-",
    ]
    try:
        result = subprocess.run(command, capture_output=True, text=True, check=True)
    except subprocess.CalledProcessError as exc:
        result = exc

    output = f"{getattr(result, 'stdout', '')}\n{getattr(result, 'stderr', '')}"
    mean_match = re.search(r"mean_volume:\s*(-?\d+(?:\.\d+)?) dB", output)
    max_match = re.search(r"max_volume:\s*(-?\d+(?:\.\d+)?) dB", output)
    mean_volume = float(mean_match.group(1)) if mean_match else None
    max_volume = float(max_match.group(1)) if max_match else None

    issues: list[str] = []
    if mean_volume is not None and mean_volume < -28.0:
        issues.append("low average volume")
    if max_volume is not None and max_volume < -10.0:
        issues.append("quiet peaks")

    needs_normalization = bool(issues)
    if issues:
        quality = "Needs boost"
        suggestion = "Quiet recording detected; speech normalization will help."
    elif mean_volume is None:
        quality = "Unknown"
        suggestion = "Ready to transcribe."
    else:
        quality = "Good"
        suggestion = "Balanced levels detected."

    return {
        "quality": quality,
        "mean_volume": f"{mean_volume:.1f} dB" if mean_volume is not None else "Unknown",
        "max_volume": f"{max_volume:.1f} dB" if max_volume is not None else "Unknown",
        "mean_volume_db": mean_volume,
        "max_volume_db": max_volume,
        "needs_normalization": needs_normalization,
        "suggestion": suggestion,
    }


def extract_audio(
    input_path: Path,
    output_path: Path,
    *,
    normalize: bool = False,
    quiet_audio: bool | None = None,
) -> None:
    """Convert media to 16 kHz mono PCM WAV with fast speech-aware conditioning."""
    if quiet_audio is None and normalize:
        try:
            quiet_audio = bool(analyze_audio(input_path).get("needs_normalization", False))
        except MediaError:
            quiet_audio = False

    apply_dynaudnorm = bool(normalize and quiet_audio)
    apply_highpass = bool(normalize)

    # Fast path: already 16 kHz mono PCM WAV and no audio filter needed.
    if not apply_highpass and not apply_dynaudnorm and input_path.suffix.lower() == ".wav":
        stream = probe_audio_stream(input_path)
        if (
            stream.get("codec_name") == "pcm_s16le"
            and stream.get("sample_rate") == 16000
            and stream.get("channels") == 1
        ):
            if input_path.resolve() != output_path.resolve():
                shutil.copy2(input_path, output_path)
            return

    ffmpeg = find_media_binary("ffmpeg")
    command = [
        ffmpeg,
        "-y",
        "-i",
        str(input_path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
    ]
    filters: list[str] = []
    if apply_highpass:
        filters.append("highpass=f=80")
    if apply_dynaudnorm:
        filters.append("dynaudnorm=f=150:g=15:p=0.9:m=10")
    if filters:
        command.extend(["-af", ",".join(filters)])

    command.extend([
        "-c:a",
        "pcm_s16le",
        str(output_path),
    ])
    try:
        subprocess.run(command, capture_output=True, text=True, check=True)
    except subprocess.CalledProcessError as exc:
        message = exc.stderr.strip() or "ffmpeg could not extract audio from this file."
        raise MediaError(message) from exc


def list_audio_input_devices() -> list[dict[str, str]]:
    """Return available macOS AVFoundation audio input devices."""
    try:
        ffmpeg = find_media_binary("ffmpeg")
    except MediaError:
        return []

    result = subprocess.run(
        [ffmpeg, "-f", "avfoundation", "-list_devices", "true", "-i", ""],
        capture_output=True,
        text=True,
        check=False,
    )
    output = f"{result.stdout}\n{result.stderr}"
    devices: list[dict[str, str]] = []
    in_audio_section = False
    for line in output.splitlines():
        if "AVFoundation audio devices:" in line:
            in_audio_section = True
            continue
        if "AVFoundation video devices:" in line:
            in_audio_section = False
            continue
        if not in_audio_section:
            continue
        match = re.search(r"\[(\d+)\]\s+(.+?)\s*$", line)
        if match:
            devices.append({"index": match.group(1), "name": match.group(2)})
    return devices
