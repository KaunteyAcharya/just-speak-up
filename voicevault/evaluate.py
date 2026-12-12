"""`voicevault eval`: word error rate (WER) and speed for every engine.

Test sets:

* ``librispeech``: N utterances from LibriSpeech test-clean (CC-BY-4.0), spread
  evenly over the set, each transcribed on its own.
* ``long``: the same utterances joined into ~3-minute recordings with short
  silences in between, which exercises VAD, chunking and overlap merging.
* your own clips: any folder of audio files, each with a same-named ``.txt``
  reference transcript next to it (``--clips``).

Pipeline ablations (``--ablate``) re-run one engine with loudness
normalization or VAD switched off, so every technique's effect is measured
rather than assumed.
"""

from __future__ import annotations

import io
import json
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from voicevault.audio.io import SAMPLE_RATE, load_audio
from voicevault.paths import cache_dir

LIBRISPEECH_REPO = "openslr/librispeech_asr"
LIBRISPEECH_REV = "71cacbfb7e2354c4226d01e70d77d5fca3d04ba1"
LIBRISPEECH_FILE = "clean/test/0000.parquet"

_NUM = {
    "0": "zero", "1": "one", "2": "two", "3": "three", "4": "four", "5": "five",
    "6": "six", "7": "seven", "8": "eight", "9": "nine", "10": "ten",
}


def normalize_text(s: str) -> str:
    """Lower-case, drop punctuation (keep apostrophes), spell single digits, collapse spaces.

    Both hypothesis and reference go through this, so the score counts word
    mistakes, not formatting differences.
    """
    s = s.lower().replace("-", " ").replace("’", "'")
    s = re.sub(r"[^\w'\s]", " ", s)
    s = re.sub(r"(?<!\w)'|'(?!\w)", " ", s)
    words = [_NUM.get(w, w) for w in s.split()]
    return " ".join(words)


def wer(refs: list[str], hyps: list[str]) -> float:
    """Corpus-level WER over normalized texts."""
    import jiwer

    pairs = [(normalize_text(r), normalize_text(h)) for r, h in zip(refs, hyps, strict=False)]
    pairs = [(r, h) for r, h in pairs if r]
    return jiwer.wer([r for r, _ in pairs], [h for _, h in pairs])


@dataclass
class Item:
    """One test recording with its reference transcript."""

    id: str
    audio: np.ndarray
    ref: str


def librispeech(n: int = 200) -> list[Item]:
    """Load N test-clean utterances (downloads ~350 MB once)."""
    try:
        import pyarrow.parquet as pq
    except ImportError as e:  # pragma: no cover
        raise RuntimeError("`voicevault eval` needs the eval extra: pip install 'voicevault[eval]'") from e
    import soundfile as sf
    from huggingface_hub import hf_hub_download

    path = hf_hub_download(
        LIBRISPEECH_REPO,
        LIBRISPEECH_FILE,
        repo_type="dataset",
        revision=LIBRISPEECH_REV,
        local_dir=cache_dir() / "eval",
    )
    table = pq.read_table(path, columns=["id", "audio", "text"])
    total = table.num_rows
    idx = np.linspace(0, total - 1, min(n, total)).astype(int)
    rows = table.take(idx).to_pylist()
    items = []
    for r in rows:
        data, sr = sf.read(io.BytesIO(r["audio"]["bytes"]), dtype="float32")
        assert sr == SAMPLE_RATE
        items.append(Item(r["id"], data, r["text"]))
    return items


def make_long(items: list[Item], target_sec: float = 180.0, gap: float = 0.6) -> list[Item]:
    """Join utterances into long recordings separated by `gap` seconds of silence."""
    out: list[Item] = []
    buf: list[np.ndarray] = []
    refs: list[str] = []
    sil = np.zeros(int(gap * SAMPLE_RATE), dtype=np.float32)
    for it in items:
        buf += [it.audio, sil]
        refs.append(it.ref)
        if sum(b.size for b in buf) / SAMPLE_RATE >= target_sec:
            out.append(Item(f"long{len(out)}", np.concatenate(buf), " ".join(refs)))
            buf, refs = [], []
    if buf:
        out.append(Item(f"long{len(out)}", np.concatenate(buf), " ".join(refs)))
    return out


def user_clips(folder: Path) -> list[Item]:
    """Audio files that have a same-named .txt reference."""
    items = []
    for txt in sorted(folder.rglob("*.txt")):
        for ext in (".wav", ".flac", ".mp3", ".m4a", ".ogg", ".opus", ".webm"):
            audio = txt.with_suffix(ext)
            if audio.exists():
                items.append(Item(audio.name, load_audio(audio), txt.read_text(encoding="utf-8")))
                break
    return items


@dataclass
class Result:
    """Score for one engine/config on one test set."""

    engine: str
    variant: str
    dataset: str
    n: int
    wer: float
    audio_sec: float
    proc_sec: float

    @property
    def rtfx(self) -> float:
        return self.audio_sec / self.proc_sec if self.proc_sec else 0.0


def run_one(engine, items: list[Item], dataset: str, variant: str = "default", **kw) -> Result:
    """Transcribe every item and score it."""
    hyps: list[str] = []
    t0 = time.perf_counter()
    for it in items:
        hyps.append(engine.transcribe(it.audio, **kw).text)
    dt = time.perf_counter() - t0
    audio_sec = sum(it.audio.size for it in items) / SAMPLE_RATE
    return Result(
        engine.name, variant, dataset, len(items),
        round(wer([i.ref for i in items], hyps), 4), round(audio_sec, 1), round(dt, 1),
    )


def to_markdown(results: list[Result]) -> str:
    """Results table for the README."""
    lines = [
        "| Engine | Variant | Test set | Clips | WER | Speed (× real time) |",
        "|---|---|---|---:|---:|---:|",
    ]
    for r in results:
        lines.append(
            f"| {r.engine} | {r.variant} | {r.dataset} | {r.n} | {r.wer * 100:.2f}% | {r.rtfx:.1f}× |"
        )
    return "\n".join(lines) + "\n"


def save(results: list[Result], out_dir: Path) -> Path:
    """Write results.json and results.md; returns the .md path."""
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(
        json.dumps([asdict(r) | {"rtfx": round(r.rtfx, 2)} for r in results], indent=2)
    )
    md = out_dir / "results.md"
    md.write_text(to_markdown(results), encoding="utf-8")
    return md
