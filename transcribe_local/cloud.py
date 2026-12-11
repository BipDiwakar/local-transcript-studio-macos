"""Groq file transcription and Keychain access."""

import http.client
import json
import math
import re
import ssl
import uuid
from pathlib import Path
from threading import Event

from .transcription import CancelledTranscriptionError, TranscriptSegment

MODELS = ("whisper-large-v3", "whisper-large-v3-turbo")
SERVICE = "Local Transcript Studio - Groq"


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
