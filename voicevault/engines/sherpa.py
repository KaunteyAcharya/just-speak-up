"""Engines that run on sherpa-onnx (pure ONNX Runtime on the CPU, no PyTorch).

* ParakeetEngine: NVIDIA Parakeet TDT 0.6B (v2 English, v3 25 European languages).
  Gives per-token timestamps and log-probabilities, so we get word times and
  confidences.
* Qwen3AsrEngine: Alibaba Qwen3-ASR 0.6B. An LLM-style decoder: no timestamps,
  but it supports hotword biasing natively.
"""

from __future__ import annotations

import math
import os

import numpy as np

from voicevault.audio.io import SAMPLE_RATE
from voicevault.engines.base import ChunkResult, Engine, Word
from voicevault.models import ensure_model


def _threads() -> int:
    return max(1, min(8, (os.cpu_count() or 4) // 2))


def tokens_to_words(
    tokens: list[str],
    timestamps: list[float],
    durations: list[float] | None,
    log_probs: list[float] | None,
) -> list[Word]:
    """Join SentencePiece tokens into words.

    A token beginning with a space starts a new word; punctuation and other
    tokens attach to the current word. A word's confidence is the product of
    its token probabilities (exp of the summed log-probs).
    """
    words: list[Word] = []
    lp_sum = 0.0
    for i, tok in enumerate(tokens):
        t = timestamps[i] if i < len(timestamps) else None
        d = durations[i] if durations and i < len(durations) else 0.0
        lp = log_probs[i] if log_probs and i < len(log_probs) else 0.0
        if tok.startswith(" ") or not words:
            if words:
                words[-1].confidence = round(math.exp(lp_sum), 4)
            words.append(Word(tok.strip(), t, (t or 0.0) + d))
            lp_sum = lp
        else:
            words[-1].text += tok
            if t is not None:
                words[-1].end = t + d
            lp_sum += lp
    if words:
        words[-1].confidence = round(math.exp(lp_sum), 4)
    return [w for w in words if w.text]


class ParakeetEngine(Engine):
    """NVIDIA Parakeet TDT 0.6B through sherpa-onnx (int8, CPU)."""

    # Measured with `voicevault eval`: the int8 model drops words in chunks of
    # 20 s or more (long-form WER 5.6% at 25 s vs 2.2% at 12 s).
    max_chunk = 12.0

    def __init__(self, version: str = "v2", hotwords: list[str] | None = None) -> None:
        super().__init__(hotwords)
        import sherpa_onnx

        self.name = f"parakeet-{version}"
        self.languages = ("en",) if version == "v2" else None
        d = ensure_model(self.name)
        self._rec = sherpa_onnx.OfflineRecognizer.from_transducer(
            encoder=str(d / "encoder.int8.onnx"),
            decoder=str(d / "decoder.int8.onnx"),
            joiner=str(d / "joiner.int8.onnx"),
            tokens=str(d / "tokens.txt"),
            model_type="nemo_transducer",
            num_threads=_threads(),
        )

    def transcribe_chunk(self, samples: np.ndarray) -> ChunkResult:
        st = self._rec.create_stream()
        st.accept_waveform(SAMPLE_RATE, samples)
        self._rec.decode_stream(st)
        r = st.result
        words = tokens_to_words(
            list(r.tokens), list(r.timestamps), list(r.durations), list(r.ys_log_probs)
        )
        return ChunkResult(words=words, language=(r.lang or None) if self.languages is None else "en")


class Qwen3AsrEngine(Engine):
    """Alibaba Qwen3-ASR 0.6B through sherpa-onnx (int8, CPU)."""

    name = "qwen3-asr-0.6b"
    max_chunk = 25.0

    def __init__(self, hotwords: list[str] | None = None) -> None:
        super().__init__(hotwords)
        import sherpa_onnx

        d = ensure_model(self.name)
        self._rec = sherpa_onnx.OfflineRecognizer.from_qwen3_asr(
            conv_frontend=str(d / "conv_frontend.onnx"),
            encoder=str(d / "encoder.int8.onnx"),
            decoder=str(d / "decoder.int8.onnx"),
            tokenizer=str(d / "tokenizer"),
            num_threads=_threads(),
            max_new_tokens=256,
            hotwords=",".join(self.hotwords),
        )

    def transcribe_chunk(self, samples: np.ndarray) -> ChunkResult:
        st = self._rec.create_stream()
        st.accept_waveform(SAMPLE_RATE, samples)
        self._rec.decode_stream(st)
        r = st.result
        words = [Word(w) for w in r.text.split()]
        conf = None
        if r.ys_log_probs:
            conf = round(math.exp(float(np.mean(r.ys_log_probs))), 4)
        return ChunkResult(words=words, language=r.lang or None, confidence=conf)
