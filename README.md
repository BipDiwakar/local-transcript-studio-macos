# Local Transcript Studio

Local Transcript Studio is a Mac app for turning recordings into editable transcripts without uploading them to a service. Whisper models are downloaded on first use; transcription runs locally after that.

This branch has a working file transcription API. You can upload a recording, preview it, start a transcription, and check its progress. Live caption processing, local project storage, and export helpers are in the source, but they are not yet exposed by this API. The desktop interface and installer are not included yet.

## Run locally

Use Python 3.12 and make sure FFmpeg and ffprobe are on your path. On a Mac with Homebrew, `brew install ffmpeg` installs both.

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn transcribe_local.server:app --host 127.0.0.1 --port 8765
```

Open `http://127.0.0.1:8765/docs` to try the endpoints:

1. Upload audio or video with `POST /api/media/upload`. Its response contains a media ID and a preview URL.
2. Send the media ID to `POST /api/transcribe/start`. Choose a language and quality preset, or keep the defaults.
3. Check `GET /api/transcribe/status/{job_id}` for progress and the finished text. Use `POST /api/transcribe/cancel/{job_id}` to stop a job.

Run the API on loopback only. Uploaded media and job results are temporary and belong to the running server session. Model downloads are cached on your Mac.

## Run the tests

```sh
python -m pip install pytest httpx
python -m pytest -q
```

The backend tests use generated inputs and temporary directories, so they don't need your recordings or downloaded speech models.
