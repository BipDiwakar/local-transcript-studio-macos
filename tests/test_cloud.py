import io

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
