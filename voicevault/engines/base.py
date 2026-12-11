"""The Engine interface and the shared transcription pipeline.

An engine only has to turn one short chunk (<= ~30 s of 16 kHz audio) into
words. Everything else (normalization, VAD, chunking at silences, overlap
merging, building sentence segments) happens once, here, for every engine, so
engines are compared on equal terms.
"""

from __future__ import annotations

import math
import re
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field

import numpy as np

from voicevault.audio.chunk import Chunk, merge_overlap, plan, plan_cuts
from voicevault.audio.io import SAMPLE_RATE, normalize_loudness


@dataclass
class Word:
    """One word with times in seconds relative to the chunk, and a 0..1 confidence."""

    text: str
    start: float | None = None
    end: float | None = None
    confidence: float | None = None


@dataclass
class ChunkResult:
    """What an engine returns for one chunk."""

    words: list[Word]
    language: str | None = None
    confidence: float | None = None  # chunk-level, if the engine has no word scores


@dataclass
class Segment:
    """A sentence-like span of the final transcript, times in seconds from the file start."""

    text: str
    start: float
    end: float
    confidence: float | None = None
    language: str | None = None


@dataclass
class Transcript:
    """Full result of transcribing one recording."""

    segments: list[Segment]
    engine: str
    duration: float
    language: str | None = None
    extra: dict = field(default_factory=dict)

    @property
    def text(self) -> str:
        return " ".join(s.text for s in self.segments).strip()

    def to_dict(self) -> dict:
        d = asdict(self)
        d["text"] = self.text
        return d


class Engine(ABC):
    """A speech-to-text backend."""

    name: str = "engine"
    #: Language codes the model handles; None means "many / auto-detect".
    languages: tuple[str, ...] | None = None
    #: Longest chunk, in seconds, the model handles well.
    max_chunk: float = 25.0

    def __init__(self, hotwords: list[str] | None = None) -> None:
        self.hotwords = hotwords or []

    @abstractmethod
    def transcribe_chunk(self, samples: np.ndarray) -> ChunkResult:
        """Transcribe one short 16 kHz mono float32 chunk."""

    def transcribe(
        self,
        audio: np.ndarray,
        *,
        use_vad: bool = True,
        normalize: bool = False,
        progress=None,
    ) -> Transcript:
        """Run the full pipeline on a whole recording."""
        return run_pipeline(self, audio, use_vad=use_vad, normalize=normalize, progress=progress)


_SENTENCE_END = re.compile(r"[.!?]['\")\]]*$")


def run_pipeline(
    engine: Engine,
    audio: np.ndarray,
    *,
    use_vad: bool = True,
    normalize: bool = False,
    progress=None,
) -> Transcript:
    """(Normalize) -> cut planning -> engine -> merge overlaps -> sentence segments.

    Recordings up to one chunk long go to the engine whole (VAD cost accuracy
    there). Longer ones keep everything that VAD calls speech OR that is
    louder than -50 dBFS: VAD alone missed quiet laptop-mic speech, and true
    silence makes models skip or repeat words. Long stretches are cut at their
    quietest moments.
    Loudness normalization is off by default: it made no measurable difference
    in `voicevault eval`.
    """
    duration = audio.size / SAMPLE_RATE
    if normalize:
        audio = normalize_loudness(audio)
    # Inaudible -80 dBFS noise floor: stretches of exact digital zeros (trimmed
    # files, joined clips) make Parakeet return nothing for a whole chunk.
    audio = audio + np.random.default_rng(0).normal(0, 1e-4, audio.size).astype(np.float32)
    regions: list[tuple[int, int]] = []
    if use_vad and duration > engine.max_chunk:
        from voicevault.audio.vad import speech_regions

        regions = speech_regions(normalize_loudness(audio))
    if duration <= engine.max_chunk:
        chunks = [Chunk(0, audio.size)] if audio.size else []
    elif use_vad:
        chunks = plan(audio, regions, max_len=engine.max_chunk)
    else:
        chunks = plan_cuts(audio, [], max_len=engine.max_chunk)

    all_words: list[Word] = []
    langs: list[str] = []
    for i, ch in enumerate(chunks):
        res = engine.transcribe_chunk(audio[ch.start : ch.end])
        if res.language:
            langs.append(res.language)
        offset = ch.start / SAMPLE_RATE
        chunk_len = (ch.end - ch.start) / SAMPLE_RATE
        words = _place_words(res, offset, chunk_len)
        if ch.overlap_before and all_words:
            k = merge_overlap([w.text for w in all_words], [w.text for w in words])
            words = words[k:]
        all_words.extend(words)
        if progress:
            progress(i + 1, len(chunks))

    language = max(set(langs), key=langs.count) if langs else None
    return Transcript(
        segments=_to_segments(all_words, language),
        engine=engine.name,
        duration=duration,
        language=language,
        extra={"chunks": len(chunks)},
    )


def _place_words(res: ChunkResult, offset: float, chunk_len: float) -> list[Word]:
    """Shift word times to the file timeline; spread untimed words evenly over the chunk."""
    words = [w for w in res.words if w.text.strip()]
    n = len(words)
    out: list[Word] = []
    total_chars = sum(len(w.text) for w in words) or 1
    pos = 0
    for w in words:
        if w.start is not None and w.end is not None:
            s, e = offset + w.start, offset + w.end
        else:  # proportional to character count: rough but monotonic
            s = offset + chunk_len * pos / total_chars
            pos += len(w.text)
            e = offset + chunk_len * pos / total_chars
        conf = w.confidence if w.confidence is not None else res.confidence
        out.append(Word(w.text, round(s, 3), round(e, 3), conf))
    return out if n else []


def _to_segments(words: list[Word], language: str | None, max_words: int = 40) -> list[Segment]:
    """Group words into sentence segments (split at . ! ? or long pauses)."""
    segs: list[Segment] = []
    cur: list[Word] = []

    def flush() -> None:
        if not cur:
            return
        confs = [w.confidence for w in cur if w.confidence is not None]
        segs.append(
            Segment(
                text=" ".join(w.text for w in cur),
                start=cur[0].start or 0.0,
                end=cur[-1].end or 0.0,
                confidence=round(float(np.mean(confs)), 4) if confs else None,
                language=language,
            )
        )
        cur.clear()

    for w in words:
        if cur and (w.start or 0) - (cur[-1].end or 0) > 1.5:
            flush()
        cur.append(w)
        if _SENTENCE_END.search(w.text) or len(cur) >= max_words:
            flush()
    flush()
    return segs


def logprob_to_conf(lp: float) -> float:
    """Convert a mean log-probability to a 0..1 confidence."""
    return round(float(min(1.0, max(0.0, math.exp(lp)))), 4)
