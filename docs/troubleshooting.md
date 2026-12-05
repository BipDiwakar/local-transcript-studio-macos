# Troubleshooting

| Problem | Try this |
|---|---|
| The Mac app opens and closes immediately | Run the runtime setup from the same source checkout used to build the app. Check the Studio log under your user's Library > Logs > Local Transcript Studio. Try the source launcher in browser mode to see startup errors. |
| Runtime setup reports an incomplete folder | Make sure no setup is in progress. Move the specific runtime folder named in the error aside, then rerun setup. Leave other builds and your projects alone. |
| FFmpeg or ffprobe cannot be found | Install FFmpeg and run `ffmpeg -version` and `ffprobe -version`. The app checks the common Homebrew paths even when Finder opens it. |
| Model loading fails offline | Use Settings to check that the model is complete for the selected engine. Connect once and retry, or select a smaller model already cached. |
| The app becomes slow or runs out of memory | Select Fast Draft or Balanced. Avoid the largest presets on constrained Macs. Stop Live before starting a file job. |
| The result is mostly blank | Preview the source audio. Make sure the file has speech and that the spoken language is correct. If it's quiet, try audio cleanup. |
| Live cannot detect speech | Follow the [Live Mic permission checks](live-mic.md). Stop any file transcription before starting Live. |
| No export appears | Use **Show in Finder** after exporting. Check free disk space and try exporting a plain TXT file first. |

For a reproducible report, include the app version, macOS version, model, engine, and the exact error. Use [generated benchmark audio](benchmarks.md) or another non-private sample. Do not share logs or exports containing private filenames or conversations.
