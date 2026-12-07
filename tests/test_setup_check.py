from scripts import check_setup


def test_setup_checks_optional_window_and_reports_missing_ffprobe(monkeypatch):
    monkeypatch.setattr(check_setup.sys, "version_info", (3, 12, 0))
    monkeypatch.setattr(check_setup.shutil, "which", lambda binary: None if binary == "ffprobe" else binary)
    monkeypatch.setattr(check_setup, "find_spec", lambda module: None if module == "webview" else object())
    problems = check_setup.problems()
    assert any("ffprobe" in item for item in problems)
    assert any("webview" in item for item in problems)
    assert all("webview" not in item for item in check_setup.problems(desktop=False))
