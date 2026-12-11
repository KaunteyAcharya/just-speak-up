"""Engine registry and automatic selection."""

from __future__ import annotations

from voicevault.engines.base import Engine, Segment, Transcript

ENGINES = {
    "parakeet-v2": "Parakeet TDT 0.6B v2: English, CPU, fast; the default",
    "parakeet-v3": "Parakeet TDT 0.6B v3: 25 European languages, CPU",
    "qwen3-asr-0.6b": "Qwen3-ASR 0.6B: 30 languages, CPU, hotword biasing",
    "whisper-turbo": "Whisper large-v3-turbo: 99 languages, GPU or CPU",
}


def pick_engine(language: str | None = "en") -> str:
    """Choose the best engine this machine runs at a usable speed.

    Defaults come from `voicevault eval` measurements (see README): Parakeet v2
    is the most accurate English engine here and fast on a plain CPU; other
    languages go to Whisper.
    """
    if language in (None, "en"):
        return "parakeet-v2"
    return "whisper-turbo"


def load_engine(name: str, hotwords: list[str] | None = None, **kw) -> Engine:
    """Instantiate an engine by registry name ("auto" picks one)."""
    language = kw.pop("language", None)
    device = kw.pop("device", "auto")
    if name == "auto":
        name = pick_engine(language or "en")
    if name in ("parakeet-v2", "parakeet-v3"):
        from voicevault.engines.sherpa import ParakeetEngine

        return ParakeetEngine(name.split("-")[1], hotwords=hotwords)
    if name == "qwen3-asr-0.6b":
        from voicevault.engines.sherpa import Qwen3AsrEngine

        return Qwen3AsrEngine(hotwords=hotwords)
    if name == "whisper-turbo":
        from voicevault.engines.whisper import WhisperEngine

        return WhisperEngine(hotwords=hotwords, language=language, device=device, **kw)
    raise ValueError(f"Unknown engine {name!r}. Choose from: auto, {', '.join(ENGINES)}")


__all__ = ["ENGINES", "Engine", "Segment", "Transcript", "load_engine", "pick_engine"]
