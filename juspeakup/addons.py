"""The Whisper library, fetched only when someone chooses Whisper.

The installed app leaves it out because the default models don't need it (about 120 MB on
disk). ``addons.json`` is written when the app is built, from the project's lock file: exact
file addresses on PyPI and their checksums, so what is downloaded is what was tested.
A pip/uv install uses the ``whisper`` extra instead and never comes here.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import shutil
import sys
import threading
import urllib.request
import zipfile
from pathlib import Path

from juspeakup.paths import models_dir

MANIFEST = Path(__file__).parent / "addons.json"
_lock = threading.Lock()


def ensure_whisper() -> None:
    """Make ``import faster_whisper`` work in the packaged app, downloading it once if needed."""
    if not MANIFEST.exists():
        return  # not the packaged app
    with _lock:
        text = MANIFEST.read_text(encoding="utf-8")
        # a new version of the app may pin other files: they get their own folder
        folder = models_dir() / f"whisper-library-{hashlib.sha256(text.encode()).hexdigest()[:10]}"
        if not (folder / ".verified").exists():
            _install(json.loads(text), folder)
        if str(folder) not in sys.path:
            sys.path.append(str(folder))
            importlib.invalidate_caches()


def _install(wheels: list[dict], folder: Path) -> None:
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    for w in wheels:
        print(f"Downloading {w['name']} ({w['size'] / 1e6:.0f} MB) from PyPI ...")
        part = folder / "part.whl"
        h = hashlib.sha256()
        with urllib.request.urlopen(w["url"], timeout=60) as r, part.open("wb") as f:
            while block := r.read(1 << 20):
                h.update(block)
                f.write(block)
        if h.hexdigest() != w["sha256"]:
            shutil.rmtree(folder, ignore_errors=True)
            raise RuntimeError(f"The download of {w['name']} was damaged. Please try again.")
        with zipfile.ZipFile(part) as z:
            z.extractall(folder)
        part.unlink()
    (folder / ".verified").write_text("ok", encoding="utf-8")
