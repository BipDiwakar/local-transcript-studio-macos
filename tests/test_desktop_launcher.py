import json
import socket
import threading
from urllib.request import urlopen

import desktop_launcher
import pytest
from desktop_launcher import serve_studio


def test_desktop_server_binds_loopback_and_stops_with_its_window():
    with serve_studio() as (url, worker):
        assert url.startswith("http://127.0.0.1:")
        with urlopen(f"{url}/api/health", timeout=3) as response:
            assert json.load(response) == {"status": "ok"}
        with urlopen(url, timeout=3) as response:
            assert b"Local Transcript Studio" in response.read()
    assert not worker.is_alive()


def test_browser_mode_can_print_the_url_without_opening_it(monkeypatch, capsys):
    opened = []
    monkeypatch.setattr(desktop_launcher.webbrowser, "open", opened.append)
    url = "http://127.0.0.1:8765"
    worker = threading.Thread()
    desktop_launcher.run_browser(url, worker, open_browser=False)
    assert url in capsys.readouterr().out
    assert not opened
    desktop_launcher.run_browser(url, worker, open_browser=True)
    assert opened == [url]


def test_occupied_port_fails_with_an_actionable_message():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        with pytest.raises(RuntimeError, match=f"Local port {port} is already in use"):
            with serve_studio(port):
                pytest.fail("A busy port must not open another Studio")
