"""A small always-on-top microphone bubble for the desktop.

Click it to start dictating, click again to stop. Drag it anywhere.
Right-click for a menu (quit). On Windows the bubble never takes keyboard
focus, so the text goes to the app you were typing in.

Colours: grey = ready, red (pulsing with your voice) = listening,
amber = transcribing, dark red = error. Built on tkinter (part of Python).
"""

from __future__ import annotations

import sys
import tkinter as tk

SIZE = 56
KEY = "#010203"  # transparent colour key around the circle
COLORS = {"loading": "#6b7280", "idle": "#3f3f46", "recording": "#e5484d", "working": "#f5a524", "error": "#7f1d1d"}


def _no_activate(win: tk.Tk) -> None:
    """Windows: let clicks reach the bubble without stealing focus from the target app."""
    if sys.platform != "win32":
        return
    import ctypes

    GWL_EXSTYLE, WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW, WS_EX_TOPMOST = -20, 0x08000000, 0x00000080, 0x00000008
    user32 = ctypes.windll.user32
    hwnd = user32.GetParent(win.winfo_id()) or win.winfo_id()
    style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST)


class Bubble:
    """The floating button. Call ``run()`` on the main thread."""

    def __init__(self, dictator, hotkey: str = "") -> None:
        self.d = dictator
        self.hotkey = hotkey
        self.root = tk.Tk()
        self.root.title("VoiceVault dictation")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        if sys.platform == "win32":
            self.root.config(bg=KEY)
            self.root.attributes("-transparentcolor", KEY)
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        self.root.geometry(f"{SIZE}x{SIZE}+{sw - SIZE - 24}+{sh // 2}")
        self.c = tk.Canvas(self.root, width=SIZE, height=SIZE, bg=KEY if sys.platform == "win32" else "#18181b",
                           highlightthickness=0)
        self.c.pack()
        self.ring = self.c.create_oval(2, 2, SIZE - 2, SIZE - 2, fill="", outline="", width=3)
        self.disc = self.c.create_oval(8, 8, SIZE - 8, SIZE - 8, fill=COLORS["loading"], outline="")
        # microphone glyph
        m = SIZE // 2
        self.c.create_rectangle(m - 5, m - 12, m + 5, m + 4, fill="white", outline="white")
        self.c.create_oval(m - 5, m - 16, m + 5, m - 8, fill="white", outline="white")
        self.c.create_oval(m - 5, m, m + 5, m + 8, fill="white", outline="white")
        self.c.create_arc(m - 10, m - 8, m + 10, m + 10, start=200, extent=140, style="arc", outline="white", width=2)
        self.c.create_line(m, m + 10, m, m + 15, fill="white", width=2)
        self.tip = None
        self._drag = None
        self._moved = False
        self.c.bind("<ButtonPress-1>", self._press)
        self.c.bind("<B1-Motion>", self._motion)
        self.c.bind("<ButtonRelease-1>", self._release)
        self.c.bind("<Button-3>", self._menu)
        self.c.bind("<Enter>", lambda e: self._show_tip())
        self.c.bind("<Leave>", lambda e: self._hide_tip())
        self.menu = tk.Menu(self.root, tearoff=0)
        self.menu.add_command(label=f"Hold {hotkey} to dictate" if hotkey else "Click to dictate", state="disabled")
        self.menu.add_separator()
        self.menu.add_command(label="Quit VoiceVault dictation", command=self.root.destroy)
        self.root.after(50, lambda: _no_activate(self.root))
        self.root.after(80, self._tick)

    # ---------- interaction ----------

    def _press(self, e) -> None:
        self._drag = (e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y())
        self._moved = False

    def _motion(self, e) -> None:
        if self._drag:
            x, y = e.x_root - self._drag[0], e.y_root - self._drag[1]
            if abs(x - self.root.winfo_x()) + abs(y - self.root.winfo_y()) > 3:
                self._moved = True
            self.root.geometry(f"+{x}+{y}")

    def _release(self, e) -> None:
        if not self._moved:
            self.d.toggle()
        self._drag = None

    def _menu(self, e) -> None:
        self.menu.tk_popup(e.x_root, e.y_root)

    def _show_tip(self) -> None:
        self._hide_tip()
        msg = self.d.message or self.d.state
        if self.hotkey and self.d.state == "idle":
            msg = f"{msg} · click or hold {self.hotkey}"
        self.tip = tk.Toplevel(self.root)
        self.tip.overrideredirect(True)
        self.tip.attributes("-topmost", True)
        tk.Label(self.tip, text=msg, bg="#18181b", fg="#e4e4e7", padx=8, pady=4, font=("Segoe UI", 9)).pack()
        self.tip.update_idletasks()
        x = self.root.winfo_x() - self.tip.winfo_width() - 6
        self.tip.geometry(f"+{max(0, x)}+{self.root.winfo_y() + SIZE // 2 - 12}")

    def _hide_tip(self) -> None:
        if self.tip is not None:
            self.tip.destroy()
            self.tip = None

    # ---------- drawing ----------

    def _tick(self) -> None:
        st = self.d.state
        self.c.itemconfig(self.disc, fill=COLORS.get(st, COLORS["idle"]))
        if st == "recording":
            lv = self.d.recorder.level
            pad = 6 - int(lv * 5)
            self.c.coords(self.ring, pad, pad, SIZE - pad, SIZE - pad)
            self.c.itemconfig(self.ring, outline="#ff9a9d")
        else:
            self.c.itemconfig(self.ring, outline="")
        self.root.after(60, self._tick)

    def run(self) -> None:
        self.root.mainloop()
