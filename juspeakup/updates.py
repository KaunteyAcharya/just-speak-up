"""Update check for the installed Windows app.

Asks GitHub's public releases API which version is newest. The request carries
nothing about the user or their recordings (no id, no stats), and only runs when
`check_updates` is on (Settings).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request

from juspeakup import __version__

REPO = "KaunteyAcharya/just-speak-up"
LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
SETUP = f"https://github.com/{REPO}/releases/latest/download/JuSpeakUp-Setup.exe"
_cache: dict = {}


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
    _cache.update(t=time.time(), r=res)
    return res


def install() -> None:
    """Download the newest installer and run it; it closes this app, updates, and starts it again."""
    path = os.path.join(tempfile.mkdtemp(prefix="juspeakup-update-"), "JuSpeakUp-Setup.exe")
    req = urllib.request.Request(SETUP, headers={"User-Agent": "JuSpeakUp-update"})
    with urllib.request.urlopen(req, timeout=60) as r, open(path, "wb") as f:
        while chunk := r.read(1 << 20):
            f.write(chunk)
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen([path, "/SILENT", "/SUPPRESSMSGBOXES", "/CLOSEAPPLICATIONS", "/NORESTART", "/RESTART=1"], creationflags=flags, close_fds=True)
