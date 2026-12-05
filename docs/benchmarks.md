# Benchmarking Studio

Run each comparison in a fresh Python process. Use the same input, language, and quality preset unless that choice is the variable you're comparing. The benchmark reads a local file and reports numbers and software versions, not the transcript or input path.

```sh
python -m scripts.generate_benchmark_audio /tmp/studio-demo-pt.wav --language pt
python -m scripts.benchmark /tmp/studio-demo-pt.wav --language Portuguese \
  --preset Balanced --reference /tmp/studio-demo-pt.txt
```

The fixture tool uses macOS voices Daniel (English) and Joana (European Portuguese). It creates a WAV and a matching text file. Use a fresh output name each time. Use `--repeat` to test a longer recording without mixing in private audio. Voice availability and pronunciation can differ across Macs.

The benchmark uses a cached model by default. Add `--allow-model-download` deliberately for a cold setup; that run's transcription time may include the download and should not be compared directly to a cached-model run.

- **Transcription time** includes loading the local model but excludes FFmpeg preparation, which is listed separately.
- **Real-time factor** is transcription time divided by the audio duration. Less than 1 means faster than playback.
- **Peak process RSS** is the benchmark process's high-water memory mark, not total system memory or a direct measure of GPU usage.
- **Word error rate** is optional. It counts insertions, deletions, and substitutions against a reference transcript. Case and punctuation are ignored; accented letters are preserved. Spoken numbers written as digits can still count as errors.

Synthetic voices are useful for repeatable checks, but they do not represent real meetings, overlapping speakers, or noisy rooms.
