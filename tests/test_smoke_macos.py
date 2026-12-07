from scripts.smoke_macos import smoke_environment


def test_smoke_environment_overrides_inherited_cache_and_network_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("HF_HUB_CACHE", "/private/unrelated-models")
    monkeypatch.setenv("HF_HUB_OFFLINE", "0")
    isolated = smoke_environment(tmp_path)
    assert isolated["HOME"] == str(tmp_path)
    assert isolated["HF_HUB_CACHE"] == str(tmp_path / ".cache/huggingface/hub")
    assert isolated["HF_HUB_OFFLINE"] == "1"
