"""OpenAI Whisper large-v3-turbo through faster-whisper (CTranslate2).

Used as the multilingual engine (99 languages). Runs on CUDA (int8_float16)
when available, otherwise on the CPU (int8). Custom vocabulary goes in through
Whisper's initial prompt.
"""

from __future__ import annotations

import numpy as np

from juspeakup.engines.base import ChunkResult, Engine, Word, logprob_to_conf
from juspeakup.hardware import cuda_available
from juspeakup.models import ensure_model


class WhisperEngine(Engine):
    """faster-whisper backend."""

    name = "whisper-turbo"
    languages = None
    max_chunk = 28.0

    def __init__(
        self,
        hotwords: list[str] | None = None,
        device: str = "auto",
        language: str | None = None,
    ) -> None:
        super().__init__(hotwords)
        from juspeakup.addons import ensure_whisper

        ensure_whisper()
        try:
            from faster_whisper import WhisperModel
        except ImportError as e:  # pragma: no cover
            raise RuntimeError(
                "The Whisper engine needs the optional extra: pip install 'juspeakup[whisper]'"
            ) from e
        path = str(ensure_model(self.name))
        use_cuda = device == "cuda" or (device == "auto" and cuda_available())
        self.device = "cuda" if use_cuda else "cpu"
        try:
            self._model = WhisperModel(
                path, device=self.device, compute_type="int8_float16" if use_cuda else "int8"
            )
        except Exception:
            if not use_cuda:
                raise
            self.device = "cpu"
            self._model = WhisperModel(path, device="cpu", compute_type="int8")
        self.language = language
        self._prompt = (", ".join(self.hotwords) + ".") if self.hotwords else None

    def transcribe_chunk(self, samples: np.ndarray) -> ChunkResult:
        segs, info = self._model.transcribe(
            samples,
            language=self.language,
            beam_size=5,
            vad_filter=False,  # VAD already applied by the pipeline
            word_timestamps=True,
            condition_on_previous_text=False,
            initial_prompt=self._prompt,
        )
        words: list[Word] = []
        for s in segs:
            if s.no_speech_prob > 0.6 and s.avg_logprob < -1.0:
                continue  # likely a hallucination on non-speech
            for w in s.words or []:
                words.append(Word(w.word.strip(), w.start, w.end, round(float(w.probability), 4)))
            if not s.words:
                words.extend(Word(t, confidence=logprob_to_conf(s.avg_logprob)) for t in s.text.split())
        return ChunkResult(words=words, language=info.language)
