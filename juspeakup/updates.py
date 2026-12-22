"""Update check for the installed Windows app.

Asks GitHub's public releases API which version is newest. The request carries
nothing about the user or their recordings (no id, no stats), and only runs when
`check_updates` is on (Settings).
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

from juspeakup import __version__

REPO = "KaunteyAcharya/just-speak-up"
LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
SETUP = "JuSpeakUp-Setup.exe"
_cache: dict = {}
state: dict = {"state": "idle", "done_mb": 0, "total_mb": 0, "error": None}  # of the update being installed
_lock = threading.Lock()


def _ver(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in v.lstrip("v").split("-")[0].split(".") if x.isdigit())


def installed_app() -> bool:
    """True when running from the Windows installer build (the only place one-click update applies)."""
    return sys.platform == "win32" and bool(getattr(sys, "frozen", False))


def check(force: bool = False) -> dict:
    """{'current', 'latest', 'available', 'notes'}; cached for a day."""
    if not force and _cache.get("t", 0) > time.time() - 86400:
        return _cache["r"]
    req = urllib.request.Request(LATEST, headers={"User-Agent": "JuSpeakUp-update-check", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=8) as r:
        data = json.load(r)
    latest = data.get("tag_name", "").lstrip("v")
    res = {"current": __version__, "latest": latest, "available": bool(latest) and _ver(latest) > _ver(__version__),
           "notes": (data.get("body") or "")[:1500], "url": data.get("html_url")}
    setup = next((a for a in data.get("assets") or [] if a.get("name") == SETUP), None)
    res["setup"] = {"url": setup["browser_download_url"], "size": setup["size"], "digest": setup.get("digest") or ""} if setup else None
    _cache.update(t=time.time(), r=res)
    return res


def start() -> dict:
    """Begin the update in the background; `state` tells how it goes."""
    with _lock:
        if state["state"] not in ("downloading", "installing"):
            state.update(state="downloading", done_mb=0, total_mb=0, error=None)
            threading.Thread(target=_run, daemon=True).start()
    return state


def _run() -> None:
    try:
        path = download(check(force=True))
        state["state"] = "installing"
        launch(path)
    except Exception as e:  # noqa: BLE001 - shown on the page; the current version keeps working
        from juspeakup import problems

        problems.note("update", e)
        state.update(state="error", error=str(e))


def download(info: dict) -> str:
    """Fetch the installer and make sure it is exactly the file published on GitHub."""
    setup = info.get("setup")
    if not info.get("available") or not setup:
        raise RuntimeError("There is no newer installer to download yet.")
    if not setup["url"].startswith(f"https://github.com/{REPO}/releases/download/") or not setup["digest"].startswith("sha256:"):
        raise RuntimeError("The new version couldn't be verified, so it wasn't installed.")
    state["total_mb"] = round(setup["size"] / 1e6)
    path = os.path.join(tempfile.mkdtemp(prefix="juspeakup-update-"), SETUP)
    req = urllib.request.Request(setup["url"], headers={"User-Agent": "JuSpeakUp-update"})
    h, done = hashlib.sha256(), 0
    with urllib.request.urlopen(req, timeout=60) as r, open(path, "wb") as f:
        while chunk := r.read(1 << 20):
            f.write(chunk)
            h.update(chunk)
            done += len(chunk)
            state["done_mb"] = round(done / 1e6)
    if h.hexdigest() != setup["digest"].removeprefix("sha256:"):
        os.remove(path)
        raise RuntimeError("The download was damaged, so it wasn't installed. Please try again.")
    return path


def launch(path: str) -> None:
    """Run the installer; it closes this app, updates, and starts it again."""
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen([path, "/SILENT", "/SUPPRESSMSGBOXES", "/CLOSEAPPLICATIONS", "/NORESTART", "/RESTART=1"], creationflags=flags, close_fds=True)
