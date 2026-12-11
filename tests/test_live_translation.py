import hashlib
import io
import sys
import zipfile
from types import SimpleNamespace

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


@pytest.mark.parametrize(("source", "expected"), [("pt", "en"), ("en", "pt")])
def test_translation_uses_the_matching_installed_pack(tmp_path, monkeypatch, source, expected):
    root = tmp_path / module._PACKAGES[source][0]
    for name in module._FILES:
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("synthetic pack")

    class Tokenizer:
        def __init__(self, model_file):
            assert model_file == str(root / "sentencepiece.model")

        def encode(self, text, *, out_type):
            return text.split()

        def decode(self, tokens):
            return " ".join(tokens)

    class Translator:
        def __init__(self, model, **kwargs):
            assert model == str(root / "model")
            assert kwargs["device"] == "cpu"

        def translate_batch(self, batches, **kwargs):
            return [SimpleNamespace(hypotheses=[[expected, "caption"]]) for _ in batches]

    monkeypatch.setitem(sys.modules, "sentencepiece", SimpleNamespace(SentencePieceProcessor=Tokenizer))
    monkeypatch.setitem(sys.modules, "ctranslate2", SimpleNamespace(Translator=Translator))
    assert module.DIRECTIONS[source] == expected
    assert module.LocalTranslator(tmp_path).translate("Synthetic sentence.", source) == expected + " caption"
