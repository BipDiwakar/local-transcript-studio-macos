"""Explicitly installed, offline Argos translation models."""

import hashlib
import importlib.util
import os
from pathlib import Path
import re
import shutil
import tempfile
import urllib.request
import zipfile


_PACKAGES = {
    'en': ('translate-en_pt-1_9', '0c5350a2fa5b923de1346edc0d42e08e38bab2e33cede3a0b9a48eb4281ad8a9', 66179184),
    'pt': ('translate-pt_en-1_9', 'ae76df6f650895c16f2b582065014fab496755ca846ecb19fae81d51f332a38e', 69447231),
}
_FILES = ('metadata.json', 'sentencepiece.model', 'model/config.json', 'model/model.bin', 'model/shared_vocabulary.json')
DIRECTIONS = {"en": "pt", "pt": "en"}


def runtime_available() -> bool:
    return all(importlib.util.find_spec(name) is not None for name in ("ctranslate2", "sentencepiece"))


class LocalTranslator:
    def __init__(self, root: Path):
        self.root = Path(root)
        self._model = None

    def _name(self, language):
        if language not in _PACKAGES:
            raise ValueError('Language must be en or pt')
        return _PACKAGES[language][0]

    def _installed_path(self, language: str) -> Path | None:
        path = self.root / self._name(language)
        try:
            if all((path / name).is_file() and (path / name).stat().st_size for name in _FILES):
                return path
        except OSError:
            pass
        return None

    def installed(self, language: str) -> bool:
        return self._installed_path(language) is not None

    def install(self, language: str):
        import fcntl
        name = self._name(language)
        _, expected_hash, expected_size = _PACKAGES[language]
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        with (self.root / (name + '.lock')).open('a+b') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if self.installed(language):
                return
            with tempfile.TemporaryDirectory(dir=self.root, prefix='.install-') as temp:
                temp = Path(temp)
                archive = temp / 'package'
                digest = hashlib.sha256()
                size = 0
                with urllib.request.urlopen('https://argos-net.com/v1/' + name + '.argosmodel', timeout=60) as response, archive.open('wb') as out:
                    while chunk := response.read(1024 * 1024):
                        size += len(chunk)
                        if size > expected_size:
                            raise ValueError('Translation package size mismatch')
                        digest.update(chunk)
                        out.write(chunk)
                if size != expected_size or digest.hexdigest() != expected_hash:
                    raise ValueError('Translation package integrity check failed')
                target = temp / 'model'
                with zipfile.ZipFile(archive) as package:
                    for relative in _FILES:
                        dest = target / relative
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        with package.open(name + '/' + relative) as src, dest.open('wb') as out:
                            shutil.copyfileobj(src, out)
                final = self.root / name
                if final.exists():
                    raise RuntimeError('An incomplete translation pack exists. Move it out of the translation-models folder and retry.')
                os.rename(target, final)

    def translate(self, text: str, language: str) -> str:
        name = self._name(language)
        path = self._installed_path(language)
        if path is None:
            raise RuntimeError('Translation model is not installed')
        if self._model is None or self._model[0] != name:
            import ctranslate2
            import sentencepiece
            tokenizer = sentencepiece.SentencePieceProcessor(model_file=str(path / 'sentencepiece.model'))
            model = ctranslate2.Translator(str(path / 'model'), device='cpu', compute_type='int8', inter_threads=1, intra_threads=2)
            self._model = (name, tokenizer, model)
        _, tokenizer, model = self._model
        sentences = re.split(r'(?<=[.!?])\s+', text.strip())
        batches = [tokenizer.encode(sentence, out_type=str) for sentence in sentences if sentence]
        if any(len(tokens) > 512 for tokens in batches):
            raise ValueError('Translation text exceeds 512 tokens per sentence')
        if not batches:
            return ''
        results = model.translate_batch(batches, beam_size=4, length_penalty=0.2, max_decoding_length=640)
        return ' '.join(tokenizer.decode(result.hypotheses[0]).replace('\u2581', ' ').strip() for result in results)
