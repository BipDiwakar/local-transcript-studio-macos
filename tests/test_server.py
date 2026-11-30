from fastapi.testclient import TestClient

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
