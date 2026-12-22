"""Hold-to-talk hotkey logic, independent of any keyboard library (so it can be tested).

A hotkey is written like ``ctrl+alt``, ``ctrl_r``, ``ctrl+shift`` or ``f9``.
Generic names match either side (``ctrl`` matches left and right Ctrl);
``ctrl_r`` / ``alt_r`` / ``shift_r`` match one side only.
"""

from __future__ import annotations

import time
from collections.abc import Callable

_ALIASES = {
    "control": "ctrl", "option": "alt", "win": "cmd", "windows": "cmd", "super": "cmd",
    "meta": "cmd", "command": "cmd", "rctrl": "ctrl_r", "ralt": "alt_r", "rshift": "shift_r",
}
_GENERIC = {
    "ctrl": {"ctrl", "ctrl_l", "ctrl_r"},
    "alt": {"alt", "alt_l", "alt_r", "alt_gr"},
    "shift": {"shift", "shift_l", "shift_r"},
    "cmd": {"cmd", "cmd_l", "cmd_r"},
}


def parse_hotkey(spec: str) -> list[set[str]]:
    """'ctrl+alt' -> [{'ctrl','ctrl_l','ctrl_r'}, {'alt',...}]: one set of key names per part."""
    parts = []
    for raw in spec.lower().replace(" ", "").split("+"):
        if not raw:
            continue
        name = _ALIASES.get(raw, raw)
        parts.append(set(_GENERIC.get(name, {name})))
    if not parts:
        raise ValueError(f"Empty hotkey: {spec!r}")
    return parts


class HoldDetector:
    """Turns key presses/releases into start / stop / cancel events.

    * start: every part of the hotkey is held.
    * stop: a hotkey key is released after recording at least ``min_hold`` s.
    * cancel: another key was pressed while holding (the user was typing a
      shortcut such as Ctrl+Alt+T), or the hold was too short to be speech.
    """

    def __init__(
        self,
        spec: str,
        on_start: Callable[[], None],
        on_stop: Callable[[], None],
        on_cancel: Callable[[], None],
        min_hold: float = 0.3,
        on_tap: Callable[[], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.parts = parse_hotkey(spec)
        self.keys = set().union(*self.parts)
        self.on_start, self.on_stop, self.on_cancel = on_start, on_stop, on_cancel
        self.min_hold, self.clock = min_hold, clock
        self.on_tap = on_tap  # a quick press and release with nothing else typed
        self.down: set[str] = set()
        self.active = False
        self.spoiled = False  # another key was pressed during this hold
        self.t0 = 0.0

    def _complete(self) -> bool:
        return all(part & self.down for part in self.parts)

    def press(self, name: str) -> None:
        if name in self.down:
            return  # key repeat
        self.down.add(name)
        if name not in self.keys:
            if self.active:
                self.active = False
                self.on_cancel()
            self.spoiled = bool(self.down & self.keys)
            return
        if not self.active and not self.spoiled and self._complete():
            self.active, self.t0 = True, self.clock()
            self.on_start()

    def release(self, name: str) -> None:
        self.down.discard(name)
        if not (self.down & self.keys):
            self.spoiled = False
        if self.active and name in self.keys:
            self.active = False
            if self.clock() - self.t0 < self.min_hold:
                (self.on_tap or self.on_cancel)()
            else:
                self.on_stop()
