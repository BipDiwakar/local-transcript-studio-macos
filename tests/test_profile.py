import os
import subprocess
import sys

import pytest


@pytest.mark.parametrize(("mode", "title"), [
    ("", "Local Transcript Studio"),
    ("preview", "Transcript Studio Upgrade Preview"),
])
def test_preview_isolated_from_regular_projects_exports_and_keychain(tmp_path, mode, title):
    code = (
        "import sys; from pathlib import Path; from transcribe_local import cloud, profile, storage; "
        "home = Path(sys.argv[1]); title = sys.argv[2]; "
        "assert profile.PREVIEW == bool(sys.argv[3]); "
        "assert storage.SESSION_PATH == home / 'Library/Application Support' / title / 'session.json'; "
        "assert cloud.SERVICE == title + ' - Groq'; "
        "expected = storage.APP_SUPPORT_DIR / 'exports' if profile.PREVIEW else home / 'Downloads/Local Transcript Studio Exports'; "
        "assert storage.EXPORT_DIR == expected"
    )
    subprocess.run([sys.executable, "-B", "-c", code, str(tmp_path), title, mode],
                   env={**os.environ, "HOME": str(tmp_path), "LTS_PROFILE": mode}, check=True)
