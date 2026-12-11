"""Names and locations shared by the desktop and server entry points."""

import os
from pathlib import Path


PREVIEW = os.environ.get("LTS_PROFILE") == "preview"
APP_TITLE = "Transcript Studio Upgrade Preview" if PREVIEW else "Local Transcript Studio"
APP_SUPPORT_DIR = Path.home() / "Library" / "Application Support" / APP_TITLE
EXPORT_DIR = APP_SUPPORT_DIR / "exports" if PREVIEW else Path.home() / "Downloads" / "Local Transcript Studio Exports"
KEYCHAIN_SERVICE = f"{APP_TITLE} - Groq"
