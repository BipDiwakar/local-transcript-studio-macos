import pytest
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
