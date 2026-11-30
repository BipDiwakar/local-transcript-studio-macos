from pathlib import Path

from transcribe_local import storage


def test_workspace_preferences(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(storage, "SESSION_PATH", tmp_path / "session.json")
    monkeypatch.setattr(storage, "SETTINGS_PATH", tmp_path / "settings.json")

    saved = storage.save_session({"transcript_text": "Hello", "source_filename": "demo.mp3"})
    assert saved["transcript_text"] == "Hello"
    assert storage.load_session()["source_filename"] == "demo.mp3"

    storage.save_session({"project_name": "Demo meeting", "segments": [{"start": 0, "end": 1, "text": "hi"}]})
    session = storage.load_session()
    assert session["project_name"] == ""
    assert session["segments"] == []

    storage.save_settings({"engine": "mlx-whisper", "quality_label": "Turbo"})
    assert storage.load_settings()["engine"] == "mlx-whisper"
    assert storage.load_settings()["quality_label"] == "Turbo"
