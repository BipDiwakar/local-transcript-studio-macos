import json
import subprocess
import sys
import wave

from scripts import benchmark
from scripts.benchmark import describe_environment, word_error_rate
from transcribe_local import media, transcription


def test_word_error_rate_retains_accents_and_ignores_punctuation():
    assert word_error_rate("Olá, sessão!", "OLA\u0301 SESSA\u0303O") == 0
    assert word_error_rate("A sessão começa", "A sessão termina agora") == 2 / 3
    assert word_error_rate("hello", "") == 1
    assert word_error_rate("", "anything") is None


def test_report_environment_uses_versions_not_machine_identity():
    environment = describe_environment()
    assert set(environment) == {"system", "architecture", "python", "packages"}
    assert environment["python"]
    assert environment["packages"]["faster-whisper"]


def test_benchmark_cli_uses_offline_mode_and_redacts_input_details(tmp_path, monkeypatch, capsys):
    source = tmp_path / "demo.wav"
    source.touch()

    def prepare(_input, output, **options):
        with wave.open(str(output), "wb") as wav:
            wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            wav.writeframes(bytes(32000))

    def decode(_audio, **kwargs):
        assert kwargs["language_code"] == "pt"
        assert kwargs["duration_hint"] == 1
        assert benchmark.os.environ["HF_HUB_OFFLINE"] == "1"
        return transcription.TranscriptResult("Example transcript.", "pt", 1.0, 1)

    monkeypatch.setattr(media, "extract_audio", prepare)
    monkeypatch.setattr(transcription, "transcribe_audio", decode)
    monkeypatch.setenv("HF_HUB_OFFLINE", "0")
    monkeypatch.setattr(sys, "argv", ["benchmark", str(source), "--language", "Portuguese"])
    benchmark.main()
    report_text = capsys.readouterr().out
    report = json.loads(report_text)
    assert report["audio_seconds"] == 1
    assert report["segments"] == 1
    assert report["model_download_allowed"] is False
    assert "Example transcript." not in report_text
    assert str(source) not in report_text


def test_comparison_requires_opt_in_before_touching_groq(tmp_path):
    source = tmp_path / "demo.wav"
    source.touch()
    result = subprocess.run(
        [sys.executable, "-B", "-m", "scripts.compare_modes", str(source), "--language", "English", "--mode", "online"],
        capture_output=True, text=True,
    )
    assert result.returncode == 2
    assert "--allow-groq-upload" in result.stderr
    assert not result.stdout
