import time
import wave
from pathlib import Path

from fastapi.testclient import TestClient

from transcribe_local import server, storage
from transcribe_local.transcription import TranscriptResult, TranscriptSegment


def test_recording_to_saved_project_and_export(tmp_path, monkeypatch):
    source = tmp_path / "synthetic.wav"
    with wave.open(str(source), "wb") as file:
        file.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        file.writeframes(bytes(32000))
    for name in ("_MEDIA_STORE", "_JOBS"):
        monkeypatch.setattr(server, name, {})
    monkeypatch.setattr(server, "TEMP_MEDIA_ROOT", tmp_path / "uploads")
    monkeypatch.setattr(storage, "SESSION_PATH", tmp_path / "session.json")
    monkeypatch.setattr(storage, "PROJECTS_DIR", tmp_path / "projects")
    monkeypatch.setattr(storage, "EXPORT_DIR", tmp_path / "exports")
    monkeypatch.setattr(server, "clear_model_cache", lambda: None)
    monkeypatch.setattr(server, "transcribe_audio", lambda *_args, **_kwargs: TranscriptResult(
        "Example speech.", "en", 1.0, 1, (TranscriptSegment(0, 1, "Example speech."),),
    ))
    with TestClient(server.app, base_url="http://127.0.0.1") as client:
        upload = client.post("/api/media/upload", files={"file": (source.name, source.read_bytes(), "audio/wav")})
        assert upload.status_code == 200
        job = client.post("/api/transcribe/start", json={"media_id": upload.json()["media_id"]})
        assert job.status_code == 200
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            snapshot = client.get("/api/transcribe/status/" + job.json()["job_id"]).json()
            if snapshot["status"] in ("completed", "failed", "cancelled"):
                break
            time.sleep(0.01)
        assert snapshot["status"] == "completed", snapshot["error"]
        draft = {
            "transcript_text": "Edited example.",
            "source_filename": snapshot["result"]["source_filename"],
            "segments": snapshot["result"]["segments"],
        }
        assert client.post("/api/session", json=draft).status_code == 200
        saved = client.post("/api/projects", json={"name": "Example project", **draft})
        assert saved.status_code == 200
        assert client.post("/api/session/clear").status_code == 200
        restored = client.get("/api/projects/" + saved.json()["file"]).json()
        assert restored["transcript_text"] == "Edited example."
        export = client.post("/api/export", json={
            "export_type": "all",
            "filename": restored["name"],
            "text": restored["transcript_text"],
            "segments": restored["segments"],
        })
        assert export.status_code == 200
        artifacts = {file["type"]: Path(file["path"]) for file in export.json()["files"]}
        assert set(artifacts) == {"txt", "docx", "pdf", "srt", "vtt"}
        assert "Edited example." in artifacts["txt"].read_text()
        assert "Example speech." in artifacts["srt"].read_text()
        assert client.post("/api/storage/clear-temp").status_code == 200
        assert source.is_file() and all(path.is_file() for path in artifacts.values())
        assert client.get("/api/projects/" + saved.json()["file"]).status_code == 200
