# Changelog

## Unreleased

- Add opt-in Online file transcription with Groq. Offline remains the default.
- Add optional on-device Portuguese and English Live translation with a separate track.
- Compare file mode accuracy, processing time, and peak memory using the same recording.

## Initial public source release

- Transcribe audio and video on your Mac without uploading recordings. Choose the spoken language, apply saved vocabulary, and switch between speed and accuracy presets.
- Edit transcripts, review timestamps, and save named projects. Export TXT, Word, PDF, SRT, and VTT. Subtitle exports retain the original segments and their timings.
- Capture Live Mic captions and open them in the editor. This release does not translate Live speech or retain its audio.
- Manage downloaded speech models and temporary uploads in Settings. Model weights are not included in the repository.

This is a source release, not a downloadable or notarized installer. See the [README](README.md) to build the app and the [release checklist](docs/release-checklist.md) for what the automated checks cover and what still needs a Mac window or microphone.
