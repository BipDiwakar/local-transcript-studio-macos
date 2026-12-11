from __future__ import annotations

import os
import re
import select
import subprocess
import threading
import time
from collections import deque
from typing import Any, Callable

import numpy as np

from .config import EFFICIENCY_ENGINE, EFFICIENCY_THREADS, MLX_MODEL_REPOS
from .formatting import assemble_paragraphs
from .media import find_media_binary
from .transcription import build_hotwords, build_initial_prompt, get_model, is_mlx_available


SAMPLE_RATE = 16000
CHUNK_MS = 100
CHUNK_SAMPLES = SAMPLE_RATE * CHUNK_MS // 1000  # 1600 samples = 3200 bytes
VAD_FRAME_SAMPLES = SAMPLE_RATE // 50
SILENCE_COMMIT_SEC = 0.75
MAX_WINDOW_SEC = 6.0
MAX_BACKLOG_SEC = 15.0
DECODE_STOP_GRACE_SEC = 3.0
MIC_FRAME_TIMEOUT_SEC = 7.0
OVERLAP_KEEP_SEC = 0.4


def _norm_word(word: str) -> str:
    return re.sub(r"[^a-z0-9\u00c0-\u024f\u0900-\u097f]+", "", word.lower())


def deduplicate_overlap(committed_text: str, candidate_text: str, max_overlap_words: int = 12) -> str:
    """Strip any leading words from `candidate_text` that repeat the end of `committed_text`."""
    candidate = candidate_text.strip()
    if not candidate or not committed_text.strip():
        return candidate

    prev_words = committed_text.strip().split()
    cand_words = candidate.split()
    limit = min(max_overlap_words, len(prev_words), len(cand_words))

    prev_tail = [_norm_word(w) for w in prev_words[-limit:]]
    cand_head = [_norm_word(w) for w in cand_words[:limit]]

    best_k = 0
    for k in range(limit, 0, -1):
        if prev_tail[-k:] == cand_head[:k] and any(prev_tail[-k:]):
            best_k = k
            break

    if best_k == 0:
        return candidate
    return " ".join(cand_words[best_k:]).strip()


def split_buffer_at_low_energy(
    samples: np.ndarray,
    *,
    sample_rate: int = SAMPLE_RATE,
    search_tail_sec: float = 2.0,
    keep_overlap_sec: float = OVERLAP_KEEP_SEC,
) -> tuple[np.ndarray, np.ndarray]:
    """Find a quiet split point near the end of `samples` to avoid cutting mid-word."""
    total = len(samples)
    window = max(int(0.08 * sample_rate), 1)
    search_len = min(int(search_tail_sec * sample_rate), total // 2)
    if search_len <= window * 2:
        keep = min(int(keep_overlap_sec * sample_rate), total)
        return samples, samples[max(0, total - keep) :]

    tail_start = total - search_len
    best_pos = total
    best_energy = float("inf")
    step = window // 2
    for pos in range(tail_start, total - window, max(step, 1)):
        energy = float(np.mean(samples[pos : pos + window] ** 2))
        if energy < best_energy:
            best_energy = energy
            best_pos = pos + window // 2

    keep_samples = int(keep_overlap_sec * sample_rate)
    overlap_start = max(0, best_pos - keep_samples)
    return samples[:best_pos], samples[overlap_start:]


class LiveTranscriber:
    """Thread-backed local live microphone/audio transcriber using ffmpeg + Whisper."""

    def __init__(
        self,
        *,
        device_index: str = "0",
        model_name: str = "small",
        engine: str = "faster-whisper",
        language_code: str | None = None,
        key_terms: str = "",
        event_callback: Callable[[dict[str, Any]], None],
    ) -> None:
        self.device_index = device_index
        self.model_name = model_name
        self.engine = engine
        self._threads = EFFICIENCY_THREADS if engine == EFFICIENCY_ENGINE else None
        self.language_code = language_code
        self.key_terms = key_terms
        self.event_callback = event_callback

        self._stop_event = threading.Event()
        self._pause_event = threading.Event()
        self._buf_lock = threading.Lock()
        self._generation = 0
        self._speech_chunks: deque[np.ndarray] = deque()
        self._buffered_samples = 0
        self._speech_detected = False
        self._silence_elapsed = 0.0
        self._noise_floor = 0.002
        self._buffer_start_time = 0.0
        self._session_elapsed = 0.0
        self._warned_backlog = False
        self._has_overlap = False

        self._process: subprocess.Popen[bytes] | None = None
        self._reader_thread: threading.Thread | None = None
        self._worker_thread: threading.Thread | None = None
        self._warm_on_speech = False

        self.segments: list[dict[str, Any]] = []
        self.full_text = ""

    def start(self) -> None:
        if self._reader_thread and self._reader_thread.is_alive():
            return
        self._stop_event.clear()
        self._pause_event.clear()

        if self.engine == "mlx-whisper" and not is_mlx_available():
            raise RuntimeError("Optional Apple Silicon acceleration is not ready.")
        ffmpeg = find_media_binary("ffmpeg")
        cmd = [
            ffmpeg,
            "-nostdin",
            "-loglevel",
            "error",
            "-f",
            "avfoundation",
            "-i",
            f":{self.device_index}",
            "-ac",
            "1",
            "-ar",
            str(SAMPLE_RATE),
            "-f",
            "s16le",
            "-",
        ]
        self._process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self._warm_on_speech = self.engine != "mlx-whisper"
        self._reader_thread = threading.Thread(target=self._reader_loop, daemon=True)
        self._worker_thread = threading.Thread(target=self._worker_loop, daemon=True)
        self._reader_thread.start()
        self._worker_thread.start()

    def pause(self) -> None:
        self._pause_event.set()
        self.event_callback({"type": "status", "state": "paused"})

    def resume(self) -> None:
        self._pause_event.clear()
        self.event_callback({"type": "status", "state": "listening"})

    def clear(self) -> None:
        with self._buf_lock:
            self._generation += 1
            self._speech_chunks.clear()
            self._buffered_samples = 0
            self._speech_detected = False
            self._silence_elapsed = 0.0
            self._session_elapsed = self._buffer_start_time = 0.0
            self._warned_backlog = False
            self._has_overlap = False
            self.segments.clear()
            self.full_text = ""
            self.event_callback({"type": "cleared"})

    def stop(self, *, wait_for_decoder: bool = False) -> bool:
        self._stop_event.set()
        if self._process and self._process.poll() is None:
            self._process.terminate()
            try:
                self._process.wait(timeout=0.75)
            except subprocess.TimeoutExpired:
                self._process.kill()
                self._process.wait()
        if self._reader_thread and self._reader_thread.is_alive():
            self._reader_thread.join(timeout=0.25)
        self.event_callback({"type": "status", "state": "draining"})
        worker = self._worker_thread
        if worker and worker.is_alive():
            if wait_for_decoder:
                worker.join(timeout=DECODE_STOP_GRACE_SEC)
            if worker.is_alive():
                with self._buf_lock:
                    self._generation += 1
                    self._speech_chunks.clear()
                    self._buffered_samples = 0
                    self._speech_detected = False
                return False
        return True

    def wait_for_decoder(self) -> None:
        if self._worker_thread:
            self._worker_thread.join()

    def _reader_loop(self) -> None:
        assert self._process is not None and self._process.stdout is not None
        fd = self._process.stdout.fileno()
        chunk_bytes = CHUNK_SAMPLES * 2
        pending = bytearray()
        last_data = time.monotonic()
        ready = False
        while not self._stop_event.is_set():
            if not select.select([fd], [], [], 0.25)[0]:
                if time.monotonic() - last_data < MIC_FRAME_TIMEOUT_SEC:
                    continue
                if not self._stop_event.is_set():
                    self.event_callback({"type": "error", "message": "No microphone audio arrived. Check the selected input and microphone permissions."})
                    self._stop_event.set()
                return
            raw = os.read(fd, chunk_bytes - len(pending))
            if not raw:
                if not self._stop_event.is_set():
                    self.event_callback({"type": "error", "message": "Microphone input ended. Check your selected input and permissions."})
                    self._stop_event.set()
                return
            last_data = time.monotonic()
            pending.extend(raw)
            if len(pending) < chunk_bytes:
                continue
            if not ready and not self._stop_event.is_set():
                self.event_callback({"type": "status", "state": "listening", "engine": self.engine, "model": self.model_name})
                ready = True
            if not self._stop_event.is_set() and not self._pause_event.is_set():
                self.ingest_pcm_bytes(pending)
            pending.clear()

    def ingest_pcm_bytes(self, raw: bytes | bytearray) -> float:
        """Convert int16 PCM bytes to float32, update VAD/silence counters, and emit audio level."""
        pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        if pcm.size == 0:
            return 0.0

        chunk_sec = pcm.size / SAMPLE_RATE
        rms = float(np.sqrt(np.mean(pcm * pcm)))
        threshold = max(0.004, min(0.016, self._noise_floor * 2.0))
        frames = pcm[: pcm.size // VAD_FRAME_SAMPLES * VAD_FRAME_SAMPLES].reshape(-1, VAD_FRAME_SAMPLES)
        voiced_frames = np.count_nonzero(np.mean(frames * frames, axis=1) >= (threshold * 1.15) ** 2)
        is_speech = rms >= threshold or voiced_frames >= 2

        if not is_speech:
            self._noise_floor = 0.94 * self._noise_floor + 0.06 * min(rms, 0.03)

        with self._buf_lock:
            self._session_elapsed += chunk_sec
            if self._buffered_samples == 0:
                self._buffer_start_time = max(0.0, self._session_elapsed - chunk_sec)

            if is_speech or self._speech_detected:
                self._speech_chunks.append(pcm)
                self._buffered_samples += pcm.size

            if is_speech:
                self._speech_detected = True
                self._silence_elapsed = 0.0
            elif self._speech_detected:
                self._silence_elapsed += chunk_sec
            else:
                # Keep at most 0.4s of pre-roll silence so word starts aren't clipped.
                max_preroll = int(0.4 * SAMPLE_RATE)
                self._speech_chunks.append(pcm)
                self._buffered_samples += pcm.size
                while self._buffered_samples > max_preroll and self._speech_chunks:
                    dropped = self._speech_chunks.popleft()
                    self._buffered_samples -= dropped.size
                    self._buffer_start_time += dropped.size / SAMPLE_RATE

            while self._buffered_samples > int(MAX_BACKLOG_SEC * SAMPLE_RATE) and self._speech_chunks:
                dropped = self._speech_chunks.popleft()
                self._buffered_samples -= dropped.size
                self._buffer_start_time += dropped.size / SAMPLE_RATE
                if not self._warned_backlog:
                    self._warned_backlog = True
                    self.event_callback({"type": "capture_warning", "message": "Live fell behind. Some audio was skipped; try the Tiny model for lower latency."})

        norm_level = min(1.0, rms * 6.0)
        self.event_callback(
            {
                "type": "level",
                "level": round(norm_level, 3),
                "elapsed": round(self._session_elapsed, 1),
            }
        )
        return norm_level

    def _worker_loop(self) -> None:
        needs_warmup = self._warm_on_speech
        while not self._stop_event.wait(0.08):
            if self._pause_event.is_set():
                continue

            with self._buf_lock:
                dur = self._buffered_samples / SAMPLE_RATE
                speech_seen = self._speech_detected
                silence_sec = self._silence_elapsed

            if not speech_seen:
                continue
            if needs_warmup:
                try:
                    get_model(self.model_name, cpu_threads=self._threads)
                except Exception:
                    if not self._stop_event.is_set():
                        self.event_callback({"type": "error", "message": "Could not load the Live speech model. Check the model cache or try another model."})
                    return
                needs_warmup = False
                continue
            if dur < 0.6:
                continue

            should_commit = silence_sec >= SILENCE_COMMIT_SEC or dur >= MAX_WINDOW_SEC
            if should_commit:
                self._commit_current_buffer(split_tail=dur >= MAX_WINDOW_SEC)

        # Flush final utterance on stop
        while True:
            with self._buf_lock:
                duration = self._buffered_samples / SAMPLE_RATE
                has_tail = self._speech_detected and duration >= 0.45
            if not has_tail:
                return
            self._commit_current_buffer(split_tail=duration >= MAX_WINDOW_SEC)

    def _decode_samples(self, samples: np.ndarray, *, beam_size: int) -> tuple[str, str | None]:
        prompt = build_initial_prompt(self.key_terms)
        rms = float(np.sqrt(np.mean(samples * samples)))
        peak = float(np.max(np.abs(samples)))
        if rms and peak:
            samples = samples * max(1.0, min(5.0, 0.055 / rms, 0.9 / peak))

        if self.engine == "mlx-whisper":
            import mlx_whisper  # type: ignore

            repo = MLX_MODEL_REPOS.get(self.model_name, f"mlx-community/whisper-{self.model_name}-mlx")
            kwargs: dict[str, Any] = {
                "path_or_hf_repo": repo,
                "temperature": 0.0,
                "condition_on_previous_text": False,
                "initial_prompt": prompt,
                "verbose": False,
            }
            if self.language_code:
                kwargs["language"] = self.language_code
            out = mlx_whisper.transcribe(samples, **kwargs)
            return str(out.get("text", "")).strip(), out.get("language")

        model = get_model(self.model_name, cpu_threads=self._threads)
        segments, info = model.transcribe(
            samples,
            language=self.language_code,
            beam_size=beam_size,
            best_of=beam_size,
            initial_prompt=prompt,
            hotwords=build_hotwords(self.key_terms),
            condition_on_previous_text=False,
            temperature=0.0,
            # Live already selects speech windows. A second VAD rejected quiet mic playback.
            vad_filter=False,
        )
        text = " ".join(s.text.strip() for s in segments if s.text.strip()).strip()
        return text, getattr(info, "language", None)

    def _commit_current_buffer(self, *, split_tail: bool) -> None:
        with self._buf_lock:
            if not self._speech_chunks:
                return
            samples = np.concatenate(list(self._speech_chunks))
            start_time = self._buffer_start_time
            generation = self._generation
            had_overlap = self._has_overlap
            self._has_overlap = split_tail
            if split_tail:
                window = int(MAX_WINDOW_SEC * SAMPLE_RATE)
                commit_samples, overlap_tail = split_buffer_at_low_energy(samples[:window], search_tail_sec=1.0)
                overlap_tail = np.concatenate((overlap_tail, samples[window:]))
                self._speech_chunks.clear()
                if overlap_tail.size > 0:
                    self._speech_chunks.append(overlap_tail)
                self._buffered_samples = overlap_tail.size
                self._buffer_start_time = start_time + (samples.size - overlap_tail.size) / SAMPLE_RATE
                self._speech_detected = True
                self._silence_elapsed = min(self._silence_elapsed, overlap_tail.size / SAMPLE_RATE)
            else:
                commit_samples = samples
                self._speech_chunks.clear()
                self._buffered_samples = 0
                self._speech_detected = False
                self._silence_elapsed = 0.0
                self._buffer_start_time = self._session_elapsed

        if commit_samples.size < int(0.35 * SAMPLE_RATE):
            return

        try:
            raw_text, detected_lang = self._decode_samples(commit_samples, beam_size=2)
        except Exception as exc:
            with self._buf_lock:
                if generation == self._generation:
                    self.event_callback({"type": "error", "message": f"Live decode failed: {exc}"})
            return

        with self._buf_lock:
            if generation != self._generation:
                return
            previous_text = self.segments[-1]["text"] if had_overlap and self.segments else ""
            clean_text = deduplicate_overlap(previous_text, raw_text)
            if not clean_text:
                self.event_callback({"type": "partial", "text": ""})
                return

            end_time = start_time + commit_samples.size / SAMPLE_RATE
            segment = {"start": round(start_time, 2), "end": round(end_time, 2), "text": clean_text}
            self.segments.append(segment)
            self.full_text = assemble_paragraphs(self.segments)
            self.event_callback(
                {
                    "type": "committed",
                    "segment": segment,
                    "full_text": self.full_text,
                    "detected_language": detected_lang,
                }
            )
