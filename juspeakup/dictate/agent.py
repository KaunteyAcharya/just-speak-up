"""The dictation agent: microphone, hotkey listener, transcription worker and typing.

Runs in the background (``juspeakup dictate``). Hold the hotkey or click the
floating bubble, speak, release: the text appears where the cursor is.
"""

from __future__ import annotations

import logging
import queue
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np

from juspeakup import learn, problems
from juspeakup.audio.io import SAMPLE_RATE
from juspeakup.dictate import extras
from juspeakup.dictate.cleanup import clean
from juspeakup.engines import english_only

log = logging.getLogger("juspeakup.dictate")
current: Dictator | None = None  # the one on screen, for problem reports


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


def _press_combo(key_char: str) -> None:
    from pynput.keyboard import Controller, Key

    kb = Controller()
    mod = Key.cmd if sys.platform == "darwin" else Key.ctrl
    with kb.pressed(mod):
        kb.press(key_char)
        kb.release(key_char)


def grab_selection(timeout: float = 0.5) -> str:
    """Text currently selected in the focused app ('' if none), via a Ctrl+C round trip.
    The clipboard is restored afterwards."""
    import pyperclip

    try:
        old = pyperclip.paste()
    except Exception:  # noqa: BLE001
        old = None
    sentinel = f"__juspeakup_{time.monotonic_ns()}__"
    try:
        pyperclip.copy(sentinel)
        _press_combo("c")
        t_end = time.monotonic() + timeout
        got = sentinel
        while time.monotonic() < t_end:
            time.sleep(0.03)
            got = pyperclip.paste()
            if got != sentinel:
                break
        return "" if got == sentinel else got
    finally:
        if old is not None:
            try:
                pyperclip.copy(old)
            except Exception:  # noqa: BLE001
                pass


def press_backspace(n: int) -> None:
    from pynput.keyboard import Controller, Key

    kb = Controller()
    for _ in range(n):
        kb.press(Key.backspace)
        kb.release(Key.backspace)
        time.sleep(0.002)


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
    on_menu: Callable[[str], None] | None = None  # shows the rewrite menu for the selected text
    rewrote: tuple | None = None  # (original, rewrite, when) for Undo
    keys_held: Callable[[], bool] = lambda: False
    live: bool = True  # transcribe while you speak, for the preview
    whisper: bool = False  # boost quiet speech
    styles: dict[str, str] = field(default_factory=dict)  # per-app style overrides
    app_probe: Callable[[], tuple[str, str]] = extras.foreground_app
    partial: str = ""  # live words so far
    history: deque = field(default_factory=lambda: deque(maxlen=10))  # last typed texts, newest first
    asker: object | None = None  # askju.Asker: answers questions out loud
    ask_next: bool = False  # the next utterance is a question (menu: "Ask Ju a question")
    mode: str = "type"  # "type": type what you say; "talk": every utterance is a question for Ju
    on_mode: Callable[[str], None] | None = None  # saves the mode

    def __post_init__(self) -> None:
        global current
        current = self
        self.engine = None
        self._jobs: queue.Queue = queue.Queue()
        self._lock = threading.Lock()
        self._engine_lock = threading.Lock()
        self._style = "normal"
        self._last_typed = ""
        self._last_typed_at = 0.0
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
            problems.note("speech model", e)
            self._set("error", f"Could not load the speech model: {e}")

    # ---------- controls (called from the hotkey thread or the UI) ----------

    def start(self) -> None:
        if self.state == "speaking" and self.asker is not None:
            self.asker.stop()  # talking over Ju interrupts it
            t_end = time.monotonic() + 1
            while self.state == "speaking" and time.monotonic() < t_end:
                time.sleep(0.02)
        with self._lock:
            if self.state == "working" and self.asker is not None and self.mode == "talk":
                self._set("working", "Still thinking... one moment")  # a second press shows Ju is busy, not stuck
                return
            if self.state not in ("idle", "loading") or self.recorder._stream is not None:
                return
            if self.asker is not None and (self.mode == "talk" or self.ask_next):
                self.asker.warm()
            try:
                self.recorder.start()
            except Exception as e:  # noqa: BLE001
                problems.note("microphone", e)
                self._set("error", f"Microphone error: {e}")
                return
            wake = getattr(self.engine, "wake_soon", None)
            if wake:
                wake()  # the model may be resting: load it while you speak
            try:
                self._style = extras.style_for(*self.app_probe(), self.styles)
            except Exception:  # noqa: BLE001
                self._style = "normal"
            self.partial = ""
            self._set("recording", "Listening...")
            if self.live:
                threading.Thread(target=self._live_loop, daemon=True).start()

    def _live_loop(self) -> None:
        """While recording, re-transcribe the last few seconds about once a second."""
        while self.state == "recording":
            time.sleep(0.9)
            frames = list(self.recorder.frames)
            if self.engine is None or self.state != "recording" or not frames:
                continue
            audio = np.concatenate(frames)[-SAMPLE_RATE * 20 :]
            if audio.size < SAMPLE_RATE * 0.6:
                continue
            if self.whisper:
                audio = extras.boost_quiet(audio)
            if not self._engine_lock.acquire(blocking=False):
                continue
            try:
                text = self.engine.transcribe(audio).text
            except Exception:  # noqa: BLE001 - the preview is best effort
                text = ""
            finally:
                self._engine_lock.release()
            if self.state == "recording" and text:
                self.partial = text  # the bubble polls this

    def stop(self) -> None:
        with self._lock:
            if self.recorder._stream is None:
                return
            audio = self.recorder.stop()
            self.partial = ""
            self._set("working", "Transcribing...")
            self._jobs.put(audio)

    def cancel(self) -> None:
        with self._lock:
            if self.recorder._stream is not None:
                self.recorder.stop()
            self.partial = ""
            if self.state == "recording":
                self._set("idle" if self.engine else "loading", "Cancelled")

    # ---------- rewrite menu ----------

    def tap(self) -> None:
        """A quick tap of the hotkey: if text is selected, offer the rewrite menu."""
        self.cancel()
        if self.mode == "talk" or self.state not in ("idle", "loading") or self.on_menu is None:
            return

        try:  # Ctrl+C would stop a program in a terminal: no menu there
            if extras.style_for(*self.app_probe(), self.styles) == "code" and "code" not in self.app_probe()[0].lower():
                return
        except Exception:  # noqa: BLE001
            pass

        def look():
            self._wait_keys_released()
            sel = grab_selection()
            if sel.strip():
                self.on_menu(sel)

        threading.Thread(target=look, daemon=True).start()

    def apply_rewrite(self, selection: str, choice: str) -> None:
        """Replace the selection with one rewrite from the menu (runs in its own thread)."""
        def go():
            instruction = extras.REWRITES.get(choice, choice)
            if instruction is None:
                new = extras.bulletize(selection)
            elif self.llm is None:
                self._set("idle", "Switch on Ju's AI in JuSpeakUp to rewrite text")
                return
            else:
                self._set("working", "Rewriting...")
                try:
                    new = extras.rewrite(selection, instruction, self.llm)
                except Exception as e:  # noqa: BLE001
                    problems.note("rewrite", e)
                    new = ""
            if not new:
                self._set("idle", "Couldn't rewrite that. Your text is unchanged.")
                return
            self._type(new)
            self.history.appendleft(new)
            self.rewrote = (selection, new, time.monotonic())
            self._set("idle", f"Rewrote: {choice}")

        threading.Thread(target=go, daemon=True).start()

    def undo_rewrite(self) -> None:
        """Put the original text back after a rewrite."""
        if not self.rewrote or time.monotonic() - self.rewrote[2] > 300:
            return
        old, new, _ = self.rewrote
        self.rewrote = None
        press_backspace(len(new.replace("\r\n", "\n")))
        self._type(old)
        self._set("idle", "Back to your original")

    def set_mode(self, mode: str) -> None:
        self.mode = "talk" if mode == "talk" and self.asker is not None else "type"
        if self.state == "speaking" and self.asker is not None:
            self.asker.stop()
        if self.on_mode:
            try:
                self.on_mode(self.mode)
            except Exception:  # noqa: BLE001
                pass
        self._set(self.state, "Talk mode: ask me anything" if self.mode == "talk" else "Typing mode")

    def toggle(self) -> None:
        if self.state == "speaking" and self.asker is not None:
            self.asker.stop()
            return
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
                problems.note("dictation", e)
                self._set("error", f"Dictation failed: {e}")
                time.sleep(2)
                self._set("idle" if self.engine else "error", "Ready")

    def _type(self, text: str) -> None:
        app, title = self.app_probe()
        log.info("typing %d chars into %s (%s) by %s", len(text), app or "?", title[:60], self.method)
        (self.output or (lambda t: paste_text(t, self.method)))(text)
        self._last_typed, self._last_typed_at = text, time.monotonic()

    def _wait_keys_released(self) -> None:
        # Pasting while Alt is still down would send Ctrl+Alt+V instead of Ctrl+V.
        t_end = time.monotonic() + 3
        while self.keys_held() and time.monotonic() < t_end:
            time.sleep(0.02)

    def undo_last(self) -> bool:
        """Erase the last dictation with Backspace (only right after it was typed)."""
        if not self._last_typed or time.monotonic() - self._last_typed_at > 300:
            return False
        press_backspace(len(self._last_typed))
        self._last_typed = ""
        return True

    def paste_again(self, text: str) -> None:
        self._type(text)

    def process(self, audio: np.ndarray) -> str:
        """Transcribe, clean up, type and (optionally) save one utterance."""
        while self.engine is None:
            if self.state == "error":
                raise RuntimeError(self.message)
            time.sleep(0.1)
        if audio.size < SAMPLE_RATE * 0.3:
            return ""
        heard = extras.boost_quiet(audio) if self.whisper else audio
        with self._engine_lock:
            tr = self.engine.transcribe(heard)
        raw = tr.text.strip()
        if not raw:
            return ""
        if self.asker is not None:
            from juspeakup.dictate.askju import question_from

            if self.mode == "talk" or self.ask_next:
                self.ask_next = False
                return self.asker.ask(question_from(raw) or raw, self._set)
        self._wait_keys_released()

        # "Make this shorter" with text selected: rewrite the selection with the local AI.
        if self.llm is not None and extras.looks_like_instruction(raw):
            selection = grab_selection()
            if selection.strip():
                self._set("working", "Rewriting...")
                try:
                    new = extras.rewrite(selection, raw, self.llm)
                except Exception:  # noqa: BLE001
                    new = ""
                if new:
                    self._type(new)
                    self.history.appendleft(new)
                    self.last_text = new
                    return f"Rewrote: {raw}"

        text = clean(raw, self.cleanup, self.llm, english=english_only(tr))
        fin = extras.finish(text, style=self._style)
        if fin.action == "undo":
            return "Deleted the last dictation" if self.undo_last() else "Nothing to delete"
        if not fin.text:
            return ""
        typed = fin.text if fin.text.endswith("\n") or self._style == "code" else fin.text + " "
        self.last_text = fin.text
        self._type(typed)
        self.history.appendleft(fin.text)
        if self.save is not None and fin.action != "snippet":
            try:
                learn.apply_to(tr)
                self.save(tr, audio)
            except Exception as e:  # noqa: BLE001 - typing worked; saving is a bonus
                problems.note("saving a dictation", e)
        return fin.text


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

    from juspeakup.dictate.hotkey import HoldDetector

    det = HoldDetector(spec, dictator.start, dictator.stop, dictator.cancel, on_tap=dictator.tap)
    dictator.keys_held = lambda: bool(det.down & det.keys)
    listener = keyboard.Listener(on_press=lambda k: det.press(key_name(k)), on_release=lambda k: det.release(key_name(k)))
    listener.daemon = True
    listener.start()
    return listener


_LOCK_PORT = 47651
_lock_sock = None


def claim_ju() -> bool:
    """Make this the only Ju on the computer (False if another one is already running).

    Holds a localhost port for the life of the process; the OS frees it when the process ends,
    even after a crash, so a stale lock can never block Ju.
    """
    global _lock_sock
    import socket

    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if sys.platform == "win32":
        s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
        s.bind(("127.0.0.1", _LOCK_PORT))
        s.listen(1)
    except OSError:
        s.close()
        return False
    _lock_sock = s
    return True
