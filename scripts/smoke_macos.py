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
import uuid
from pathlib import Path
from urllib.request import ProxyHandler, Request, build_opener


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


def smoke_environment(home: Path, model_cache: Path | None = None) -> dict[str, str]:
    cache = home / ".cache"
    return {
        **os.environ,
        "HOME": str(home),
        "XDG_CACHE_HOME": str(cache),
        "HF_HOME": str(cache / "huggingface"),
        "HF_HUB_CACHE": str(model_cache or (cache / "huggingface" / "hub")),
        "HF_HUB_OFFLINE": "1",
        "LTS_RUNTIME_PYTHON": sys.executable,
    }


def verify_transcription(opener, url: str, recording: Path, language: str) -> None:
    def post(path: str, data: bytes, content_type: str = "application/json") -> dict:
        request = Request(url + path, data=data, headers={"Content-Type": content_type})
        with opener.open(request, timeout=15) as response:
            return json.load(response)

    if recording.stat().st_size > 8 * 1024 * 1024 or recording.suffix.lower() != ".wav":
        raise ValueError("Choose a short WAV file under 8 MiB for the smoke check.")
    boundary = uuid.uuid4().hex
    header = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"smoke.wav\"\r\n"
        "Content-Type: audio/wav\r\n\r\n"
    ).encode()
    media = post("/api/media/upload", header + recording.read_bytes() + f"\r\n--{boundary}--\r\n".encode(),
                 f"multipart/form-data; boundary={boundary}")
    request = {"media_id": media["media_id"], "language_label": language, "quality_label": "Balanced"}
    job = post("/api/transcribe/start", json.dumps(request).encode())
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        with opener.open(url + "/api/transcribe/status/" + job["job_id"], timeout=5) as response:
            state = json.load(response)
        if state["status"] == "completed":
            result = state["result"]
            if not result["text"].strip() or not result["segments"]:
                raise RuntimeError("The smoke sample did not produce any timed speech.")
            data = {"export_type": "all", "filename": "smoke", "language": language,
                    "text": result["text"], "segments": result["segments"]}
            files = post("/api/export", json.dumps(data).encode())["files"]
            if {file["type"] for file in files} != {"txt", "docx", "pdf", "srt", "vtt"} or not all(
                Path(file["path"]).stat().st_size > 0 for file in files
            ):
                raise RuntimeError("One or more smoke exports are missing.")
            return
        if state["status"] in ("failed", "cancelled"):
            raise RuntimeError("Transcription check failed: " + (state["error"] or state["status"]))
        time.sleep(0.25)
    raise RuntimeError("The transcription check timed out.")


def verify_bundle(bundle: Path, recording: Path | None = None, model_cache: Path | None = None,
                  language: str = "English") -> None:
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
            env=smoke_environment(home, model_cache), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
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
                if recording is not None:
                    verify_transcription(opener, url, recording, language)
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
    if recording is not None:
        print("Cached speech transcription and five export formats verified.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--recording", type=Path, help="Short non-private speech WAV for the offline check")
    parser.add_argument("--model-cache", type=Path, help="Existing Hugging Face cache containing Small")
    parser.add_argument("--language", choices=("English", "Portuguese"), default="English")
    args = parser.parse_args()
    if bool(args.recording) != bool(args.model_cache):
        parser.error("--recording and --model-cache must be supplied together")
    if args.model_cache and not args.model_cache.is_dir():
        parser.error("Choose an existing model cache")
    verify_bundle(args.bundle.resolve(), args.recording, args.model_cache, args.language)
