# Local Transcript Studio

Local Transcript Studio is a Mac app for turning recordings into editable transcripts without uploading them to a service. Whisper models are downloaded on first use; transcription runs locally after that.

The early release has a browser-based Studio for file transcription, editing, exports, and Live captions. It also includes a project library, vocabulary profiles, and storage settings. The macOS installer is not included yet.

## Run locally

Use Python 3.12 and make sure FFmpeg and ffprobe are on your path. On a Mac with Homebrew, `brew install ffmpeg` installs both.

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn transcribe_local.server:app --host 127.0.0.1 --port 8765
```

Open `http://127.0.0.1:8765/` to use Studio. Choose or drop a recording, choose the spoken language and quality preset, then select **Transcribe File**. When the job finishes, edit the transcript, review its timestamps, or open **Export**. A draft can be reopened from the intake screen, and **Tools > Save to Projects** makes a named copy.

Open `http://127.0.0.1:8765/docs` to try the underlying API endpoints:

1. Upload audio or video with `POST /api/media/upload`. Its response contains a media ID and a preview URL.
2. Send the media ID to `POST /api/transcribe/start`. Choose a language and quality preset, or keep the defaults.
3. Check `GET /api/transcribe/status/{job_id}` for progress and the finished text. Use `POST /api/transcribe/cancel/{job_id}` to stop a job.

Run the API on loopback only. Uploaded media and job results are temporary and belong to the running server session. Model downloads are cached on your Mac.

## Workspace and exports

Open **Projects** to find, reopen, or rename a saved transcript. Drafts are stored separately, so clearing a draft does not delete saved projects. **Vocabulary** saves reusable terms you can apply to a transcription. **Settings** manages defaults, cached speech models, and temporary uploads. Projects, preferences, and vocabulary are stored in the app's local Application Support folder.

`POST /api/export` saves TXT, DOCX, PDF, SRT, or VTT files. The response gives the saved filenames and folder. Use the timestamped template or provide original segments when you need caption timings.

## Live captions

On macOS, open **Live Mic** and select an audio input, language, and model. Select **Start Listening** and use **Pause** or **Stop** as needed. Open the captions in the editor or save them directly as a project. The underlying `/api/live` WebSocket streams status and captions.

Live requires microphone access for the process launching FFmpeg. File transcription and Live take turns using the speech model. This version does not translate Live speech or save the microphone audio.

## Run the tests

```sh
python -m pip install pytest httpx
python -m pytest -q
```

The backend tests use generated inputs, temporary directories, and a simulated microphone. They don't need your recordings or downloaded speech models.
