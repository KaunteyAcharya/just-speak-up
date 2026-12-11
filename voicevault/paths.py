"""Standard per-user folders. VOICEVAULT_HOME overrides all of them (handy for tests)."""

from __future__ import annotations

import os
from pathlib import Path

from platformdirs import user_cache_dir, user_config_dir


def _override() -> Path | None:
    v = os.environ.get("VOICEVAULT_HOME")
    return Path(v) if v else None


def config_dir() -> Path:
    """Folder holding config.toml and the hotwords file."""
    o = _override()
    return o / "config" if o else Path(user_config_dir("voicevault", appauthor=False))


def cache_dir() -> Path:
    """Local, never-synced cache: models, search index."""
    o = _override()
    return o / "cache" if o else Path(user_cache_dir("voicevault", appauthor=False))


def models_dir() -> Path:
    """Where downloaded model weights live."""
    return Path(os.environ.get("VOICEVAULT_MODELS", cache_dir() / "models"))
