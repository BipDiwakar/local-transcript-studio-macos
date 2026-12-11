from __future__ import annotations

import argparse
import errno
import os
import socket
import sys
import threading
import time
import webbrowser
from contextlib import contextmanager
from pathlib import Path

import uvicorn

from transcribe_local.profile import APP_TITLE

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
        try:
            listener.bind((LOOPBACK, port))
        except OSError as exc:
            if exc.errno == errno.EADDRINUSE:
                raise RuntimeError(f"Local port {port} is already in use. Choose another port or omit --port.") from exc
            raise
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


def run_browser(url: str, worker: threading.Thread, *, open_browser: bool) -> None:
    print(f"{APP_TITLE} running at {url}", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        while worker.is_alive():
            time.sleep(0.25)
    except KeyboardInterrupt:
        pass


def main() -> None:
    parser = argparse.ArgumentParser(description="Launch Local Transcript Studio")
    parser.add_argument("--port", type=int, default=0, help="Local port (0 selects one automatically)")
    parser.add_argument("--browser", action="store_true", help="Run Studio in your default browser")
    parser.add_argument("--no-open", action="store_true", help="Print the URL without opening the browser")
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535")
    if args.no_open and not args.browser:
        parser.error("--no-open requires --browser")
    try:
        with serve_studio(args.port) as (url, worker):
            if args.browser:
                run_browser(url, worker, open_browser=not args.no_open)
            else:
                run_window(url)
    except (OSError, RuntimeError) as exc:
        parser.exit(1, f"Could not start Studio: {exc}\n")


if __name__ == "__main__":
    main()
