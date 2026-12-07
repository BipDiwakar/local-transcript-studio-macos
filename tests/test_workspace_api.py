import errno
from pathlib import Path

import pytest
from docx import Document
from fastapi.testclient import TestClient

from transcribe_local import server, storage


@pytest.fixture
def client():
    with TestClient(server.app, base_url="http://127.0.0.1") as session:
        yield session


def test_draft_is_restored_through_bootstrap(client, tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "SESSION_PATH", tmp_path / "session.json")
    draft = {"transcript_text": "Demo transcript.", "source_filename": "example.wav", "notes_text": "Draft note"}
    saved = client.post("/api/session", json=draft)
    assert saved.status_code == 200
    recovered = client.get("/api/bootstrap").json()["session"]
    assert all(recovered[key] == value for key, value in draft.items())


def test_reset_is_idempotent_and_preserves_saved_projects(client, tmp_path, monkeypatch):
    session = tmp_path / "session.json"
    monkeypatch.setattr(storage, "SESSION_PATH", session)
    monkeypatch.setattr(storage, "PROJECTS_DIR", tmp_path / "projects")
    project = storage.save_project("Example", {"transcript_text": "Saved copy."})
    client.post("/api/session", json={"transcript_text": "Unsaved draft."})
    assert session.exists()
    for _ in range(2):
        assert client.post("/api/session/clear").json() == {"status": "cleared"}
    assert not session.exists()
    assert storage.load_project(project["file"])["transcript_text"] == "Saved copy."


def test_cleanup_and_format_are_non_destructive(client, tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "SESSION_PATH", tmp_path / "session.json")
    original = "Um, we can test the API today."
    client.post("/api/session", json={"transcript_text": original})
    assert client.post("/api/text/clean", json={"text": original}).json()["text"] == "we can test the API today."
    formatted = client.post("/api/text/format", json={"text": "we can test the API today."}).json()["text"]
    assert formatted == "We can test the API today."
    assert storage.load_session()["transcript_text"] == original


def test_meeting_notes_include_detected_actions(client):
    response = client.post(
        "/api/text/notes",
        json={"text": "The release is ready. We need to verify PDF exports before Friday."},
    )
    assert response.status_code == 200
    notes = response.json()["notes"]
    assert "Summary" in notes
    assert "Action Items" in notes
    assert "verify PDF exports" in notes


def test_list_and_open_projects_with_sample_data(client, tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "PROJECTS_DIR", tmp_path / "projects")
    segments = [{"start": 0, "end": 1, "text": "Demo transcript."}]
    project = storage.save_project("Example meeting", {"segments": segments, "transcript_text": "Demo transcript."})
    listed = client.get("/api/projects").json()["projects"]
    assert [item["file"] for item in listed] == [project["file"]]
    assert listed[0]["segment_count"] == 1
    assert client.get(f"/api/projects/{project['file']}").json()["segments"] == segments
    assert client.get("/api/projects/missing.json").status_code == 404


def test_save_and_rename_projects_handle_name_collisions(client, tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "PROJECTS_DIR", tmp_path / "projects")
    first = client.post("/api/projects", json={"name": "First", "transcript_text": "A"}).json()
    second = client.post("/api/projects", json={"name": "Second", "transcript_text": "B"}).json()
    url = f"/api/projects/{first['file']}"
    assert client.patch(url, json={"name": "Second"}).status_code == 409
    assert client.get(f"/api/projects/{second['file']}").json()["transcript_text"] == "B"
    renamed = client.patch(url, json={"name": "Revised"}).json()
    assert renamed["file"] == "Revised.json"
    assert client.get(url).status_code == 404
    assert client.get("/api/projects/Revised.json").json()["transcript_text"] == "A"


def test_delete_project_removes_only_that_saved_copy(client, tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "PROJECTS_DIR", tmp_path / "projects")
    monkeypatch.setattr(storage, "SESSION_PATH", tmp_path / "session.json")
    storage.save_project("Example", {"transcript_text": "Saved copy."})
    storage.save_session({"transcript_text": "Unsaved draft."})
    assert client.delete("/api/projects/Example.json").json() == {"deleted": True}
    assert client.delete("/api/projects/Example.json").status_code == 404
    assert client.get("/api/projects").json()["projects"] == []
    assert storage.load_session()["transcript_text"] == "Unsaved draft."


def test_vocabulary_profiles_round_trip(client, tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "VOCAB_PATH", tmp_path / "vocab.json")
    assert client.post("/api/vocab", json={"name": " ", "terms": "API"}).status_code == 400
    saved = client.post("/api/vocab", json={"name": " Demo terms ", "terms": "Orchid, API"})
    assert saved.json()["profiles"] == {"Demo terms": "Orchid, API"}
    assert client.get("/api/vocab").json() == saved.json()
    assert client.delete("/api/vocab/Demo%20terms").json() == {"profiles": {}}


def test_settings_are_validated_and_restore_saved_defaults(client, tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "SETTINGS_PATH", tmp_path / "settings.json")
    response = client.post("/api/settings", json={"language_label": "Portuguese", "mic_device_index": "1"})
    assert response.status_code == 200
    settings = response.json()["settings"]
    assert settings["language_label"] == "Portuguese"
    assert settings["mic_device_index"] == "1"
    assert client.post("/api/settings", json={"quality_label": "Unsupported"}).status_code == 400
    assert client.post("/api/settings", json={"mic_device_index": "bad"}).status_code == 400
    assert client.get("/api/bootstrap").json()["settings"] == settings


def test_export_writes_valid_files_without_overwriting(client, tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "EXPORT_DIR", tmp_path)
    payload = {"filename": "Demo meeting", "language": "Portuguese", "text": "Demo transcript."}
    paths = {}
    for extension in ("txt", "docx", "pdf"):
        response = client.post("/api/export", json={**payload, "export_type": extension})
        assert response.status_code == 200
        paths[extension] = Path(response.json()["files"][0]["path"])
        assert paths[extension].parent.resolve() == tmp_path.resolve()

    assert "Demo transcript." in paths["txt"].read_text()
    assert "Portuguese" in "\n".join(p.text for p in Document(paths["docx"]).paragraphs)
    assert paths["pdf"].read_bytes().startswith(b"%PDF")
    second = client.post("/api/export", json={**payload, "export_type": "txt", "text": "Revised."})
    assert Path(second.json()["files"][0]["path"]) != paths["txt"]
    assert "Demo transcript." in paths["txt"].read_text()
    assert client.post("/api/export", json={"export_type": "txt"}).status_code == 400


def test_export_all_preserves_caption_timing(client, tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "EXPORT_DIR", tmp_path)
    response = client.post("/api/export", json={
        "export_type": "all",
        "template": "Timestamped",
        "text": "Example caption.",
        "segments": [{"start": 2.5, "end": 4.0, "text": "Example caption."}],
    })
    assert response.status_code == 200
    paths = {file["type"]: Path(file["path"]) for file in response.json()["files"]}
    assert set(paths) == {"txt", "docx", "pdf", "srt", "vtt"}
    assert "[00:02] Example caption." in paths["txt"].read_text()
    assert "00:00:02,500 --> 00:00:04,000" in paths["srt"].read_text()
    assert paths["vtt"].read_text().startswith("WEBVTT")


@pytest.mark.parametrize(("start", "end"), [(3, 2), (-1, 2), (0, "Infinity"), ("invalid", 2)])
def test_invalid_caption_timing_never_creates_exports(client, tmp_path, monkeypatch, start, end):
    monkeypatch.setattr(storage, "EXPORT_DIR", tmp_path)
    response = client.post("/api/export", json={
        "export_type": "all",
        "segments": [{"start": start, "end": end, "text": "Test caption"}],
    })
    assert response.status_code == 422
    assert not list(tmp_path.iterdir())


def test_export_failure_removes_only_files_from_that_attempt(client, tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "EXPORT_DIR", tmp_path)
    existing = tmp_path / "existing.txt"
    existing.write_text("Keep this")
    write = server._write_export

    def fail_later(name, extension, data):
        if extension == "docx":
            raise OSError(errno.ENOSPC, "Disk is full")
        return write(name, extension, data)

    monkeypatch.setattr(server, "_write_export", fail_later)
    response = client.post("/api/export", json={"export_type": "all", "text": "Demo transcript."})
    assert response.status_code == 507
    assert list(tmp_path.iterdir()) == [existing]
    assert existing.read_text() == "Keep this"


def test_clipboard_preserves_text_and_reports_system_errors(client, monkeypatch):
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs["input"]))
        if len(calls) == 2:
            raise OSError("clipboard unavailable")

    monkeypatch.setattr(server.subprocess, "run", run)
    assert client.post("/api/clipboard", json={"text": "  "}).status_code == 400
    assert client.post("/api/clipboard", json={"text": "Olá\nHello"}).json() == {"status": "copied"}
    assert calls == [(["pbcopy"], "Olá\nHello")]
    assert client.post("/api/clipboard", json={"text": "Demo"}).status_code == 503


def test_show_in_finder_is_limited_to_app_folders(client, tmp_path, monkeypatch):
    monkeypatch.setattr(server, "APP_SUPPORT_DIR", tmp_path)
    calls = []
    monkeypatch.setattr(server.subprocess, "run", lambda command, **kwargs: calls.append(command))
    project_dir = tmp_path / "projects"
    response = client.post("/api/open-folder", json={"target": "projects"})
    assert response.json() == {"opened": str(project_dir)}
    assert project_dir.is_dir()
    assert client.post("/api/open-folder", json={"target": "custom", "path": str(tmp_path)}).status_code == 422
    assert calls == [["open", str(project_dir)]]


def test_storage_reports_runtime_separately_and_lists_cached_models(client, tmp_path, monkeypatch):
    app_support = tmp_path / "app"
    runtime = app_support / "runtime"
    runtime.mkdir(parents=True)
    extra_runtime = app_support / "runtime-py312-arm64-example"
    extra_runtime.mkdir()
    (app_support / "draft.json").write_bytes(b"x" * 100)
    (runtime / "runtime-data").write_bytes(b"x" * 200)
    (extra_runtime / "dependency").write_bytes(b"y" * 300)
    monkeypatch.setattr(server, "APP_SUPPORT_DIR", app_support)
    monkeypatch.setattr(server, "huggingface_cache_dir", lambda: tmp_path / "model-cache")
    monkeypatch.setattr(server, "model_cache_entries", lambda: [{"id": "test-model", "size": 20}])
    data = client.get("/api/storage").json()
    assert data["metrics"]["user_data_human"] == server.human_size(100)
    assert data["metrics"]["runtime_human"] == server.human_size(500)
    assert data["models"] == [{"id": "test-model", "size": 20, "size_human": server.human_size(20)}]


def test_model_removal_preserves_other_caches_and_refuses_during_inference(client, tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "huggingface_cache_dir", lambda: tmp_path)
    monkeypatch.setattr(storage, "_MODEL_SCAN_CACHE", {"ts": 0.0, "entries": []})
    monkeypatch.setattr(server, "clear_model_cache", lambda: None)
    studio_model = tmp_path / "models--Systran--faster-whisper-small"
    unrelated = tmp_path / "models--example--other"
    for folder in (studio_model, unrelated):
        folder.mkdir()
    endpoint = "/api/storage/model/"
    with server._INFERENCE_SLOT:
        assert client.delete(endpoint + studio_model.name).status_code == 409
    assert client.delete(endpoint + unrelated.name).status_code == 404
    assert client.delete(endpoint + studio_model.name).json() == {"removed": True}
    assert unrelated.is_dir() and not studio_model.exists()


def test_temp_cleanup_does_not_remove_projects_or_in_progress_uploads(client, tmp_path, monkeypatch):
    root = tmp_path / "temp"
    complete = root / "complete"
    in_progress = root / "in-progress"
    for folder in (complete, in_progress):
        folder.mkdir(parents=True)
    source = complete / "demo.wav"
    source.touch()
    item = server.UploadedMedia(complete.name, source, source.name, "wav", 0, 0.1, False, {})
    monkeypatch.setattr(server, "TEMP_MEDIA_ROOT", root)
    monkeypatch.setattr(server, "_MEDIA_STORE", {item.media_id: item})
    monkeypatch.setattr(server, "_JOBS", {"old": server.TranscriptionJob("old", status="completed")})
    monkeypatch.setattr(server, "clear_model_cache", lambda: None)
    monkeypatch.setattr(storage, "PROJECTS_DIR", tmp_path / "projects")
    project = storage.save_project("Example", {"transcript_text": "Saved."})

    endpoint = "/api/storage/clear-temp"
    with server._INFERENCE_SLOT:
        assert client.post(endpoint).status_code == 409
    assert client.post(endpoint).json() == {"status": "cleared"}
    assert not complete.exists() and in_progress.is_dir()
    assert not server._MEDIA_STORE and not server._JOBS
    assert storage.load_project(project["file"])["transcript_text"] == "Saved."
