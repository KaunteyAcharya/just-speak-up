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


def _frame_db(audio, frame: int):
    import numpy as np

    n = max(1, audio.size // frame)
    f = audio[: n * frame].reshape(n, frame) if audio.size >= frame else audio.reshape(1, -1)
    return 20 * np.log10(np.sqrt(np.mean(f**2, axis=1)) + 1e-9)


def plan_cuts(
    audio,
    regions: list[tuple[int, int]] | None,
    max_len: float = 25.0,
    search: float = 8.0,
    overlap: float = 2.0,
    frame_sec: float = 0.1,
) -> list[Chunk]:
    """Split a whole recording into chunks without discarding any audio.

    Each cut is placed at the quietest 100 ms frame in the last `search`
    seconds before `max_len`. Frames that VAD marked as speech are penalized,
    so cuts prefer real pauses. If even the best spot is not clearly quieter
    than typical speech (no pause), the chunks overlap by `overlap` seconds and
    the duplicate words are removed later by `merge_overlap`.
    """
    import numpy as np

    if overlap >= max_len / 2:
        raise ValueError("overlap must be shorter than half of max_len")
    total = audio.size
    max_n = int(max_len * SAMPLE_RATE)
    if total <= max_n:
        return [Chunk(0, total)] if total else []
    frame = int(frame_sec * SAMPLE_RATE)
    db = _frame_db(audio, frame)
    speech = np.zeros(db.size, dtype=bool)
    for s, e in regions or []:
        speech[s // frame : e // frame + 1] = True
    score = db + 20.0 * speech
    loud = float(np.percentile(db, 75))
    ov = int(overlap * SAMPLE_RATE)

    chunks: list[Chunk] = []
    pos, prev_overlap = 0, 0
    while total - pos > max_n:
        # search only the second half of the window so every step advances
        # by at least max_len/2 - overlap (> 0 because overlap < max_len/2)
        lo = (pos + max_n - min(int(search * SAMPLE_RATE), max_n // 2)) // frame
        hi = (pos + max_n) // frame
        i = lo + int(np.argmin(score[lo:hi]))
        cut = i * frame + frame // 2
        chunks.append(Chunk(pos, cut, prev_overlap))
        if db[i] < loud - 20 or (db[i] < loud - 10 and not speech[i]):
            pos, prev_overlap = cut, 0  # clean pause: no overlap needed
        else:
            pos, prev_overlap = max(0, cut - ov), ov
    chunks.append(Chunk(pos, total, prev_overlap))
    return chunks


def keep_regions(
    audio,
    regions: list[tuple[int, int]],
    floor_db: float = -50.0,
    frame_sec: float = 0.1,
    pad: float = 0.2,
    bridge: float = 0.3,
) -> list[tuple[int, int]]:
    """Parts of the recording worth transcribing: VAD speech OR anything above `floor_db`.

    VAD alone misses quiet speech on laptop mics, while feeding long stretches
    of true silence makes models skip or repeat words. This keeps everything
    that is either detected speech or audibly not silent, padded by `pad`
    seconds, and joins pieces separated by less than `bridge` seconds.
    """
    import numpy as np

    if audio.size == 0:
        return []
    frame = int(frame_sec * SAMPLE_RATE)
    db = _frame_db(audio, frame)
    keep = db > floor_db
    for s, e in regions:
        keep[s // frame : e // frame + 1] = True
    p = int(round(pad / frame_sec))
    if p:
        idx = np.flatnonzero(keep)
        for d in range(1, p + 1):
            keep[np.clip(idx - d, 0, keep.size - 1)] = True
            keep[np.clip(idx + d, 0, keep.size - 1)] = True
    runs: list[tuple[int, int]] = []
    i = 0
    while i < keep.size:
        if keep[i]:
            j = i
            while j < keep.size and keep[j]:
                j += 1
            runs.append((i * frame, min(audio.size, j * frame)))
            i = j
        else:
            i += 1
    if runs:
        runs[-1] = (runs[-1][0], audio.size if keep[-1] else runs[-1][1])
    gap = int(bridge * SAMPLE_RATE)
    merged: list[tuple[int, int]] = []
    for s, e in runs:
        if merged and s - merged[-1][1] < gap:
            merged[-1] = (merged[-1][0], e)
        else:
            merged.append((s, e))
    return merged


def plan(audio, regions: list[tuple[int, int]], max_len: float = 25.0, overlap: float = 2.0) -> list[Chunk]:
    """Full chunk plan for a recording.

    1. Keep only regions worth transcribing (`keep_regions`).
    2. Pack neighbouring regions into chunks up to `max_len` (`plan_chunks`).
    3. A region longer than `max_len` is split at its quietest moments
       (`plan_cuts`), overlapping only where there is no real pause.
    """
    out: list[Chunk] = []
    max_n = int(max_len * SAMPLE_RATE)
    for ch in plan_chunks(keep_regions(audio, regions), max_len=max_len, overlap=overlap, max_gap=1.0):
        if ch.overlap_before:  # part of a long region: replaced by smart cuts below
            continue
        if ch.end - ch.start < max_n:
            out.append(ch)
            continue
        # find the whole long region starting here and cut it smartly
        end = ch.end
        for r_s, r_e in keep_regions(audio, regions):
            if r_s <= ch.start < r_e:
                end = r_e
                break
        sub = [(max(0, s - ch.start), min(end, e) - ch.start) for s, e in regions if s < end and e > ch.start]
        out.extend(
            Chunk(ch.start + c.start, ch.start + c.end, c.overlap_before)
            for c in plan_cuts(audio[ch.start:end], sub, max_len=max_len, overlap=overlap)
        )
    return out
