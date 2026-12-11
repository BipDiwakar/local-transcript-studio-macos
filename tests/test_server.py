import threading
import time
import wave

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from transcribe_local import server
from transcribe_local.server import app
from transcribe_local.transcription import TranscriptResult, TranscriptSegment


def test_health():
    with TestClient(app, base_url="http://127.0.0.1") as client:
        assert client.get("/api/health").json() == {"status": "ok"}


def test_studio_assets_are_served_without_shadowing_api_routes():
    with TestClient(app, base_url="http://127.0.0.1") as client:
        page = client.get("/")
        assert page.status_code == 200 and "Local Transcript Studio" in page.text
        assert client.get("/styles.css").status_code == 200
        assert client.get("/app.js").status_code == 200
        assert client.get("/assets/app_logo.png").content.startswith(b"\x89PNG")
        assert client.get("/api/health").json() == {"status": "ok"}


def test_rejects_nonlocal_hosts_and_cross_origin_browser_requests():
    with TestClient(app, base_url="http://127.0.0.1") as client:
        assert client.get("/api/health", headers={"Host": "outside.invalid"}).status_code == 400
        response = client.get("/api/health", headers={"Origin": "https://outside.invalid"})
        assert response.status_code == 403
        assert client.get("/api/health", headers={"Origin": "http://127.0.0.1"}).status_code == 200


def test_bootstrap_reports_defaults_and_local_model_status(monkeypatch):
    monkeypatch.setattr(server, "load_session", lambda: {})
    monkeypatch.setattr(server, "load_settings", lambda: {"language_label": "English"})
    monkeypatch.setattr(server, "load_vocab_profiles", lambda: {})
    monkeypatch.setattr(server, "mlx_runtime_installed", lambda: False)
    scans = []

    def scan():
        scans.append(1)
        return [
            {"model": "small", "engine": "faster-whisper", "complete": True},
            {"model": "small", "engine": "mlx-whisper", "complete": False},
        ]

    monkeypatch.setattr(server, "model_cache_entries", scan)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.get("/api/bootstrap")
    assert response.status_code == 200
    data = response.json()
    assert "Portuguese" in data["languages"]
    assert data["settings"]["language_label"] == "English"
    balanced = next(preset for preset in data["presets"] if preset["label"] == "Balanced")
    assert balanced["cached"] == {"efficiency": True, "faster-whisper": True, "mlx-whisper": False}
    small = next(model for model in data["live_models"] if model["id"] == "small")
    assert small["cached"] == balanced["cached"]
    assert scans == [1]
    assert {engine["id"]: engine["available"] for engine in data["engines"]} == {
        "efficiency": True, "faster-whisper": True, "mlx-whisper": False,
    }


def test_upload_rejects_bad_extensions_and_rolls_back_oversized_files(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "TEMP_MEDIA_ROOT", tmp_path)
    monkeypatch.setattr(server, "DEFAULT_MAX_FILE_MB", 1)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        invalid = client.post("/api/media/upload", files={"file": ("sample.txt", b"not audio")})
        oversized = client.post("/api/media/upload", files={"file": ("sample.wav", b"x" * (1024 * 1024 + 1))})
    assert invalid.status_code == 400
    assert oversized.status_code == 413
    assert not list(tmp_path.iterdir())


def test_preview_serves_byte_ranges_from_the_local_file(tmp_path, monkeypatch):
    source = tmp_path / "sample.wav"
    source.write_bytes(b"0123456789")
    media = server.UploadedMedia("preview", source, source.name, "wav", 10, 0.1, False, {})
    monkeypatch.setattr(server, "_MEDIA_STORE", {media.media_id: media})
    with TestClient(app, base_url="http://127.0.0.1") as client:
        preview = client.get("/api/media/preview/audio", headers={"Range": "bytes=3-5"})
        missing = client.get("/api/media/unknown/audio")
    assert preview.status_code == 206
    assert preview.content == b"345"
    assert preview.headers["content-disposition"].startswith("inline;")
    assert missing.status_code == 404


def wait_for_job(client, job_id, status):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        result = client.get(f"/api/transcribe/status/{job_id}").json()
        if result["status"] == status:
            return result
        time.sleep(0.01)
    raise AssertionError(f"Job did not reach {status}: {result}")


def test_starts_a_job_and_polls_its_result(tmp_path, monkeypatch):
    source = tmp_path / "sample.wav"
    source.touch()
    media = server.UploadedMedia("demo", source, source.name, "wav", 0, 0.1, False, {})
    monkeypatch.setattr(server, "_MEDIA_STORE", {media.media_id: media})
    monkeypatch.setattr(server, "_JOBS", {})
    entered, finish = threading.Event(), threading.Event()

    def process(job, media, request):
        entered.set()
        assert finish.wait(5)
        return {"text": "Demo"}

    monkeypatch.setattr(server, "_process_recording", process)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        assert client.post("/api/transcribe/start", json={"media_id": "missing"}).status_code == 404
        assert client.post("/api/transcribe/start", json={"media_id": "demo", "engine": "unknown"}).status_code == 400
        job_id = client.post("/api/transcribe/start", json={"media_id": "demo"}).json()["job_id"]
        try:
            assert entered.wait(5)
            assert client.get(f"/api/transcribe/status/{job_id}").json()["status"] == "running"
            assert client.post("/api/transcribe/start", json={"media_id": "demo"}).status_code == 409
        finally:
            finish.set()
        result = wait_for_job(client, job_id, "completed")
        assert result["progress"] == 1
        assert result["result"]["text"] == "Demo"


def test_progress_socket_reports_current_state_until_the_job_finishes(monkeypatch):
    job = server.TranscriptionJob("demo", progress=0.4, stage="Decoding")
    monkeypatch.setattr(server, "_JOBS", {job.job_id: job})
    socket_url = "ws://127.0.0.1/api/transcribe/ws/demo"
    with TestClient(app, base_url="http://127.0.0.1") as client:
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect(socket_url, headers={"Origin": "https://outside.invalid"}):
                pytest.fail("Cross-origin socket was accepted")
        with client.websocket_connect(socket_url, headers={"Origin": "http://127.0.0.1"}) as socket:
            assert socket.receive_json()["progress"] == 0.4
            with server._STATE_LOCK:
                job.status, job.progress, job.stage = "completed", 1.0, "Complete"
            assert socket.receive_json()["status"] == "completed"


def test_cancel_waits_for_the_worker_and_does_not_publish_a_result(tmp_path, monkeypatch):
    source = tmp_path / "sample.wav"
    source.touch()
    media = server.UploadedMedia("demo", source, source.name, "wav", 0, 0.1, False, {})
    monkeypatch.setattr(server, "_MEDIA_STORE", {media.media_id: media})
    monkeypatch.setattr(server, "_JOBS", {})
    entered = threading.Event()

    def process(job, media, request):
        entered.set()
        assert job.cancel_event.wait(5)
        return {"text": "Cancelled output"}

    monkeypatch.setattr(server, "_process_recording", process)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        job_id = client.post("/api/transcribe/start", json={"media_id": "demo"}).json()["job_id"]
        assert entered.wait(5)
        cancel_url = f"/api/transcribe/cancel/{job_id}"
        assert client.post(cancel_url).json()["status"] == "cancelling"
        assert wait_for_job(client, job_id, "cancelled")["result"] is None
        assert client.post(cancel_url).json()["status"] == "cancelled"


def test_failed_job_releases_model_and_allows_the_next_job(tmp_path, monkeypatch):
    source = tmp_path / "sample.wav"
    source.touch()
    media = server.UploadedMedia("demo", source, source.name, "wav", 0, 0.1, False, {})
    monkeypatch.setattr(server, "_MEDIA_STORE", {media.media_id: media})
    monkeypatch.setattr(server, "_JOBS", {})
    cache_cleared = threading.Event()
    monkeypatch.setattr(server, "clear_model_cache", cache_cleared.set)

    def fail(job, media, request):
        raise RuntimeError("Audio conversion failed.")

    monkeypatch.setattr(server, "_process_recording", fail)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        endpoint = "/api/transcribe/start"
        request = {"media_id": "demo"}
        first_id = client.post(endpoint, json=request).json()["job_id"]
        failed = wait_for_job(client, first_id, "failed")
        assert failed["error"] == "Audio conversion failed."
        assert cache_cleared.is_set()

        monkeypatch.setattr(server, "_process_recording", lambda *args: {"text": "Demo"})
        second = client.post(endpoint, json=request)
        assert wait_for_job(client, second.json()["job_id"], "completed")["result"]["text"] == "Demo"


def test_old_finished_jobs_expire_without_hiding_latest_result(tmp_path, monkeypatch):
    source = tmp_path / "sample.wav"
    source.touch()
    media = server.UploadedMedia("demo", source, source.name, "wav", 0, 0.1, False, {})
    monkeypatch.setattr(server, "_MEDIA_STORE", {media.media_id: media})
    monkeypatch.setattr(server, "_JOBS", {})
    monkeypatch.setattr(server, "_MAX_RECENT_JOBS", 2)
    monkeypatch.setattr(server, "clear_model_cache", lambda: None)
    monkeypatch.setattr(server, "_process_recording", lambda *args: {"text": "Demo"})
    with TestClient(app, base_url="http://127.0.0.1") as client:
        ids = []
        for _ in range(3):
            job_id = client.post("/api/transcribe/start", json={"media_id": "demo"}).json()["job_id"]
            ids.append(job_id)
            wait_for_job(client, job_id, "completed")
        assert client.get(f"/api/transcribe/status/{ids[0]}").status_code == 404
        assert client.get(f"/api/transcribe/status/{ids[-1]}").json()["result"]["text"] == "Demo"


def test_upload_checks_real_audio_and_feeds_normalized_pcm_to_the_decoder(tmp_path, monkeypatch):
    root = tmp_path / "uploads"
    monkeypatch.setattr(server, "TEMP_MEDIA_ROOT", root)
    monkeypatch.setattr(server, "_MEDIA_STORE", {})
    monkeypatch.setattr(server, "_JOBS", {})
    source = tmp_path / "generated.wav"
    with wave.open(str(source), "wb") as file:
        file.setparams((2, 2, 8000, 0, "NONE", "not compressed"))
        file.writeframes(b"\0" * 8000)

    def decode(audio, **options):
        with wave.open(str(audio), "rb") as file:
            assert (file.getnchannels(), file.getframerate(), file.getsampwidth()) == (1, 16000, 2)
        assert options["language_code"] == "pt"
        assert "Orchid" in options["hotwords"]
        return TranscriptResult("Demo transcript.", "pt", 0.99, 1, (TranscriptSegment(0, 0.25, "Demo transcript."),))

    monkeypatch.setattr(server, "transcribe_audio", decode)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        invalid = client.post("/api/media/upload", files={"file": ("sample.wav", b"wrong content")})
        assert invalid.status_code == 400
        assert not list(root.iterdir())
        with source.open("rb") as file:
            upload = client.post("/api/media/upload", files={"file": (source.name, file, "audio/wav")})
        assert upload.status_code == 200
        media = upload.json()
        assert media["duration_seconds"] == 0.25
        assert client.get(media["audio_url"]).content == source.read_bytes()
        start = client.post(
            "/api/transcribe/start",
            json={"media_id": media["media_id"], "language_label": "Portuguese", "key_terms": "Orchid", "normalize": False},
        )
        result = wait_for_job(client, start.json()["job_id"], "completed")["result"]
        assert result["source_filename"] == source.name
        assert result["detected_language"] == "pt"
        assert result["segments"] == [{"start": 0, "end": 0.25, "text": "Demo transcript."}]
