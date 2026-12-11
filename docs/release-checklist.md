# Release verification

Use a fresh checkout and generated samples. Keep review artifacts in an ignored directory; use an empty test home for tests that may create projects, settings, or exports.

## Automated checks

With the project's Python environment active and Node on PATH, run the checks below together with `zsh scripts/verify_release.command "$VIRTUAL_ENV/bin/python"`. The command does not download models or touch the installed app.

- Run the Python suite and check browser JavaScript syntax with `node --check web/app.js`.
- Build the bundle into a new output directory. Confirm a repeat build into that directory refuses to overwrite it.
- Run `scripts/smoke_macos.py`. It checks the signature, bundled assets, loopback startup, and shutdown with a separate home folder.
- To check a real speech model too, pass `--recording` (a short generated WAV) and `--model-cache` (a directory with the cached Small model) to the smoke script. It runs offline and verifies all five exports in a temporary home.
- Run the [local benchmark](benchmarks.md) with a cached model for English and Portuguese. Verify the report names the actual engine and shows audio duration, time, and memory. Check with an empty model cache that no model downloads unless allowed.

## Manual checks

- For Online, use a confirmed Groq Free-plan account and generated or shareable audio. Check that Cancel at the confirmation sends nothing, and test successful uploads, a key rejection, and the behavior after an actual quota stop. Automated tests simulate Groq and cannot verify real provider quality or account limits.
- Open the built bundle from Finder and verify the icon, window, and a short file transcription. Repeat offline with the same cached model.
- Check microphone permission and a short Live session on a Mac. Pause, resume, stop, and open the result in the editor. Verify Stop releases the microphone.
- Test Live translation in both directions with a real microphone. Keep the two translation tracks separate, check names and numbers, and measure latency from the end of each phrase to its stable translation. Check that a failed or missing pack never prevents original-only captions.
- Edit and save a draft as a project. Reopen it and check each export format. Test temporary cleanup and confirm the project, originals, and exports remain.
- In a narrow window, check upload, editor and export, Projects, Vocabulary, and Settings for clipped buttons or controls.

Keep the distinction in your release notes: a passing headless build check does not verify a real microphone, Mac permission prompts, or visual behavior in the native window.
