from fastapi.testclient import TestClient

from transcribe_local import server
from transcribe_local.server import app


def test_health():
    with TestClient(app, base_url="http://127.0.0.1") as client:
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
    monkeypatch.setattr(server, "is_mlx_available", lambda: False)
    monkeypatch.setattr(server, "is_model_cached", lambda model, engine: model == "small" and engine == "faster-whisper")
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.get("/api/bootstrap")
    assert response.status_code == 200
    data = response.json()
    assert "Portuguese" in data["languages"]
    assert data["settings"]["language_label"] == "English"
    balanced = next(preset for preset in data["presets"] if preset["label"] == "Balanced")
    assert balanced["cached"] == {"faster-whisper": True, "mlx-whisper": False}
    assert any(engine["available"] for engine in data["engines"])


def test_upload_rejects_bad_extensions_and_rolls_back_oversized_files(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "TEMP_MEDIA_ROOT", tmp_path)
    monkeypatch.setattr(server, "DEFAULT_MAX_FILE_MB", 1)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        invalid = client.post("/api/media/upload", files={"file": ("sample.txt", b"not audio")})
        oversized = client.post("/api/media/upload", files={"file": ("sample.wav", b"x" * (1024 * 1024 + 1))})
    assert invalid.status_code == 400
    assert oversized.status_code == 413
    assert not list(tmp_path.iterdir())
