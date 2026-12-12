"""The dictation agent: microphone, hotkey listener, transcription worker and typing.

Runs in the background (``voicevault dictate``). Hold the hotkey or click the
floating bubble, speak, release: the text appears where the cursor is.
"""

from __future__ import annotations

import queue
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np

from voicevault.audio.io import SAMPLE_RATE
from voicevault.dictate.cleanup import clean


class Recorder:
    """Microphone capture that is only open while recording (so the OS mic light means 'listening')."""

    def __init__(self, device=None) -> None:
        self.device = device
        self.frames: list[np.ndarray] = []
        self.level = 0.0  # 0..1 for the bubble
        self._stream = None

    def start(self) -> None:
        import sounddevice as sd

        self.frames = []

        def cb(indata, n, t, status):
            x = indata[:, 0].copy()
            self.frames.append(x)
            rms = float(np.sqrt(np.mean(x**2)) + 1e-9)
            self.level = min(1.0, max(0.0, (20 * np.log10(rms) + 60) / 50))

        self._stream = sd.InputStream(
            samplerate=SAMPLE_RATE, channels=1, dtype="float32", device=self.device, callback=cb, blocksize=800
        )
        self._stream.start()

    def stop(self) -> np.ndarray:
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None
        self.level = 0.0
        return np.concatenate(self.frames) if self.frames else np.zeros(0, np.float32)


def paste_text(text: str, method: str = "paste") -> None:
    """Type `text` into the focused app.

    ``paste`` puts it on the clipboard, presses Ctrl+V (Cmd+V on macOS) and then
    restores what was on the clipboard before. It is instant and handles any
    language. ``type`` sends key strokes one by one, for apps that block paste.
    """
    from pynput.keyboard import Controller, Key

    kb = Controller()
    if method == "type":
        kb.type(text)
        return
    import pyperclip

    try:
        old = pyperclip.paste()
    except Exception:  # noqa: BLE001 - clipboard may hold an image or be locked
        old = None
    pyperclip.copy(text)
    time.sleep(0.03)
    mod = Key.cmd if sys.platform == "darwin" else Key.ctrl
    with kb.pressed(mod):
        kb.press("v")
        kb.release("v")
    if old is not None:
        time.sleep(0.25)  # let the target app read the clipboard first
        try:
            pyperclip.copy(old)
        except Exception:  # noqa: BLE001
            pass


@dataclass
class Dictator:
    """Ties recording, transcription, cleanup and output together.

    ``state`` is one of: loading, idle, recording, working, error. UIs
    (the bubble) read it with ``state`` and ``recorder.level``.
    """

    engine_loader: Callable[[], object]
    cleanup: str = "basic"
    method: str = "paste"
    save: Callable[[object, np.ndarray], None] | None = None
    llm: object | None = None
    output: Callable[[str], None] | None = None
    recorder: Recorder = field(default_factory=Recorder)
    state: str = "loading"
    message: str = "Loading speech model..."
    last_text: str = ""
    listeners: list[Callable[[], None]] = field(default_factory=list)
    keys_held: Callable[[], bool] = lambda: False

    def __post_init__(self) -> None:
        self.engine = None
        self._jobs: queue.Queue = queue.Queue()
        self._lock = threading.Lock()
        threading.Thread(target=self._load, daemon=True).start()
        threading.Thread(target=self._worker, daemon=True).start()

    def _set(self, state: str, message: str = "") -> None:
        self.state, self.message = state, message
        for f in self.listeners:
            try:
                f()
            except Exception:  # noqa: BLE001 - a UI callback must not kill the agent
                pass

    def _load(self) -> None:
        try:
            self.engine = self.engine_loader()
            self._set("idle", "Ready")
        except Exception as e:  # noqa: BLE001
            self._set("error", f"Could not load the speech model: {e}")

    # ---------- controls (called from the hotkey thread or the UI) ----------

    def start(self) -> None:
        with self._lock:
            if self.state not in ("idle", "loading") or self.recorder._stream is not None:
                return
            try:
                self.recorder.start()
            except Exception as e:  # noqa: BLE001
                self._set("error", f"Microphone error: {e}")
                return
            self._set("recording", "Listening...")

    def stop(self) -> None:
        with self._lock:
            if self.recorder._stream is None:
                return
            audio = self.recorder.stop()
            self._set("working", "Transcribing...")
            self._jobs.put(audio)

    def cancel(self) -> None:
        with self._lock:
            if self.recorder._stream is not None:
                self.recorder.stop()
            if self.state == "recording":
                self._set("idle" if self.engine else "loading", "Cancelled")

    def toggle(self) -> None:
        if self.state == "recording":
            self.stop()
        else:
            self.start()

    # ---------- worker ----------

    def _worker(self) -> None:
        while True:
            audio = self._jobs.get()
            try:
                text = self.process(audio)
                self._set("idle", text[:60] or "(no speech heard)")
            except Exception as e:  # noqa: BLE001
                self._set("error", f"Dictation failed: {e}")
                time.sleep(2)
                self._set("idle" if self.engine else "error", "Ready")

    def process(self, audio: np.ndarray) -> str:
        """Transcribe, clean up, type and (optionally) save one utterance."""
        while self.engine is None:
            if self.state == "error":
                raise RuntimeError(self.message)
            time.sleep(0.1)
        if audio.size < SAMPLE_RATE * 0.3:
            return ""
        tr = self.engine.transcribe(audio)
        text = clean(tr.text, self.cleanup, self.llm)
        if not text:
            return ""
        self.last_text = text
        # Wait until the hotkey is fully released: pasting while Alt is still
        # down would send Ctrl+Alt+V instead of Ctrl+V.
        t_end = time.monotonic() + 3
        while self.keys_held() and time.monotonic() < t_end:
            time.sleep(0.02)
        (self.output or (lambda t: paste_text(t, self.method)))(text + " ")
        if self.save is not None:
            try:
                self.save(tr, audio)
            except Exception:  # noqa: BLE001 - typing worked; saving is a bonus
                pass
        return text


def key_name(key) -> str:
    """pynput key -> name used by HoldDetector ('ctrl_l', 'alt_gr', 'a', 'f9', ...)."""
    name = getattr(key, "name", None)
    if name:
        return name
    ch = getattr(key, "char", None)
    if ch:
        return ch.lower()
    vk = getattr(key, "vk", None)
    return f"vk{vk}" if vk is not None else str(key)


def listen_hotkey(spec: str, dictator: Dictator):
    """Start a global keyboard listener for hold-to-talk. Returns the listener (call .stop())."""
    from pynput import keyboard

    from voicevault.dictate.hotkey import HoldDetector

    det = HoldDetector(spec, dictator.start, dictator.stop, dictator.cancel)
    dictator.keys_held = lambda: bool(det.down & det.keys)
    listener = keyboard.Listener(on_press=lambda k: det.press(key_name(k)), on_release=lambda k: det.release(key_name(k)))
    listener.daemon = True
    listener.start()
    return listener
