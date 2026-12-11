import threading
import time

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from transcribe_local import server
from transcribe_local.live_translation import LocalTranslator


SOCKET_URL = "ws://127.0.0.1/api/live"


class FakeCapture:
    def __init__(self, *, event_callback, **options):
        self.emit = event_callback
        self.options = options
        self.waited_for_decoder = False

    def start(self):
        self.emit({"type": "status", "state": "listening"})

    def pause(self):
        self.emit({"type": "status", "state": "paused"})

    def resume(self):
        self.emit({"type": "status", "state": "listening"})

    def clear(self):
        self.emit({"type": "cleared"})

    def stop(self, *, wait_for_decoder=False):
        self.waited_for_decoder = wait_for_decoder
        self.emit({"type": "committed", "full_text": "Final sample",
                   "segment": {"start": 0.3, "end": 1.4, "text": "Final sample"}})
        self.emit({"type": "status", "state": "stopped"})


@pytest.fixture
def capture_client(monkeypatch):
    instances = []

    def make_capture(**kwargs):
        capture = FakeCapture(**kwargs)
        instances.append(capture)
        return capture

    monkeypatch.setattr(server, "LiveTranscriber", make_capture)
    monkeypatch.setattr(server, "clear_model_cache", lambda: None)
    with TestClient(server.app, base_url="http://127.0.0.1") as client:
        yield client, instances


def test_live_stop_delivers_final_captions_and_releases_inference(capture_client):
    client, captures = capture_client
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(SOCKET_URL, headers={"Origin": "https://outside.invalid"}):
            pytest.fail("Cross-origin microphone control was accepted")

    with client.websocket_connect(SOCKET_URL) as socket:
        socket.send_json({"action": "start", "device_index": ":invalid"})
        assert socket.receive_json()["type"] == "error"
        socket.send_json({"action": "start", "language_label": "Portuguese"})
        assert socket.receive_json()["state"] == "listening"
        assert captures[0].options["language_code"] == "pt"
        assert server._INFERENCE_SLOT.locked()
        socket.send_json({"action": "stop"})
        assert socket.receive_json()["full_text"] == "Final sample"
        assert socket.receive_json()["state"] == "stopped"
        with pytest.raises(WebSocketDisconnect):
            socket.receive_json()
    assert captures[0].waited_for_decoder
    assert not server._INFERENCE_SLOT.locked()


def test_live_controls_keep_the_same_microphone_session(capture_client):
    client, captures = capture_client
    with client.websocket_connect(SOCKET_URL) as socket:
        socket.send_json({"action": "start"})
        assert socket.receive_json()["state"] == "listening"
        socket.send_json({"action": "pause"})
        assert socket.receive_json()["state"] == "paused"
        socket.send_json({"action": "resume"})
        assert socket.receive_json()["state"] == "listening"
        socket.send_json({"action": "clear"})
        assert socket.receive_json() == {"type": "cleared"}
        socket.send_json({"action": "stop"})
        assert socket.receive_json()["type"] == "committed"
        assert socket.receive_json()["state"] == "stopped"
    assert len(captures) == 1


def test_microphone_failure_closes_the_socket_without_blocking_a_file_job(capture_client, tmp_path, monkeypatch):
    client, captures = capture_client
    source = tmp_path / "demo.wav"
    source.touch()
    media = server.UploadedMedia("demo", source, source.name, "wav", 0, 0.1, False, {})
    monkeypatch.setattr(server, "_MEDIA_STORE", {media.media_id: media})
    monkeypatch.setattr(server, "_JOBS", {})
    monkeypatch.setattr(server, "_process_recording", lambda *args: {"text": "Demo"})

    with client.websocket_connect(SOCKET_URL) as socket:
        socket.send_json({"action": "start"})
        assert socket.receive_json()["state"] == "listening"
        assert client.post("/api/transcribe/start", json={"media_id": "demo"}).status_code == 409
        with client.websocket_connect(SOCKET_URL) as second_socket:
            second_socket.send_json({"action": "start"})
            assert second_socket.receive_json()["type"] == "error"
            second_socket.send_json({"action": "stop"})
            with pytest.raises(WebSocketDisconnect):
                second_socket.receive_json()
        captures[0].emit({"type": "error", "message": "Input ended."})
        assert socket.receive_json()["message"] == "Input ended."
        with pytest.raises(WebSocketDisconnect):
            socket.receive_json()

    deadline = time.monotonic() + 3
    while server._INFERENCE_SLOT.locked() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert captures[0].waited_for_decoder
    response = client.post("/api/transcribe/start", json={"media_id": "demo"})
    assert response.status_code == 200
    endpoint = f"/api/transcribe/status/{response.json()['job_id']}"
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        if client.get(endpoint).json()["status"] == "completed":
            break
        time.sleep(0.01)
    else:
        pytest.fail("File job did not finish after Live stopped")


@pytest.mark.parametrize(("language", "source", "target"), [("Portuguese", "pt", "en"), ("English", "en", "pt")])
def test_live_translation_keeps_original_and_timing(capture_client, monkeypatch, language, source, target):
    client, _ = capture_client
    monkeypatch.setattr(server, "translation_runtime_available", lambda: True)
    monkeypatch.setattr(LocalTranslator, "installed", lambda self, code: code == source)
    monkeypatch.setattr(LocalTranslator, "translate", lambda self, text, code: f"{code}: {text}")
    with client.websocket_connect(SOCKET_URL) as socket:
        socket.send_json({"action": "start", "language_label": language, "translate": True})
        assert socket.receive_json()["state"] == "listening"
        socket.send_json({"action": "stop"})
        assert socket.receive_json()["segment"]["text"] == "Final sample"
        translated = socket.receive_json()
        assert translated == {"type": "translated", "language": target,
                              "segment": {"start": 0.3, "end": 1.4, "text": f"{source}: Final sample"}}
        assert socket.receive_json()["state"] == "stopped"


def test_live_translation_failure_does_not_stop_original_captions(capture_client, monkeypatch):
    client, captures = capture_client
    monkeypatch.setattr(server, "translation_runtime_available", lambda: True)
    monkeypatch.setattr(LocalTranslator, "installed", lambda self, source: True)

    def fail(*args):
        raise RuntimeError("Unexpected decoder failure")

    monkeypatch.setattr(LocalTranslator, "translate", fail)
    with client.websocket_connect(SOCKET_URL) as socket:
        socket.send_json({"action": "start", "language_label": "English", "translate": True})
        assert socket.receive_json()["state"] == "listening"
        captures[0].emit({"type": "committed", "segment": {"start": 0, "end": 1, "text": "First"}})
        assert socket.receive_json()["segment"]["text"] == "First"
        assert socket.receive_json()["type"] == "translation_warning"
        socket.send_json({"action": "stop"})
        assert socket.receive_json()["segment"]["text"] == "Final sample"
        assert socket.receive_json()["state"] == "stopped"


def test_live_translation_requires_explicit_install_and_supported_language(capture_client, monkeypatch):
    client, captures = capture_client
    monkeypatch.setattr(server, "translation_runtime_available", lambda: True)
    monkeypatch.setattr(LocalTranslator, "installed", lambda self, code: False)
    with client.websocket_connect(SOCKET_URL) as socket:
        socket.send_json({"action": "start", "language_label": "Portuguese", "translate": True})
        assert socket.receive_json()["type"] == "error"
        assert not captures
        socket.send_json({"action": "start", "language_label": "Portuguese"})
        assert socket.receive_json()["state"] == "listening"
        assert captures[0].options["language_code"] == "pt"


def test_clear_discards_in_flight_translation(capture_client, monkeypatch):
    client, captures = capture_client
    started, release = threading.Event(), threading.Event()
    monkeypatch.setattr(server, "translation_runtime_available", lambda: True)
    monkeypatch.setattr(LocalTranslator, "installed", lambda self, source: True)

    def translate(self, text, source):
        if text == "Old caption":
            started.set()
            assert release.wait(5)
        return "Translated: " + text

    monkeypatch.setattr(LocalTranslator, "translate", translate)
    with client.websocket_connect(SOCKET_URL) as socket:
        socket.send_json({"action": "start", "translate": True})
        assert socket.receive_json()["state"] == "listening"
        captures[0].emit({"type": "committed", "segment": {"start": 0, "end": 1, "text": "Old caption"}})
        assert socket.receive_json()["type"] == "committed"
        assert started.wait(5)
        socket.send_json({"action": "clear"})
        assert socket.receive_json()["type"] == "cleared"
        release.set()
        socket.send_json({"action": "stop"})
        assert socket.receive_json()["segment"]["text"] == "Final sample"
        assert socket.receive_json()["segment"]["text"] == "Translated: Final sample"
        assert socket.receive_json()["state"] == "stopped"


def test_live_stop_keeps_transcript_when_translation_is_too_slow(capture_client, monkeypatch):
    client, _ = capture_client
    release = threading.Event()
    monkeypatch.setattr(server, "translation_runtime_available", lambda: True)
    monkeypatch.setattr(server, "_LIVE_TRANSLATION_STOP_GRACE_SEC", 0.05)
    monkeypatch.setattr(LocalTranslator, "installed", lambda self, source: True)

    def translate(*args):
        release.wait(2)
        return "Too late."

    monkeypatch.setattr(LocalTranslator, "translate", translate)
    try:
        with client.websocket_connect(SOCKET_URL) as socket:
            socket.send_json({"action": "start", "translate": True})
            assert socket.receive_json()["state"] == "listening"
            socket.send_json({"action": "stop"})
            assert socket.receive_json()["type"] == "committed"
            assert socket.receive_json()["type"] == "translation_warning"
            assert socket.receive_json()["state"] == "stopped"
    finally:
        release.set()


def test_slow_live_decoder_releases_the_socket_but_not_the_slot(capture_client, monkeypatch):
    client, _ = capture_client
    release = threading.Event()
    monkeypatch.setattr(FakeCapture, "stop", lambda self, **kwargs: False)
    monkeypatch.setattr(FakeCapture, "wait_for_decoder", lambda self: release.wait(2), raising=False)
    try:
        with client.websocket_connect(SOCKET_URL) as socket:
            socket.send_json({"action": "start"})
            assert socket.receive_json()["state"] == "listening"
            socket.send_json({"action": "stop"})
            assert socket.receive_json()["type"] == "capture_warning"
            assert socket.receive_json()["state"] == "stopped"
        assert server._INFERENCE_SLOT.locked()
    finally:
        release.set()
        deadline = time.monotonic() + 2
        while server._INFERENCE_SLOT.locked() and time.monotonic() < deadline:
            time.sleep(0.01)
    assert not server._INFERENCE_SLOT.locked()
