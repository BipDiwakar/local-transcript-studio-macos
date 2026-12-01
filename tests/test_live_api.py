import time

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from transcribe_local import server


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
        self.emit({"type": "committed", "full_text": "Final sample"})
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
