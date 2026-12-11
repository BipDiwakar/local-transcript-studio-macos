# Local Transcript Studio

Turn an audio or video recording into an editable transcript on your Mac. Studio works offline after the first Whisper model download. [Online transcription](docs/processing-modes.md) is optional: it sends audio to Groq with your permission and uses your own API key.

- Edit and save transcripts as projects, or export them as TXT, Word, PDF, SRT, or VTT.
- Use Live Mic for captions, with optional on-device translation between Portuguese and English.
- Choose **Efficiency** to limit the offline speech engine to two CPU threads.

Run Studio in a Mac window or a local browser. There is no downloadable installer yet; build from source using the steps below.

![Transcript editor showing a sample project, with timestamps, notes, and export controls](docs/studio-workspace.png)

## Build the Mac app

Install Python 3.12, FFmpeg (including ffprobe), and the Xcode Command Line Tools. From this checkout:

```sh
zsh scripts/setup_runtime.command
zsh scripts/build_macos_app.command
open "dist/Local Transcript Studio.app"
```

The setup script installs dependencies into an app runtime outside the bundle. Opening the app does not install dependencies or download a speech model until transcription needs one. The build is signed locally, writes only to the output folder, and refuses to replace an existing bundle. Pass a different output folder to the build script to keep multiple builds.

The base runtime supports both CPU engines. **Efficiency (2 CPU threads)** uses the same Whisper models as standard CPU mode. Run `zsh scripts/setup_mlx.command` only if you want Apple Silicon GPU acceleration, or `zsh scripts/setup_live_translation.command` to enable optional Live translation.

To try the upgrade without replacing the regular app or using its projects and credentials, build with `zsh scripts/build_macos_app.command --preview` and open **Transcript Studio Upgrade Preview.app** from the output folder. The preview has its own data, exports, model cache, and Keychain entry. It can reuse the same base Python runtime.

You can also use `zsh launch_desktop_app.command` directly from the checkout. Add `--browser` to open Studio in the default browser, or `--browser --no-open` to print the local URL without opening a window. If a Finder launch fails, check `~/Library/Logs/Local Transcript Studio/desktop.log`.

For startup, microphone, and export problems, see [Troubleshooting](docs/troubleshooting.md).

## Run the local server directly

Use Python 3.12 and make sure FFmpeg and ffprobe are on your path. On a Mac with Homebrew, `brew install ffmpeg` installs both.

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn transcribe_local.server:app --host 127.0.0.1 --port 8765
```

Open `http://127.0.0.1:8765/` to use Studio. Choose or drop a recording, choose the spoken language and quality preset, then select **Transcribe File**. When the job finishes, edit the transcript, review its timestamps, or open **Export**. A draft can be reopened from the intake screen, and **Tools > Save to Projects** makes a named copy.

The [file workflow guide](docs/file-workflow.md) explains project copies, templates, and subtitle behavior.

Open `http://127.0.0.1:8765/docs` to try the underlying API endpoints:

1. Upload audio or video with `POST /api/media/upload`. Its response contains a media ID and a preview URL.
2. Send the media ID to `POST /api/transcribe/start`. Choose a language and quality preset, or keep the defaults.
3. Check `GET /api/transcribe/status/{job_id}` for progress and the finished text. Use `POST /api/transcribe/cancel/{job_id}` to stop a job.

Run the API on loopback only. Uploaded media and job results are temporary and belong to the running server session. Model downloads are cached on your Mac.

See [Local data and storage](docs/local-data.md) before clearing models, drafts, or temporary files.

## Workspace and exports

Open **Projects** to find, reopen, or rename a saved transcript. Drafts are stored separately, so clearing a draft does not delete saved projects. **Vocabulary** saves reusable terms you can apply to a transcription. **Settings** manages defaults, cached speech models, and temporary uploads. Projects, preferences, and vocabulary are stored in the app's local Application Support folder.

`POST /api/export` saves TXT, DOCX, PDF, SRT, or VTT files. The response gives the saved filenames and folder. Use the timestamped template or provide original segments when you need caption timings.

## Live captions

On macOS, open **Live Mic** and select an audio input, language, and model. Select **Start Listening** and use **Pause** or **Stop** as needed. Open the captions in the editor or save them directly as a project. The underlying `/api/live` WebSocket streams status and captions.

Live requires microphone access for the process launching FFmpeg. File transcription and Live take turns using the speech model. Optional Portuguese and English translation packs run on-device, and the microphone audio is not saved.

See the [Live Mic guide](docs/live-mic.md) for permissions and saving captions.

## Run the tests

```sh
python -m pip install pytest httpx
python -m pytest -q
```

The backend tests use generated inputs, temporary directories, and a simulated microphone. They don't need your recordings or downloaded speech models.

With the project's Python environment active, verify a built bundle without opening a window or accessing the microphone:

```sh
python scripts/smoke_macos.py "dist/Local Transcript Studio.app"
```

See [Benchmarking Studio](docs/benchmarks.md) to compare models on generated or local recordings.
See [Choosing a speech model](docs/models.md) for the differences between presets and engines.
Use the [release checklist](docs/release-checklist.md) for the remaining native and browser checks.
See [Dependencies and model sources](docs/credits.md) for upstream credits.
