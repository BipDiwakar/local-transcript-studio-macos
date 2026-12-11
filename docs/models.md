# Choosing a speech model

Start with **Balanced** and **CPU Optimized**. Pick the language that was actually spoken when you know it. Set it to **Auto-detect** only when unsure.

| File preset | Model | When to try it |
|---|---|---|
| Ultra Fast | Tiny | Quick drafts and low-memory Macs |
| Fast Draft | Base | Light everyday runs |
| Balanced | Small | A useful first choice for recordings |
| Turbo | Large v3 Turbo | Try when Small misses words and you have memory to spare |
| High Accuracy | Medium | A slower alternative to try on a difficult excerpt |
| Best Accuracy | Large v3 | Try only when other presets fall short and memory allows |

These are presets, not guarantees. Results depend on audio quality, language, and the speakers. Try a short excerpt first. For names and acronyms, add key terms or use a saved vocabulary profile.

The first use of a model needs internet to cache its files. Subsequent runs can use the completed cache. Changing engines may need a separate model download. [Faster Whisper](https://github.com/SYSTRAN/faster-whisper) is the default CPU path. Apple Silicon acceleration is offered only when the optional [MLX Whisper](https://github.com/ml-explore/mlx-examples/tree/main/whisper) runtime is available.

**Efficiency (2 CPU threads)** uses the same cached models as the standard CPU engine. Choose it under **Processing Engine** for a file, under **Engine** in Live Mic, or save it as the default in Settings. It limits Whisper's decoding threads; capture, translation, and the interface still do their own work.

Live Mic is separate from the file presets: **Tiny** prioritizes latency, and **Small** is the heavier option. For a quiet recording, start with Small and the spoken language selected. If speech lags, try Tiny or record the meeting with a separate recorder and transcribe the file afterward.
