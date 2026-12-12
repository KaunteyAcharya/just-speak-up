"""Standard per-user folders. JUSPEAKUP_HOME overrides all of them (handy for tests)."""

from __future__ import annotations

import os
from pathlib import Path

from platformdirs import user_cache_dir, user_config_dir

APP = "juspeakup"
OLD_APP = "voicevault"  # the project's earlier name


def _override() -> Path | None:
    v = os.environ.get("JUSPEAKUP_HOME")
    return Path(v) if v else None


# Identity files: the old copy wins, so paired phones and synced file names keep working.
_KEEP_OLD = {"device_id", "access_key"}
_done = False


def _merge(old: Path, new: Path) -> None:
    """Move everything from `old` into `new` without overwriting (except identity files)."""
    new.mkdir(parents=True, exist_ok=True)
    for item in list(old.iterdir()):
        target = new / item.name
        try:
            if not target.exists():
                item.rename(target)
            elif item.is_dir() and target.is_dir():
                _merge(item, target)
            elif item.name in _KEEP_OLD and item.is_file():
                item.replace(target)
        except OSError:
            continue  # in use or on another drive: leave it where it is
    try:
        old.rmdir()  # only succeeds if the old folder is now empty
    except OSError:
        pass


def _migrate() -> None:
    """Carry folders over from the old app name, once per run.

    Moves (renames) rather than copies, so downloaded models are not copied or
    downloaded again; device id, access key and certificates come along too.
    """
    global _done
    if _done or _override():
        return
    _done = True
    pairs = [
        (Path(user_config_dir(OLD_APP, appauthor=False)), Path(user_config_dir(APP, appauthor=False))),
        (Path(user_cache_dir(OLD_APP, appauthor=False)), Path(user_cache_dir(APP, appauthor=False))),
    ]
    for old, new in pairs:  # config first: on Windows the cache folder sits inside it
        if old.is_dir():
            try:
                if not new.exists():
                    new.parent.mkdir(parents=True, exist_ok=True)
                    old.rename(new)
                else:
                    _merge(old, new)
            except OSError:
                pass


def config_dir() -> Path:
    """Folder holding config.toml and the hotwords file."""
    o = _override()
    if o:
        return o / "config"
    _migrate()
    return Path(user_config_dir(APP, appauthor=False))


def cache_dir() -> Path:
    """Local, never-synced cache: models, search index."""
    o = _override()
    if o:
        return o / "cache"
    _migrate()
    return Path(user_cache_dir(APP, appauthor=False))


def models_dir() -> Path:
    """Where downloaded model weights live."""
    return Path(os.environ.get("JUSPEAKUP_MODELS", cache_dir() / "models"))


def default_vault() -> str:
    """~/JuSpeakUp, or ~/VoiceVault if recordings already live there under the old name."""
    old = Path("~/VoiceVault").expanduser()
    new = Path("~/JuSpeakUp").expanduser()
    return "~/VoiceVault" if old.exists() and not new.exists() else "~/JuSpeakUp"
