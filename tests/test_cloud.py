import io
import threading
import wave

import pytest

from transcribe_local import cloud


@pytest.mark.parametrize(("status", "reply", "error"), [
    (200, b'{"text": "Example caption."}', None),
    (200, b'invalid json', "unexpected response"),
    (200, b'{"text": null}', "unexpected response"),
    (401, b'', "did not accept the key"),
    (429, b'', "rate limit"),
    (503, b'', "HTTP 503"),
    (None, b'', "Check your connection"),
])
def test_groq_https_request_closes_and_never_retries(tmp_path, monkeypatch, status, reply, error):
    clip = tmp_path / "example.wav"
    clip.write_bytes(b"RIFF example audio")
    calls = []

    class Connection:
        def __init__(self, host, **kwargs):
            assert host == "api.groq.com"
            assert kwargs["timeout"] > 0
            assert kwargs["context"].check_hostname

        def putrequest(self, method, target):
            calls.append((method, target))

        def putheader(self, *args):
            pass

        def endheaders(self, prefix):
            assert b'filename="audio.wav"' in prefix

        def send(self, data):
            if hasattr(data, "read"):
                assert data.read(4) == b"RIFF"

        def getresponse(self):
            if status is None:
                raise TimeoutError
            response = io.BytesIO(reply)
            response.status = status
            return response

        def close(self):
            calls.append("closed")

    monkeypatch.setattr(cloud.http.client, "HTTPSConnection", Connection)
    options = dict(key="sample", model=cloud.MODELS[0], language="en", prompt="")
    if error:
        with pytest.raises(cloud.CloudError, match=error):
            cloud.request_chunk(clip, **options)
    else:
        assert cloud.request_chunk(clip, **options)["text"] == "Example caption."
    assert calls == [("POST", "/openai/v1/audio/transcriptions"), "closed"]


def test_provider_timing_must_be_finite():
    data = {"text": "Example.", "segments": [{"start": "NaN", "end": 0.8, "text": "Example."}]}
    with pytest.raises(cloud.CloudError, match="timings"):
        cloud._segments(data, duration=1, offset=0)


def write_wave(file, seconds):
    with wave.open(str(file), "wb") as target:
        target.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        for _ in range(seconds):
            target.writeframes(bytes(32000))


def test_one_hour_cloud_transcription_uses_bounded_parts_and_absolute_timing(tmp_path, monkeypatch):
    audio = tmp_path / "long.wav"
    write_wave(audio, 3600)
    sizes = []

    def request(path, **options):
        sizes.append(path.stat().st_size)
        assert options["language"] == "pt"
        return {"text": "Exemplo.", "language": "pt", "segments": [{"start": 2, "end": 4, "text": "Exemplo."}]}

    monkeypatch.setattr(cloud, "request_chunk", request)
    result = cloud.transcribe_cloud(audio, key="sample", model=cloud.MODELS[0], language="pt", prompt="",
                                    cancel=threading.Event(), progress=lambda *_: None)
    assert len(sizes) == 6 and max(sizes) < 25_000_000
    assert [segment.start for segment in result.segments] == [2 + 600 * i for i in range(6)]
    assert result.detected_language == "pt"


def test_split_prefers_a_pause_near_the_upload_boundary(tmp_path, monkeypatch):
    source = tmp_path / "pauses.wav"
    monkeypatch.setattr(cloud, "CHUNK_SECONDS", 3)
    loud = b"\x00\x10" * 16000
    with wave.open(str(source), "wb") as target:
        target.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        target.writeframes(loud * 2 + bytes(16000) + loud * 2)
    with wave.open(str(source), "rb") as audio:
        frames = cloud._chunk_length(audio, 0, audio.getnframes())
    assert 2 * 16000 < frames <= 2.5 * 16000


def test_retry_reuses_finished_parts_after_quota_stop(tmp_path, monkeypatch):
    clip = tmp_path / "short.wav"
    write_wave(clip, 7)
    monkeypatch.setattr(cloud, "CHUNK_SECONDS", 3)
    calls = []

    def request(*args, **kwargs):
        calls.append(True)
        if len(calls) == 2:
            raise cloud.CloudError("Quota reached")
        return {"text": "Demo caption."}

    monkeypatch.setattr(cloud, "request_chunk", request)
    checkpoint = {}
    params = dict(key="sample", model=cloud.MODELS[0], language="en", prompt="", cancel=threading.Event(),
                  progress=lambda *_: None, checkpoint=checkpoint)
    with pytest.raises(cloud.CloudError, match="Quota"):
        cloud.transcribe_cloud(clip, **params)
    assert set(checkpoint) == {0}
    result = cloud.transcribe_cloud(clip, **params)
    assert len(calls) == 4
    assert [segment.start for segment in result.segments] == [0, 3, 6]


def test_cancellation_keeps_completed_part_but_does_not_send_another(tmp_path, monkeypatch):
    clip = tmp_path / "short.wav"
    write_wave(clip, 7)
    monkeypatch.setattr(cloud, "CHUNK_SECONDS", 3)
    cancel = threading.Event()
    calls = []

    def request(*args, **params):
        assert params["cancel"] is cancel
        calls.append(True)
        cancel.set()
        return {"text": "Saved first caption."}

    monkeypatch.setattr(cloud, "request_chunk", request)
    checkpoint = {}
    with pytest.raises(cloud.CancelledTranscriptionError):
        cloud.transcribe_cloud(clip, key="sample", model=cloud.MODELS[0], language="en", prompt="",
                               progress=lambda *_: None, cancel=cancel, checkpoint=checkpoint)
    assert len(calls) == len(checkpoint) == 1
