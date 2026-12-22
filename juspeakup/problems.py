"""What goes into "Report a problem".

Errors are noted in ``errors.json`` in the settings folder (the last 20). The report is put
together only when someone opens it, is shown to them in full, and is never sent by the app.
It holds no recordings, transcripts, window titles, names or folder paths.
"""

from __future__ import annotations

import json
import platform
import re
import sys
import threading
import traceback
from datetime import datetime
from pathlib import Path

from juspeakup import __version__

KEEP = 20
_lock = threading.Lock()


def _file() -> Path:
    from juspeakup.paths import config_dir

    return config_dir() / "errors.json"


def scrub(text: str) -> str:
    """Take personal folders, web keys and addresses out of an error message."""
    text = text.replace(str(Path.home()), "~").replace(str(Path.home()).replace("\\", "\\\\"), "~")
    text = re.sub(r"(?i)([a-z]:[\\/]+users[\\/]+|/home/|/Users/)[^\\/\s'\"]+", r"\1...", text)
    text = re.sub(r"([?&]key=)[^&\s'\"]+", r"\1...", text)
    text = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "(email)", text)
    return text[:400]


def errors() -> list[dict]:
    try:
        data = json.loads(_file().read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def note(where: str, err: BaseException | str) -> None:
    """Remember an error. Never raises: noting a problem must not cause another."""
    try:
        line = ""
        if isinstance(err, BaseException):
            frames = traceback.extract_tb(err.__traceback__)
            ours = [f for f in frames if "juspeakup" in f.filename.replace("\\", "/")] or frames
            if ours:
                line = f" ({Path(ours[-1].filename).name}:{ours[-1].lineno})"
            what = f"{type(err).__name__}: {err}"
        else:
            what = str(err)
        item = {"time": datetime.now().isoformat(timespec="minutes"), "version": __version__,
                "where": where, "error": scrub(what) + line}
        with _lock:
            items = errors()
            items.append(item)
            p = _file()
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(items[-KEEP:], indent=1, ensure_ascii=False), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def watch() -> None:
    """Also note errors nobody caught (called once by the app)."""
    old_thread, old_main = threading.excepthook, sys.excepthook

    def in_thread(a):
        if a.exc_value is not None:
            note("background task", a.exc_value)
        old_thread(a)

    def in_main(t, e, tb):
        if not issubclass(t, KeyboardInterrupt):
            note("app", e)
        old_main(t, e, tb)

    threading.excepthook, sys.excepthook = in_thread, in_main


def report(facts: dict[str, str]) -> str:
    """The text of the report: version, computer, what is switched on, recent errors."""
    from juspeakup.hardware import detect

    hw = detect()
    kind = "installed app" if getattr(sys, "frozen", False) else "Python package"
    rows = {
        "JuSpeakUp": f"{__version__} ({kind})",
        "System": f"{platform.system()} {platform.release()} ({platform.version()}), {platform.machine()}",
        "Computer": f"{hw.ram_gb or '?'} GB memory, {hw.cpu_threads} processor threads",
        **facts,
    }
    out = [f"{k}: {v}" for k, v in rows.items()]
    recent = errors()[-8:]
    out += ["", "Recent errors:" if recent else "Recent errors: none"]
    out += [f"- {e.get('time')} [{e.get('where')}, {e.get('version')}] {e.get('error')}" for e in reversed(recent)]
    return "\n".join(out)
