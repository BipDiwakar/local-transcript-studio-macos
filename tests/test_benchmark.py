from scripts.benchmark import describe_environment, word_error_rate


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
