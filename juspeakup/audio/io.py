"""Decoding any audio/video file to 16 kHz mono float32, plus loudness normalization."""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # no console window flashes on Windows

SAMPLE_RATE = 16_000


def ffmpeg_exe() -> str:
    """Path to an ffmpeg binary: the bundled imageio-ffmpeg one, else 'ffmpeg' on PATH."""
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # pragma: no cover - fallback when the wheel lacks a binary
        return "ffmpeg"


def load_audio(path: str | Path, sample_rate: int = SAMPLE_RATE) -> np.ndarray:
    """Decode any format ffmpeg understands into mono float32 samples in [-1, 1]."""
    cmd = [
        ffmpeg_exe(), "-nostdin", "-hide_banner", "-loglevel", "error",
        "-i", str(path), "-f", "f32le", "-ac", "1", "-ar", str(sample_rate), "-",
    ]
    proc = subprocess.run(cmd, capture_output=True, check=False, creationflags=NO_WINDOW)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg could not decode {path}: {proc.stderr.decode(errors='replace')}")
    return np.frombuffer(proc.stdout, dtype=np.float32).copy()


def normalize_loudness(
    audio: np.ndarray, target_dbfs: float = -20.0, peak_limit: float = 0.95
) -> np.ndarray:
    """Scale speech to a steady RMS level without clipping.

    RMS is measured on the louder half of 30 ms frames, so long silences do not
    inflate the gain. Quiet noise-only input (< -60 dBFS) is left untouched.
    """
    if audio.size == 0:
        return audio
    frame = 480
    n = audio.size // frame
    if n == 0:
        rms = float(np.sqrt(np.mean(audio**2)))
    else:
        frames = audio[: n * frame].reshape(n, frame)
        e = np.sqrt(np.mean(frames**2, axis=1))
        loud = e[e >= np.median(e)]
        rms = float(np.sqrt(np.mean(loud**2))) if loud.size else 0.0
    if rms < 10 ** (-60 / 20):
        return audio
    gain = 10 ** (target_dbfs / 20) / rms
    peak = float(np.max(np.abs(audio))) * gain
    if peak > peak_limit:
        gain *= peak_limit / peak
    return (audio * gain).astype(np.float32)
