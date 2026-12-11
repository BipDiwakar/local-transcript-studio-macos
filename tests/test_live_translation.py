import hashlib
import io
import zipfile

import pytest

from transcribe_local import live_translation as module


def test_pack_install_rejects_bad_archive_and_can_retry(tmp_path, monkeypatch):
    pack = "translate-pt_en-fixture"
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as bundle:
        for name in module._FILES:
            bundle.writestr(f"{pack}/{name}", "synthetic fixture")
        bundle.writestr("../outside", "not a selected file")
    payload = archive.getvalue()
    monkeypatch.setitem(module._PACKAGES, "pt", (pack, hashlib.sha256(payload).hexdigest(), len(payload)))
    replies = iter([b"incomplete", payload])

    def download(url, timeout):
        assert url.startswith("https://")
        assert timeout > 0
        return io.BytesIO(next(replies))

    monkeypatch.setattr(module.urllib.request, "urlopen", download)
    translator = module.LocalTranslator(tmp_path)
    with pytest.raises(ValueError, match="integrity"):
        translator.install("pt")
    assert not translator.installed("pt")
    assert not list(tmp_path.glob(".install-*"))
    translator.install("pt")
    assert translator.installed("pt")
    assert not (tmp_path / "outside").exists()
    translator.install("pt")
