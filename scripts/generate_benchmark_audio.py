"""Generate a small speech fixture and its reference text on macOS."""

import argparse
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path


FIXTURES = {
    "en": ("Daniel", "Good morning. The presentation starts at nine thirty. "
           "Please confirm the project name and the room number."),
    "pt": ("Joana", "Bom dia. A apresentação começa às nove e meia. "
           "Por favor, confirme o nome do projeto e o número da sala."),
}


def generate(output: Path, language: str, repetitions: int) -> None:
    if not 1 <= repetitions <= 300:
        raise ValueError("Choose between 1 and 300 repetitions.")
    if output.exists() or output.with_suffix(".txt").exists():
        raise FileExistsError("Choose a new output name; existing files are not replaced.")
    voice, text = FIXTURES[language]
    with tempfile.TemporaryDirectory(prefix="studio-speech-") as directory:
        raw = Path(directory) / "speech.aiff"
        pcm = Path(directory) / "speech.wav"
        subprocess.run(["say", "-v", voice, "-r", "160", "-o", str(raw), text], check=True)
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise RuntimeError("FFmpeg is missing from PATH.")
        subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-i", str(raw),
                        "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(pcm)], check=True)
        with wave.open(str(pcm), "rb") as source:
            speech = source.readframes(source.getnframes())
            params = source.getparams()
        if not speech or not any(speech):
            raise RuntimeError("macOS did not generate audible speech. Check the selected voice.")
        with output.open("xb") as file, wave.open(file, "wb") as target:
            target.setparams(params)
            for index in range(repetitions):
                if index:
                    target.writeframes(bytes(32000))
                target.writeframes(speech)
        with output.with_suffix(".txt").open("x", encoding="utf-8") as file:
            file.write("\n".join([text] * repetitions) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--language", choices=FIXTURES, required=True)
    parser.add_argument("--repeat", type=int, default=1)
    args = parser.parse_args()
    if args.output.suffix.lower() != ".wav":
        parser.error("Choose an output path ending in .wav.")
    try:
        generate(args.output, args.language, args.repeat)
    except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"Could not generate fixture: {exc}\n")
