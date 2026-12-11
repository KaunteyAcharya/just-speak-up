"""Microphone recording with a live level meter. Stops on Enter (or Ctrl+C)."""

from __future__ import annotations

import queue
import sys
import threading
import time

import numpy as np

from voicevault.audio.io import SAMPLE_RATE


def _meter(level_db: float, width: int = 30) -> str:
    filled = int(max(0.0, min(1.0, (level_db + 60) / 60)) * width)
    return "█" * filled + "·" * (width - filled)


def record(device: int | str | None = None, max_seconds: float | None = None, console=None) -> np.ndarray:
    """Record mono 16 kHz audio until Enter is pressed, Ctrl+C, or `max_seconds`."""
    import sounddevice as sd
    from rich.live import Live
    from rich.text import Text

    blocks: queue.Queue[np.ndarray] = queue.Queue()
    stop = threading.Event()
    level = [-90.0]

    def callback(indata, frames, t, status):  # runs on the audio thread
        mono = indata[:, 0].copy()
        blocks.put(mono)
        rms = float(np.sqrt(np.mean(mono**2)) + 1e-9)
        level[0] = 20 * np.log10(rms)

    def wait_enter():
        try:
            sys.stdin.readline()
        except Exception:
            pass
        stop.set()

    threading.Thread(target=wait_enter, daemon=True).start()
    chunks: list[np.ndarray] = []
    t0 = time.monotonic()
    try:
        with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32", device=device, callback=callback):
            with Live(console=console, refresh_per_second=12, transient=True) as live:
                while not stop.is_set():
                    elapsed = time.monotonic() - t0
                    if max_seconds and elapsed >= max_seconds:
                        break
                    while not blocks.empty():
                        chunks.append(blocks.get())
                    m, s = divmod(int(elapsed), 60)
                    live.update(Text.from_markup(
                        f"[red]● REC[/red] {m:02}:{s:02}  {_meter(level[0])}  "
                        "[dim]press Enter to stop[/dim]"
                    ))
                    time.sleep(0.08)
    except KeyboardInterrupt:
        pass
    while not blocks.empty():
        chunks.append(blocks.get())
    return np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)
