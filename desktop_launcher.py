from __future__ import annotations

import argparse
import os
import socket
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import uvicorn


APP_TITLE = "Local Transcript Studio"
LOOPBACK = "127.0.0.1"


def configure_environment() -> None:
    if any(parent.suffix == ".app" for parent in Path(__file__).resolve().parents):
        sys.dont_write_bytecode = True
    paths = ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin")
    os.environ["PATH"] = os.pathsep.join((*paths, os.environ.get("PATH", "")))


@contextmanager
def serve_studio(port: int = 0):
    configure_environment()
    from transcribe_local.server import app

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind((LOOPBACK, port))
        url = f"http://{LOOPBACK}:{listener.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(
            app, log_level="warning", access_log=False, timeout_graceful_shutdown=3,
        ))
        worker = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        worker.start()
        try:
            deadline = time.monotonic() + 15
            while not server.started and worker.is_alive() and time.monotonic() < deadline:
                time.sleep(0.05)
            if not server.started:
                raise RuntimeError("The local Studio server could not start.")
            yield url, worker
        finally:
            server.should_exit = True
            worker.join(timeout=5)


def run_window(url: str) -> None:
    import webview

    webview.create_window(
        APP_TITLE, url, width=1280, height=820, min_size=(760, 580),
        background_color="#141311", text_select=True,
    )
    webview.start(debug=False)


def main() -> None:
    parser = argparse.ArgumentParser(description="Launch Local Transcript Studio")
    parser.add_argument("--port", type=int, default=0, help="Local port (0 selects one automatically)")
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535")
    with serve_studio(args.port) as (url, _worker):
        run_window(url)


if __name__ == "__main__":
    main()
