"""Verify a signed bundle without touching real settings, recordings, or models."""

import argparse
import json
import os
import plistlib
import re
import selectors
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.request import ProxyHandler, build_opener


def await_url(process: subprocess.Popen) -> str:
    deadline = time.monotonic() + 20
    output = bytearray()
    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)
        while time.monotonic() < deadline:
            if not selector.select(max(0, deadline - time.monotonic())):
                break
            data = os.read(process.stdout.fileno(), 4096)
            if not data:
                break
            output.extend(data)
            match = re.search(rb"running at (http://127\.0\.0\.1:[0-9]+)\r?\n", output)
            if match:
                return match[1].decode("ascii")
    raise RuntimeError(f"Studio did not announce its URL:\n{output.decode(errors='replace')}")


def smoke_environment(home: Path) -> dict[str, str]:
    cache = home / ".cache"
    return {
        **os.environ,
        "HOME": str(home),
        "XDG_CACHE_HOME": str(cache),
        "HF_HOME": str(cache / "huggingface"),
        "HF_HUB_CACHE": str(cache / "huggingface" / "hub"),
        "HF_HUB_OFFLINE": "1",
        "LTS_RUNTIME_PYTHON": sys.executable,
    }


def verify_bundle(bundle: Path) -> None:
    contents = bundle / "Contents"
    subprocess.run(["codesign", "--verify", "--deep", "--strict", str(bundle)], check=True)
    with (contents / "Info.plist").open("rb") as file:
        metadata = plistlib.load(file)
    if not metadata.get("NSMicrophoneUsageDescription"):
        raise RuntimeError("The bundle is missing its microphone usage description.")
    if not (contents / "Resources" / metadata["CFBundleIconFile"]).is_file():
        raise RuntimeError("The bundle icon is missing.")
    executable = contents / "MacOS" / metadata["CFBundleExecutable"]

    with tempfile.TemporaryDirectory(prefix="studio-smoke-") as directory:
        home = Path(directory) / "home"
        home.mkdir()
        with subprocess.Popen(
            [str(executable), "--browser", "--no-open"],
            env=smoke_environment(home), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        ) as process:
            try:
                url = await_url(process)
                opener = build_opener(ProxyHandler({}))
                with opener.open(url + "/api/health", timeout=5) as response:
                    if json.load(response) != {"status": "ok"}:
                        raise RuntimeError("Unexpected health response.")
                for path, expected in (("/", b"Local Transcript Studio"), ("/assets/app_logo.png", b"\x89PNG")):
                    with opener.open(url + path, timeout=5) as response:
                        if expected not in response.read():
                            raise RuntimeError(f"Unexpected content at {path}.")
            finally:
                if process.poll() is None:
                    process.send_signal(signal.SIGINT)
                    try:
                        process.wait(timeout=8)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
                        raise RuntimeError("Studio did not exit after interruption.") from None
            if process.returncode:
                raise RuntimeError(f"Studio exited with status {process.returncode}.")

    subprocess.run(["codesign", "--verify", "--deep", "--strict", str(bundle)], check=True)
    print("Bundle signature, assets, loopback startup and shutdown verified.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    verify_bundle(parser.parse_args().bundle.resolve())
