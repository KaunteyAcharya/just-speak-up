"""Planning chunks from VAD regions and merging overlapped chunk transcripts.

Chunks are built from whole speech regions and cut at silences. Only when one
uninterrupted run of speech is longer than `max_len` is it split with a fixed
overlap; those overlapping transcripts are then joined by `merge_overlap`,
which drops the words both chunks heard.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from voicevault.audio.io import SAMPLE_RATE


@dataclass(frozen=True)
class Chunk:
    """A slice of the recording to transcribe in one engine call."""

    start: int  # sample index
    end: int
    overlap_before: int = 0  # samples shared with the previous chunk


def plan_chunks(
    regions: list[tuple[int, int]],
    max_len: float = 25.0,
    overlap: float = 2.0,
    max_gap: float = 1.0,
) -> list[Chunk]:
    """Group speech regions into chunks no longer than `max_len` seconds.

    Neighbouring regions separated by less than `max_gap` seconds of silence are
    packed into one chunk while it stays under `max_len`, so the engine sees
    more context. Longer single regions are split with `overlap` seconds of
    shared audio.
    """
    max_n = int(max_len * SAMPLE_RATE)
    ov = int(overlap * SAMPLE_RATE)
    gap_n = int(max_gap * SAMPLE_RATE)
    chunks: list[Chunk] = []
    cur: tuple[int, int] | None = None

    def flush() -> None:
        nonlocal cur
        if cur is None:
            return
        s, e = cur
        if e - s <= max_n:
            chunks.append(Chunk(s, e))
        else:
            pos, first = s, True
            while pos < e:
                end = min(pos + max_n, e)
                chunks.append(Chunk(pos, end, 0 if first else ov))
                if end == e:
                    break
                pos, first = end - ov, False
        cur = None

    for s, e in regions:
        if cur is not None and s - cur[1] <= gap_n and e - cur[0] <= max_n:
            cur = (cur[0], e)
        else:
            flush()
            cur = (s, e)
    flush()
    return chunks


def _norm(w: str) -> str:
    return re.sub(r"[^\w']", "", w.lower())


def merge_overlap(prev: list[str], nxt: list[str], max_words: int = 12) -> int:
    """How many leading words of `nxt` repeat the tail of `prev`.

    Finds the longest k (up to `max_words`) where the last k words of `prev`
    equal the first k words of `nxt`, ignoring case and punctuation. If no exact
    match exists, it looks for the best partial alignment of at least 2 words,
    which tolerates a mis-heard word at the cut point.
    """
    a = [_norm(w) for w in prev[-max_words:]]
    b = [_norm(w) for w in nxt[:max_words]]
    for k in range(min(len(a), len(b)), 0, -1):
        if a[-k:] == b[:k]:
            return k
    best_k, best_score = 0, 0.0
    for k in range(2, min(len(a), len(b)) + 1):
        same = sum(x == y for x, y in zip(a[-k:], b[:k], strict=False))
        score = same / k
        if same >= 2 and score >= 0.6 and score * k > best_score * max(best_k, 1):
            best_k, best_score = k, score
    return best_k
