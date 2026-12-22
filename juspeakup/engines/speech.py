"""One speech model shared by the page and by dictation.

It rests after a quiet spell (its memory goes back to the computer) and wakes when you start
to speak. It can also be swapped for another model while the app runs: the language switch.
"""

from __future__ import annotations

import gc
import threading
import time
from collections.abc import Callable

REST_AFTER = 15 * 60  # seconds without speech


class SpeechModel:
    """Behaves like an engine (``name``, ``transcribe``), loading the real one when needed."""

    def __init__(self, loader: Callable[[], object], rest_after: float = REST_AFTER) -> None:
        self._loader = loader
        self.rest_after = rest_after
        self._engine = None
        self._busy = 0
        self._used = time.monotonic()
        self._load_lock = threading.Lock()  # one load at a time
        self._lock = threading.Lock()       # the fields above
        self._timer: threading.Timer | None = None
        self.name = "engine"

    @property
    def resting(self) -> bool:
        return self._engine is None

    def wake(self) -> SpeechModel:
        """Load the model now if it is resting."""
        self._done(self._take())
        return self

    def wake_soon(self) -> None:
        """Start loading in the background (called when a recording starts)."""
        if self.resting:
            threading.Thread(target=self._quiet_wake, daemon=True).start()

    def _quiet_wake(self) -> None:
        try:
            self.wake()
        except Exception:  # noqa: BLE001 - transcribe() will raise the same error where it can be shown
            pass

    def swap(self, loader: Callable[[], object]) -> None:
        """Use another model from now on. Work already under way finishes on the old one.

        If the new model can't load, the old one stays and the error is raised.
        """
        with self._load_lock:
            new = loader()
            with self._lock:
                self._loader, self._engine, self.name = loader, new, new.name
                self._used = time.monotonic()
        gc.collect()
        self._schedule()

    def transcribe(self, audio, **kw):
        engine = self._take()
        try:
            return engine.transcribe(audio, **kw)
        finally:
            self._done(engine)

    # ---------- internals ----------

    def _take(self):
        """The loaded engine, marked busy so it can't go to rest meanwhile."""
        with self._load_lock:
            with self._lock:
                if self._engine is not None:
                    self._busy += 1
                    return self._engine
            engine = self._loader()
            with self._lock:
                self._engine, self.name = engine, engine.name
                self._busy += 1
                return engine

    def _done(self, _engine) -> None:
        with self._lock:
            self._busy -= 1
            self._used = time.monotonic()
        self._schedule()

    def _schedule(self, wait: float | None = None) -> None:
        if not self.rest_after:
            return
        with self._lock:
            if self._timer is not None and wait is None:
                return  # the running timer looks at the last use when it fires
            self._timer = threading.Timer(wait or self.rest_after, self._maybe_rest)
            self._timer.daemon = True
            self._timer.start()

    def _maybe_rest(self) -> None:
        with self._lock:
            left = self.rest_after - (time.monotonic() - self._used)
            if not self._busy and left <= 0.01:
                self._engine = None
                self._timer = None
                left = 0
            elif self._busy:
                left = self.rest_after
        if left:
            self._schedule(max(left, 0.05))
        else:
            gc.collect()
