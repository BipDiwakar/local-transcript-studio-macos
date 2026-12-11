"""Groq file transcription and Keychain access."""

import http.client
import json
import math
import re
import ssl
import time
import uuid
import wave
from array import array
from pathlib import Path
from threading import Event
from typing import Callable

from .formatting import assemble_paragraphs
from .profile import KEYCHAIN_SERVICE
from .transcription import CancelledTranscriptionError, TranscriptResult, TranscriptSegment

MODELS = ("whisper-large-v3", "whisper-large-v3-turbo")
CHUNK_SECONDS = 600
MAX_RECORDING_SECONDS = 7200
SERVICE = KEYCHAIN_SERVICE


class CloudError(RuntimeError):
    pass


def _keychain():
    try:
        import Security as sec
    except ImportError as exc:
        raise CloudError("macOS Keychain is unavailable in this runtime.") from exc
    return sec, {sec.kSecClass: sec.kSecClassGenericPassword,
                 sec.kSecAttrService: SERVICE, sec.kSecAttrAccount: "groq"}


def get_key() -> str | None:
    sec, query = _keychain()
    status, data = sec.SecItemCopyMatching({**query, sec.kSecReturnData: True}, None)
    if status == sec.errSecItemNotFound:
        return None
    if status != sec.errSecSuccess:
        raise CloudError("Could not read the Groq key. Unlock your login Keychain and try again.")
    try:
        key = bytes(data).decode("ascii")
    except (TypeError, UnicodeError) as exc:
        raise CloudError("Replace the invalid Groq key in Settings.") from exc
    if not valid_key(key):
        raise CloudError("Replace the invalid Groq key in Settings.")
    return key


def valid_key(key: str) -> bool:
    return bool(re.fullmatch(r"gsk_[A-Za-z0-9_-]{20,180}", key))


def save_key(key: str) -> None:
    if not valid_key(key):
        raise CloudError("Enter a valid Groq API key.")
    sec, query = _keychain()
    from Foundation import NSData

    encoded = key.encode("ascii")
    data = NSData.dataWithBytes_length_(encoded, len(encoded))
    attributes = {sec.kSecValueData: data}
    status = sec.SecItemUpdate(query, attributes)
    if status == sec.errSecItemNotFound:
        status, _ = sec.SecItemAdd({**query, **attributes}, None)
    if status != sec.errSecSuccess:
        raise CloudError("Could not save the key to your login Keychain.")


def remove_key() -> None:
    sec, query = _keychain()
    if sec.SecItemDelete(query) not in (sec.errSecSuccess, sec.errSecItemNotFound):
        raise CloudError("Could not remove the key from your login Keychain.")


def request_chunk(path: Path, *, key: str, model: str, language: str | None, prompt: str,
                  cancel: Event | None = None) -> dict:
    boundary = uuid.uuid4().hex
    fields = {"model": model, "response_format": "verbose_json", "temperature": "0"}
    if language:
        fields["language"] = language
    if prompt:
        fields["prompt"] = prompt[:220]
    head = "".join(
        f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'
        for name, value in fields.items()
    )
    head += f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="audio.wav"\r\nContent-Type: audio/wav\r\n\r\n'
    prefix = head.encode("utf-8")
    suffix = f"\r\n--{boundary}--\r\n".encode("ascii")
    connection = http.client.HTTPSConnection("api.groq.com", timeout=45, context=ssl.create_default_context())
    try:
        if cancel is not None and cancel.is_set():
            raise CancelledTranscriptionError()
        connection.putrequest("POST", "/openai/v1/audio/transcriptions")
        connection.putheader("Authorization", "Bearer " + key)
        connection.putheader("Content-Type", "multipart/form-data; boundary=" + boundary)
        connection.putheader("Content-Length", str(len(prefix) + path.stat().st_size + len(suffix)))
        connection.endheaders(prefix)
        with path.open("rb") as audio:
            if cancel is None:
                connection.send(audio)
            else:
                while block := audio.read(256 * 1024):
                    if cancel.is_set():
                        raise CancelledTranscriptionError()
                    connection.send(block)
                if cancel.is_set():
                    raise CancelledTranscriptionError()
        connection.send(suffix)
        response = connection.getresponse()
        if response.status == 429:
            raise CloudError("Groq's rate limit was reached. Try later or choose Offline. No automatic retries or mode switches.")
        if response.status in (401, 403):
            raise CloudError("Groq did not accept the key. Check your API key and account access.")
        if response.status != 200:
            raise CloudError(f"Groq could not complete the request (HTTP {response.status}).")
        try:
            data = json.loads(response.read(4 * 1024 * 1024))
        except (UnicodeError, ValueError) as exc:
            raise CloudError("Groq returned an unexpected response.") from exc
        if not isinstance(data, dict) or not isinstance(data.get("text"), str):
            raise CloudError("Groq returned an unexpected response.")
        return data
    except (OSError, http.client.HTTPException, ValueError) as exc:
        raise CloudError("Could not finish the Groq request. Check your connection before retrying.") from exc
    finally:
        connection.close()


def _segments(data: dict, duration: float, offset: float) -> list[TranscriptSegment]:
    rows = data.get("segments")
    if not isinstance(rows, list) or not rows:
        rows = [{"start": 0, "end": duration, "text": data["text"]}]
    segments = []
    for row in rows:
        try:
            text = row["text"].strip()
            begin, end = float(row["start"]), float(row["end"])
            if not (math.isfinite(begin) and math.isfinite(end) and begin <= end):
                raise ValueError
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise CloudError("Groq returned invalid segment timings. Try again or choose Offline.") from exc
        if text:
            begin = max(0.0, min(duration, begin))
            end = max(begin, min(duration, end))
            segments.append(TranscriptSegment(offset + begin, offset + end, text))
    return segments


def _chunk_length(source: wave.Wave_read, start: int, total: int) -> int:
    limit = CHUNK_SECONDS * source.getframerate()
    if total - start <= limit:
        return total - start

    # Prefer a nearby quiet pause without exceeding the upload limit.
    block = source.getframerate() // 10
    boundary = start + limit
    source.setpos(boundary - 20 * block)
    sample = array("h", source.readframes(20 * block))
    for offset in range(19 * block, -1, -block):
        pcm = sample[offset:offset + block]
        if pcm and sum(value * value for value in pcm) / len(pcm) <= 180 ** 2:
            return limit - 19 * block + offset
    return limit


def transcribe_cloud(audio: Path, *, key: str, model: str, language: str | None, prompt: str,
                     progress: Callable[[float, str], None], cancel: Event,
                     checkpoint: dict[int, dict] | None = None) -> TranscriptResult:
    if checkpoint is None:
        checkpoint = {}
    segments = []
    languages = {}
    with wave.open(str(audio), "rb") as source:
        rate = source.getframerate()
        total = source.getnframes()
        if not total:
            raise CloudError("The recording has no audio.")
        if (rate, source.getnchannels(), source.getsampwidth()) != (16000, 1, 2):
            raise CloudError("Online transcription requires normalized 16 kHz audio.")
        if total > MAX_RECORDING_SECONDS * rate:
            raise CloudError("Online mode accepts up to two hours per recording. Choose Offline for longer files.")
        part = audio.with_name("request.wav")
        deadline = time.monotonic() + 1800
        start = 0
        index = 1
        while start < total:
            if cancel.is_set():
                raise CancelledTranscriptionError()
            if time.monotonic() > deadline:
                raise CloudError("Online transcription timed out. You can resume with the same settings.")
            count = _chunk_length(source, start, total)
            progress(0.08 + 0.9 * start / total, f"Groq: processing part {index}")
            offset, duration = start / rate, count / rate

            data = checkpoint.get(start)
            if data is None:
                source.setpos(start)
                with wave.open(str(part), "wb") as target:
                    target.setparams(source.getparams())
                    for frames in range(0, count, rate):
                        if cancel.is_set():
                            raise CancelledTranscriptionError()
                        target.writeframesraw(source.readframes(min(rate, count - frames)))
                data = request_chunk(part, key=key, model=model, language=language, prompt=prompt, cancel=cancel)
            segments.extend(_segments(data, duration, offset))
            checkpoint[start] = data
            if cancel.is_set():
                raise CancelledTranscriptionError()
            detected = data.get("language")
            if isinstance(detected, str) and detected:
                languages[detected] = languages.get(detected, 0) + count
            start += count
            index += 1
    segments.sort(key=lambda segment: segment.start)
    detected = max(languages, key=languages.get) if languages else language
    return TranscriptResult(assemble_paragraphs(segments), detected, None, len(segments), tuple(segments), engine_used=model)
