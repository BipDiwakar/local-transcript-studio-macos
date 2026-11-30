# Local Transcript Studio

Local Transcript Studio is a Mac app for turning recordings into editable transcripts without uploading them to a service. Whisper models are downloaded on first use; transcription runs locally after that.

This branch is being assembled from the current app. It contains the audio and transcription code, Live caption processing, local project storage, and export helpers. The desktop interface and installer are not part of this batch.

## Run the tests

Use Python 3.12 and make sure FFmpeg and ffprobe are on your path. On a Mac with Homebrew, `brew install ffmpeg` installs both.

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt pytest
python -m pytest -q
```

The backend tests use generated inputs and temporary directories, so they don't need your recordings or downloaded speech models.
