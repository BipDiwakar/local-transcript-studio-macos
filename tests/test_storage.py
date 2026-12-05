from pathlib import Path

from transcribe_local import storage


def test_model_inventory_uses_the_same_cache_as_the_inference_library(tmp_path, monkeypatch):
    from huggingface_hub import constants

    custom = tmp_path / "custom-cache"
    monkeypatch.setattr(constants, "HF_HUB_CACHE", str(custom))
    assert storage.huggingface_cache_dir() == custom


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


def test_projects_and_vocabulary(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(storage, "PROJECTS_DIR", tmp_path / "projects")
    monkeypatch.setattr(storage, "VOCAB_PATH", tmp_path / "vocabulary_profiles.json")

    assert storage.save_vocab_profile("Demo", "Orchid, API") == {"Demo": "Orchid, API"}
    assert storage.delete_vocab_profile("Demo") == {}

    created = storage.save_project("Sprint Sync", {"transcript_text": "We shipped it."})
    assert created["file"] == "Sprint-Sync.json"
    assert storage.list_projects()[0]["word_count"] == 3

    renamed = storage.rename_project(created["file"], "Sprint Review")
    assert renamed["file"] == "Sprint-Review.json"
    assert storage.load_project(renamed["file"])["name"] == "Sprint Review"
    assert storage.delete_project(renamed["file"])
    assert storage.list_projects() == []


def test_model_inventory_reports_complete_weights(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(storage, "huggingface_cache_dir", lambda: tmp_path)
    monkeypatch.setattr(storage, "_MODEL_SCAN_CACHE", {"ts": 0.0, "entries": []})
    snapshot = tmp_path / "models--Systran--faster-whisper-small" / "snapshots" / "revision"
    snapshot.mkdir(parents=True)
    weights = snapshot / "model.bin"
    weights.touch()
    assert not storage.model_cache_entries(force_refresh=True)[0]["complete"]

    with weights.open("r+b") as handle:
        handle.truncate(2 * 1024 * 1024)
    assert not storage.model_cache_entries(force_refresh=True)[0]["complete"]
    (snapshot / "config.json").write_text("{}")
    (snapshot / "tokenizer.json").write_text("{}")

    models = storage.model_cache_entries(force_refresh=True)
    assert models[0]["model"] == "small"
    assert models[0]["complete"]
    assert storage.is_model_cached("small")
