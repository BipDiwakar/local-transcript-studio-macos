import json
from urllib.request import urlopen

from desktop_launcher import serve_studio


def test_desktop_server_binds_loopback_and_stops_with_its_window():
    with serve_studio() as (url, worker):
        assert url.startswith("http://127.0.0.1:")
        with urlopen(f"{url}/api/health", timeout=3) as response:
            assert json.load(response) == {"status": "ok"}
        with urlopen(url, timeout=3) as response:
            assert b"Local Transcript Studio" in response.read()
    assert not worker.is_alive()
