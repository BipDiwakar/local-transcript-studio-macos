from scripts.benchmark import word_error_rate


def test_word_error_rate_retains_accents_and_ignores_punctuation():
    assert word_error_rate("Olá, sessão!", "OLA\u0301 SESSA\u0303O") == 0
    assert word_error_rate("A sessão começa", "A sessão termina agora") == 2 / 3
    assert word_error_rate("hello", "") == 1
    assert word_error_rate("", "anything") is None
