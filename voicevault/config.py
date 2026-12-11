"""User configuration, stored as TOML in the user config folder.

Example ``config.toml``::

    engine = "auto"          # auto | parakeet-v2 | parakeet-v3 | qwen3-asr-0.6b | whisper-turbo
    language = "en"          # used by "auto" and by Whisper; "" = auto-detect
    vault = "~/VoiceVault"   # where recordings and transcripts are saved
    keep_audio = true
    normalize = false     # measured: hurts WER
    vad = true
    denoise = false
    device = "auto"          # auto | cuda | cpu (Whisper only)

Custom vocabulary lives in ``hotwords.txt`` next to it, one term per line.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, fields
from pathlib import Path

from voicevault.paths import config_dir


@dataclass
class Config:
    """All settings, with defaults."""

    engine: str = "auto"
    language: str = "en"
    vault: str = "~/VoiceVault"
    keep_audio: bool = True
    normalize: bool = False
    vad: bool = True
    denoise: bool = False
    device: str = "auto"

    @property
    def vault_path(self) -> Path:
        return Path(self.vault).expanduser()

    @property
    def hotwords_path(self) -> Path:
        return config_dir() / "hotwords.txt"

    def hotwords(self) -> list[str]:
        """Terms from hotwords.txt (blank lines and # comments ignored)."""
        p = self.hotwords_path
        if not p.exists():
            return []
        out = []
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.split("#", 1)[0].strip()
            if line:
                out.append(line)
        return out


def config_path() -> Path:
    return config_dir() / "config.toml"


def load_config(path: Path | None = None) -> Config:
    """Read config.toml, ignoring unknown keys; missing file means defaults."""
    p = path or config_path()
    cfg = Config()
    if p.exists():
        data = tomllib.loads(p.read_text(encoding="utf-8"))
        known = {f.name for f in fields(Config)}
        for k, v in data.items():
            if k in known:
                setattr(cfg, k, v)
    return cfg
