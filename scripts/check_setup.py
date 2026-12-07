"""Check Studio's Python environment and local media tools without installing anything."""

import argparse
import shutil
import sys
from importlib.util import find_spec


MODULES = ("fastapi", "uvicorn", "multipart", "numpy", "faster_whisper", "docx", "reportlab")


def problems(*, desktop: bool = True) -> list[str]:
    missing = []
    if sys.version_info[:2] != (3, 12):
        missing.append("Use Python 3.12 for the supported setup.")
    for binary in ("ffmpeg", "ffprobe"):
        if shutil.which(binary) is None:
            missing.append(f"{binary} is not on PATH. Install FFmpeg and restart your shell.")
    modules = (*MODULES, "webview") if desktop else MODULES
    absent = [module for module in modules if find_spec(module) is None]
    if absent:
        missing.append("Install requirements.txt in this environment. Missing imports: " + ", ".join(absent))
    return missing


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser-only", action="store_true", help="Skip the native window dependency")
    args = parser.parse_args()
    errors = problems(desktop=not args.browser_only)
    if errors:
        parser.exit(1, "\n".join(errors) + "\n")
    print("Studio setup checks passed.")
