"""User configuration, stored as TOML in the user config folder.

Example ``config.toml``::

    engine = "auto"          # auto | parakeet-v2 | parakeet-v3 | qwen3-asr-0.6b | whisper-turbo
    language = "en"          # used by "auto" and by Whisper; "" = auto-detect
    vault = "~/JuSpeakUp"   # where recordings are saved (~/VoiceVault is kept if it exists)
    keep_audio = true
    normalize = false     # measured: hurts WER
    vad = true
    denoise = false
    device = "auto"          # auto | cuda | cpu (Whisper only)

    # Dictation (juspeakup dictate, and the phone bubble at /dictate)
    dictate_hotkey = "ctrl+alt"   # hold to talk; e.g. "ctrl_r", "ctrl+shift", "f9"
    dictate_cleanup = "basic"     # off | basic (drop um/uh) | llm (local AI rewrite)
    dictate_save = true           # also keep dictations in the vault (tag "dictation")
    dictate_method = "paste"      # paste (fast, any language) | type

    # Local AI for summaries, cleanup and "ask" (any Ollama or OpenAI-compatible server)
    llm_provider = "ollama"       # ollama | openai (llama.cpp server, LM Studio, ...)
    llm_url = "http://127.0.0.1:11434"
    llm_model = "qwen3:4b-instruct"   # Qwen3-4B-Instruct-2507, Apache-2.0
    embed_model = "nomic-embed-text"

Custom vocabulary lives in ``hotwords.txt`` next to it, one term per line.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path

from juspeakup.paths import config_dir, default_vault


@dataclass
class Config:
    """All settings, with defaults."""

    engine: str = "auto"
    language: str = "en"
    vault: str = field(default_factory=default_vault)
    keep_audio: bool = True
    normalize: bool = False
    vad: bool = True
    denoise: bool = False
    device: str = "auto"
    dictate_hotkey: str = "ctrl+alt"
    dictate_cleanup: str = "basic"
    dictate_save: bool = True
    dictate_method: str = "paste"
    dictate_live: bool = True       # show words while you speak (desktop bubble)
    dictate_whisper: bool = False   # boost quiet speech (whisper mode)
    voice_name: str = "heart"       # Ju's voice (see Settings)
    voice_speed: float = 1.0        # 0.7 (slow) to 1.5 (fast)
    ju_mode: str = "type"
    ju_color: str = "volt"          # Ju's personality colour           # the bubble: "type" (types what you say) or "talk" (answers you out loud)
    auto_topics: bool = True        # local AI adds topic chips to new recordings
    user_name: str = ""
    about_me: str = ""             # what you told Ju about yourself (stays on this computer)            # what Ju calls you (say "Ju, my name is ..." or set it in Settings)
    check_updates: bool = True      # ask GitHub once a day whether a newer version exists (sends nothing about you)
    llm_provider: str = "ollama"
    llm_url: str = "http://127.0.0.1:11434"
    llm_model: str = "qwen3:4b-instruct"
    embed_model: str = "nomic-embed-text"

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


def set_config_value(key: str, value: bool | int | str, path: Path | None = None) -> None:
    """Change one setting in config.toml, keeping the rest of the file (and its comments) as they are."""
    import json
    import re

    if key not in {f.name for f in fields(Config)}:
        raise KeyError(key)
    p = path or config_path()
    text = p.read_text(encoding="utf-8") if p.exists() else ""
    line = f"{key} = {json.dumps(value)}"
    pat = re.compile(rf"^{re.escape(key)}\s*=.*$", re.M)
    text = pat.sub(line, text, count=1) if pat.search(text) else (text.rstrip("\n") + "\n" if text.strip() else "") + line + "\n"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
