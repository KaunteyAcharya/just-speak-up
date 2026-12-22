"""Ju, the floating dictation mascot for the desktop.

Click Ju to start dictating, click again to stop. Drag it anywhere.
Right-click for a menu (quit). On Windows the window never takes keyboard
focus, so the text goes to the app you were typing in.

Ju is drawn with Pillow (4x supersampled, flat colours) and animated about
30 times a second: it bobs and blinks when ready, turns red and moves its
mouth with your voice while listening, turns amber with darting eyes while
transcribing, and sleeps while the speech model loads.
"""

from __future__ import annotations

import math
import sys
import time
import tkinter as tk

from PIL import Image, ImageDraw, ImageTk

WIN = 92  # window size in pixels
SS = 4  # supersampling factor
KEY = "#010203"  # transparent colour key on Windows
INK = (42, 22, 56)
MOUTH = (107, 24, 56)
LEAF = (91, 197, 138)
CHEEK = (255, 143, 177)
BODY = {
    "loading": (214, 196, 210),
    "idle": (255, 122, 138),
    "recording": (255, 77, 109),
    "working": (255, 178, 62),
    "speaking": (255, 122, 138),
    "error": (150, 120, 140),
}
TALK_BODY = (150, 128, 255)  # Talk mode: lavender Ju
# Ju's personalities (chosen in the page's Appearance panel); they colour Ju at rest.
PERSONALITIES = {
    "volt": (198, 244, 50), "ember": (255, 176, 58), "tide": (62, 230, 212),
    "bloom": (255, 111, 174), "nova": (169, 139, 255), "flare": (255, 107, 74),
}


def set_personality(name: str) -> None:
    """Recolour the floating Ju; takes effect on its next frame."""
    c = PERSONALITIES.get(name)
    if c:
        BODY["idle"] = BODY["speaking"] = c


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


def draw_ju(state: str, level: float, t: float, size: int = WIN, talk: bool = False) -> Image.Image:
    """One animation frame of Ju as an RGBA image (`t` = seconds, `level` 0..1)."""
    n = size * SS
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    k = n / 150  # Ju is designed on a 120-unit grid inside a 150-unit frame (room for ripples)
    ox = 15

    def P(x, y):
        return (ox + x) * k, (oy + y) * k

    def ell(cx, cy, rx, ry, fill, width=0, outline=None):
        (x0, y0), (x1, y1) = P(cx - rx, cy - ry), P(cx + rx, cy + ry)
        d.ellipse((x0, y0, x1, y1), fill=fill, outline=outline, width=int(width * k) if width else 0)

    # motion
    if state == "recording":
        oy = 18 + math.sin(t * 14) * 1.5
    elif state == "working":
        oy = 18 + math.sin(t * 6) * 3
    elif state in ("loading", "sleeping"):
        oy = 20 + math.sin(t * 1.2) * 1.2
    elif state == "happy":
        oy = 18 - abs(math.sin(t * 9)) * 9
    elif state == "error":
        oy = 18
    else:
        oy = 18 + math.sin(t * 2) * 2.5

    # ripples while listening
    if state == "recording":
        for phase in (0.0, 0.5):
            p = (t * 0.8 + phase) % 1.0
            r = 52 + p * 20
            a = int(200 * (1 - p))
            ell(60, 66, r, r, None, width=2.5, outline=(255, 77, 109, a))

    # leaf sprout
    d.line([P(62, 16), P(67, 8), P(76, 6)], fill=LEAF, width=int(4.5 * k), joint="curve")
    ell(76, 8, 7, 4, LEAF)

    # body (squash a little with the voice)
    sq = level * 4 if state == "recording" else 0
    body = TALK_BODY if talk and state in ("idle", "speaking", "happy", "sleeping") else BODY.get(state, BODY["idle"])
    ell(60, 66 + sq / 2, 52 + sq / 2, 50 - sq / 2, body, width=3, outline=INK)
    ell(40, 38, 12, 6, (255, 255, 255, 90))

    # cheeks
    ell(30, 80, 8, 5, CHEEK + (150,))
    ell(90, 80, 8, 5, CHEEK + (150,))

    # eyes
    blink = (t % 4.3) < 0.13 and state in ("idle", "working")
    dx = math.sin(t * 5) * 3 if state == "working" else 0
    for ex in (43, 77):
        if state == "happy":  # ^ ^
            x0, y0 = P(ex - 8, 58)
            x1, y1 = P(ex + 8, 74)
            d.arc((x0, y0, x1, y1), 200, 340, fill=INK, width=int(4 * k))
        elif state == "error" and ex == 43:  # x
            d.line([P(ex - 6, 58), P(ex + 6, 70)], fill=INK, width=int(4 * k))
            d.line([P(ex + 6, 58), P(ex - 6, 70)], fill=INK, width=int(4 * k))
        elif state == "error":
            ell(ex, 64, 6, 8, INK)
        elif state in ("loading", "sleeping"):  # closed, peaceful
            x0, y0 = P(ex - 7, 56)
            x1, y1 = P(ex + 7, 68)
            d.arc((x0, y0, x1, y1), 20, 160, fill=INK, width=int(3.5 * k))
        elif blink:  # closed: a little arc
            x0, y0 = P(ex - 7, 60)
            x1, y1 = P(ex + 7, 70)
            d.arc((x0, y0, x1, y1), 200, 340, fill=INK, width=int(3.5 * k))
        else:
            big = 1.12 if state == "recording" else 1.0
            ell(ex + dx, 64, 7.5 * big, 9.5 * big, INK)
            ell(ex + dx + 2.5, 60, 2.8, 2.8, (255, 255, 255))

    # mouth
    if state == "speaking":
        ell(60, 85, 7 - level * 1.5, 2 + level * 9, MOUTH)
    elif state == "recording":
        ell(60, 85, 8 - level * 2, 2.5 + level * 10, MOUTH)
    elif state in ("loading", "sleeping"):
        ell(60, 84, 3, 2, MOUTH)
    elif state == "error":  # wobbly
        d.line([P(48, 86), P(52, 83), P(56, 86), P(60, 83), P(64, 86), P(68, 83), P(72, 86)],
               fill=MOUTH, width=int(3.5 * k), joint="curve")
        d.text(P(100, 8), "?", fill=INK, font_size=int(26 * k))
    elif state == "happy":  # big open smile
        x0, y0 = P(48, 72)
        x1, y1 = P(72, 94)
        d.chord((x0, y0, x1, y1), 0, 180, fill=MOUTH)
    elif state == "working":
        ell(60, 84, 5, 4, MOUTH)
    else:
        x0, y0 = P(51, 74)
        x1, y1 = P(69, 88)
        d.arc((x0, y0, x1, y1), 20, 160, fill=MOUTH, width=int(4 * k))

    # Talk mode badge: a little speech bubble
    if talk:
        ell(103, 22, 15, 11, (255, 255, 255), width=2.5, outline=INK)
        d.polygon([P(94, 30), P(90, 40), P(100, 32)], fill=(255, 255, 255))
        for bx in (96, 103, 110):
            ell(bx, 22, 2.2, 2.2, INK)

    # "z" while sleeping
    if state in ("loading", "sleeping"):
        zt = (t * 0.7) % 1.0
        zx, zy = 100 + zt * 10, 30 - zt * 16
        d.line([P(zx, zy), P(zx + 8, zy), P(zx, zy + 8), P(zx + 8, zy + 8)], fill=INK + (int(255 * (1 - zt)),), width=int(2.5 * k))

    img = img.resize((size, size), Image.LANCZOS)
    return img


def _for_window(img: Image.Image) -> Image.Image:
    """Flatten onto the transparent key colour with a hard alpha edge (no dark fringe)."""
    if sys.platform != "win32":
        bg = Image.new("RGBA", img.size, (24, 24, 27, 255))
        bg.alpha_composite(img)
        return bg.convert("RGB")
    rgb = Image.new("RGB", img.size, (1, 2, 3))
    mask = img.getchannel("A").point(lambda a: 255 if a >= 110 else 0)
    solid = Image.new("RGBA", img.size, (255, 255, 255, 255))
    solid.alpha_composite(img)
    rgb.paste(solid.convert("RGB"), (0, 0), mask)
    return rgb


class Bubble:
    """The floating Ju window. Call ``run()`` on the main thread."""

    def __init__(self, dictator, hotkey: str = "", on_open=None) -> None:
        self.d = dictator
        self.hotkey = hotkey
        self.on_open = on_open  # opens the JuSpeakUp page (desktop app mode)
        self.t0 = time.monotonic()
        self._prev_state, self._state_since, self._happy_until = dictator.state, self.t0, 0.0
        self.root = tk.Tk()
        self.root.title("JuSpeakUp dictation")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        if sys.platform == "win32":
            self.root.config(bg=KEY)
            self.root.attributes("-transparentcolor", KEY)
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        self.root.geometry(f"{WIN}x{WIN}+{sw - WIN - 20}+{sh // 2}")
        self.c = tk.Canvas(self.root, width=WIN, height=WIN, highlightthickness=0, bd=0,
                           bg=KEY if sys.platform == "win32" else "#18181b")
        self.c.pack()
        self.photo = None
        self.item = self.c.create_image(0, 0, anchor="nw")
        self.tip = None
        self._drag = None
        self._moved = False
        self.c.bind("<ButtonPress-1>", self._press)
        self.c.bind("<B1-Motion>", self._motion)
        self.c.bind("<ButtonRelease-1>", self._release)
        self.c.bind("<Double-Button-1>", self._double)
        self._click_job = None
        self._after_double = False  # the release that ends a double-click is not a click
        self.c.bind("<Button-3>", self._menu)
        self.c.bind("<Enter>", lambda e: self._show_tip())
        self.c.bind("<Leave>", lambda e: self._hide_tip())
        self.preview = None  # live words card
        self.preview_label = None
        self.whisper_var = tk.BooleanVar(value=dictator.whisper)
        self.live_var = tk.BooleanVar(value=dictator.live)
        self.menu = None  # rewrite menu window
        self._menu_job = None
        dictator.on_menu = lambda sel: self.root.after(0, lambda: self._show_rewrites(sel))
        self.root.after(50, lambda: _no_activate(self.root))
        self.root.after(30, self._tick)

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
        if self._after_double:
            self._after_double = False
        elif not self._moved and self._click_job is None:
            # wait a moment: a second click makes it a double-click (switch mode) instead
            self._click_job = self.root.after(280, self._single)
        self._drag = None

    def _single(self) -> None:
        self._click_job = None
        self.d.toggle()

    def _double(self, e) -> None:
        self._after_double = True
        if self._click_job is not None:
            self.root.after_cancel(self._click_job)
            self._click_job = None
        if self.d.asker is None:
            return
        self.d.set_mode("type" if self.d.mode == "talk" else "talk")
        self._show_tip()

    def _mode_line(self) -> str:
        key = f"hold {self.hotkey}" if self.hotkey else "click me"
        if self.d.mode == "talk":
            return f"Talk mode: {key} and ask me anything. Double-click for typing mode."
        return f"Typing mode: {key} and I type what you say. Double-click for talk mode."

    def _menu(self, e) -> None:
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label=("Talk mode" if self.d.mode == "talk" else "Typing mode")
                      + (f": hold {self.hotkey}" if self.hotkey else ": click Ju"), state="disabled")
        if self.on_open:
            m.add_command(label="Open JuSpeakUp", command=self.on_open)
        if self.d.asker is not None:
            if self.d.state == "speaking":
                m.add_command(label="Stop talking", command=self.d.asker.stop)
            other = "type" if self.d.mode == "talk" else "talk"
            m.add_command(label=f"Switch to {'typing' if other == 'type' else 'talk'} mode (or double-click Ju)",
                          command=lambda: self.d.set_mode(other))
            if self.d.mode == "type":
                m.add_command(label="Ask Ju one question", command=self._ask)
        m.add_separator()
        m.add_command(label="Undo last dictation", command=lambda: self._later(self.d.undo_last))
        again = tk.Menu(m, tearoff=0)
        for text in list(self.d.history):
            short = text.replace("\n", " ")
            short = short[:48] + "…" if len(short) > 48 else short
            again.add_command(label=short, command=lambda t=text: self._later(lambda: self.d.paste_again(t)))
        if not self.d.history:
            again.add_command(label="(nothing yet)", state="disabled")
        m.add_cascade(label="Paste again", menu=again)
        m.add_separator()
        m.add_checkbutton(label="Show words while I speak", variable=self.live_var,
                          command=lambda: setattr(self.d, "live", self.live_var.get()))
        m.add_checkbutton(label="Whisper mode (quiet speech)", variable=self.whisper_var,
                          command=lambda: setattr(self.d, "whisper", self.whisper_var.get()))
        m.add_separator()
        m.add_command(label="Quit JuSpeakUp" if self.on_open else "Quit JuSpeakUp dictation", command=self.root.destroy)
        m.tk_popup(e.x_root, e.y_root)

    def _ask(self) -> None:
        """Listen for a question: click Ju (or let go of the hotkey) when done."""
        self.d.ask_next = True
        self.d.start()

    def _later(self, fn) -> None:
        """Run after the menu closes and focus is back in the user's app."""
        import threading

        def go():
            time.sleep(0.25)
            fn()

        threading.Thread(target=go, daemon=True).start()

    def _update_preview(self) -> None:
        text = self.d.partial if self.d.state == "recording" else ""
        if self.d.state == "speaking" and self.d.asker is not None:
            text = self.d.asker.answer
        if not text:
            if self.preview is not None:
                self.preview.destroy()
                self.preview = self.preview_label = None
            return
        if self.preview is None:
            self.preview = tk.Toplevel(self.root)
            self.preview.overrideredirect(True)
            self.preview.attributes("-topmost", True)
            self.preview.config(bg="#2a1638")
            self.preview_label = tk.Label(self.preview, bg="#2a1638", fg="#fff1ea", padx=14, pady=10,
                                          justify="left", wraplength=320, font=("Segoe UI", 10))
            self.preview_label.pack()
            self.root.after(30, lambda: self.preview is not None and _no_activate(self.preview))
        if self.d.state == "speaking":
            shown = text if len(text) < 600 else text[:600] + "…"
        else:
            shown = text if len(text) < 240 else "…" + text[-240:]
        self.preview_label.config(text=shown)
        self.preview.update_idletasks()
        w, h = self.preview.winfo_width(), self.preview.winfo_height()
        x = self.root.winfo_x() - w - 8
        if x < 0:
            x = self.root.winfo_x() + WIN + 8
        self.preview.geometry(f"+{x}+{self.root.winfo_y() + WIN // 2 - h // 2}")

    def _show_tip(self) -> None:
        self._hide_tip()
        msg = self._mode_line() if self.d.state == "idle" else (self.d.message or self.d.state)
        self.tip = tk.Toplevel(self.root)
        self.tip.overrideredirect(True)
        self.tip.attributes("-topmost", True)
        if self.d.state == "idle":
            # a coloured mode card: violet = Talk, green = Typing, so it is clear at a glance
            talk = self.d.mode == "talk"
            bg, fg = ("#7c5cff", "#ffffff") if talk else ("#1f9d55", "#ffffff")
            box = tk.Frame(self.tip, bg=bg, padx=16, pady=10)
            box.pack()
            tk.Label(box, text=("💬  TALK MODE" if talk else "⌨  TYPING MODE"), bg=bg, fg=fg,
                     font=("Segoe UI Semibold", 15), anchor="w").pack(fill="x")
            key = f"Hold {self.hotkey}" if self.hotkey else "Click me"
            tk.Label(box, text=(f"{key} and ask me anything. I answer out loud." if talk
                                else f"{key} and I type what you say."),
                     bg=bg, fg=fg, font=("Segoe UI", 11), anchor="w").pack(fill="x", pady=(2, 0))
            tk.Label(box, text="Double-click me to switch to " + ("typing" if talk else "talk") + " mode",
                     bg=bg, fg="#e8e4ff" if talk else "#d6f5e2", font=("Segoe UI", 9), anchor="w").pack(fill="x", pady=(4, 0))
        else:
            tk.Label(self.tip, text=msg, bg="#2a1638", fg="#fff1ea", padx=12, pady=7,
                     font=("Segoe UI Semibold", 11)).pack()
        self.tip.update_idletasks()
        x = self.root.winfo_x() - self.tip.winfo_width() - 6
        self.tip.geometry(f"+{max(0, x)}+{self.root.winfo_y() + WIN // 2 - self.tip.winfo_height() // 2}")

    # ---------- rewrite menu ----------

    def _card(self) -> tk.Toplevel:
        self._close_menu()
        self._hide_tip()
        w = tk.Toplevel(self.root)
        w.overrideredirect(True)
        w.attributes("-topmost", True)
        w.config(bg="#2a1638")
        self.menu = w
        self.root.after(30, lambda: self.menu is w and _no_activate(w))
        return w

    def _place(self, w: tk.Toplevel) -> None:
        w.update_idletasks()
        x = self.root.winfo_x() - w.winfo_width() - 8
        if x < 0:
            x = self.root.winfo_x() + WIN + 8
        y = min(max(0, self.root.winfo_y() + WIN // 2 - w.winfo_height() // 2), self.root.winfo_screenheight() - w.winfo_height() - 40)
        w.geometry(f"+{x}+{y}")

    def _btn(self, parent, text, cmd, primary=False):
        bg = "#c6f432" if primary else "#3d2550"
        b = tk.Label(parent, text=text, bg=bg, fg="#1a0d24" if primary else "#fff1ea", padx=12, pady=7,
                     font=("Segoe UI Semibold", 10), cursor="hand2")
        b.bind("<Button-1>", lambda e: cmd())
        b.bind("<Enter>", lambda e: b.config(bg="#c6f432" if primary else "#5a3a72"))
        b.bind("<Leave>", lambda e: b.config(bg=bg))
        return b

    def _show_rewrites(self, selection: str, more: bool = False) -> None:
        from juspeakup.dictate import extras

        w = self._card()
        head = tk.Frame(w, bg="#2a1638")
        head.pack(fill="x", padx=12, pady=(10, 4))
        words = len(selection.split())
        tk.Label(head, text=f"Rewrite {words} selected word{'s' if words != 1 else ''}", bg="#2a1638", fg="#fff1ea",
                 font=("Segoe UI Semibold", 11)).pack(side="left")
        x = tk.Label(head, text="✕", bg="#2a1638", fg="#b9a6c9", font=("Segoe UI", 11), cursor="hand2")
        x.pack(side="right")
        x.bind("<Button-1>", lambda e: self._close_menu())
        grid = tk.Frame(w, bg="#2a1638")
        grid.pack(padx=10, pady=(2, 6))
        names = extras.TRANSLATE_TO if more else list(extras.REWRITES) + ["Translate…"]

        def pick(name):
            if name == "Translate…":
                self._show_rewrites(selection, more=True)
                return
            self._close_menu()
            choice = f"Translate this into {name}. Output only the translation." if more else name
            self.d.apply_rewrite(selection, choice)
            self._watch_rewrite(name if not more else f"Translated into {name}")

        for i, name in enumerate(names):
            self._btn(grid, name, lambda n=name: pick(n)).grid(row=i // 3, column=i % 3, padx=3, pady=3, sticky="ew")
        hint = "Pick a language" if more else ("Or hold the keys and say what you want." if self.d.llm is not None
                                                else "Bullets works now. The others need Ju's AI, switched on in JuSpeakUp.")
        tk.Label(w, text=hint, bg="#2a1638", fg="#b9a6c9", font=("Segoe UI", 9)).pack(padx=12, pady=(0, 10), anchor="w")
        self._place(w)
        self._menu_job = self.root.after(15000, self._close_menu)

    def _watch_rewrite(self, name: str) -> None:
        """When the rewrite lands, offer Undo for a few seconds."""
        start = time.monotonic()

        def check():
            if self.d.state == "working" and time.monotonic() - start < 120:
                self.root.after(200, check)
                return
            if not (self.d.rewrote and self.d.rewrote[2] >= start):
                return
            w = self._card()
            row = tk.Frame(w, bg="#2a1638")
            row.pack(padx=12, pady=10)
            tk.Label(row, text=f"✓  {name}", bg="#2a1638", fg="#fff1ea", font=("Segoe UI Semibold", 11)).pack(side="left", padx=(0, 12))
            self._btn(row, "Undo", lambda: (self._close_menu(), self._later(self.d.undo_rewrite))).pack(side="left")
            self._place(w)
            self._menu_job = self.root.after(8000, self._close_menu)

        self.root.after(300, check)

    def _close_menu(self) -> None:
        if self._menu_job is not None:
            self.root.after_cancel(self._menu_job)
            self._menu_job = None
        if self.menu is not None:
            self.menu.destroy()
            self.menu = None

    def _hide_tip(self) -> None:
        if self.tip is not None:
            self.tip.destroy()
            self.tip = None

    # ---------- drawing ----------

    def _tick(self) -> None:
        t = time.monotonic() - self.t0
        level = getattr(self.d.recorder, "level", 0.0) if self.d.state == "recording" else 0.0
        if self.d.state == "speaking" and self.d.asker is not None:
            level = self.d.asker.level
        frame = _for_window(draw_ju(self._face(), level, t, talk=self.d.mode == "talk"))
        self.photo = ImageTk.PhotoImage(frame)
        self.c.itemconfig(self.item, image=self.photo)
        self._update_preview()
        self.root.after(33, self._tick)

    def _face(self) -> str:
        """The state to draw: adds a happy hop after typing, and sleepiness late at night."""
        now = time.monotonic()
        st = self.d.state
        if st != self._prev_state:
            if self._prev_state == "working" and st == "idle" and self.d.message not in (
                "(no speech heard)", "Cancelled", "Nothing to delete", "Ready"
            ):
                self._happy_until = now + 1.4
            self._prev_state, self._state_since = st, now
        if st == "idle":
            if now < self._happy_until:
                return "happy"
            hour = time.localtime().tm_hour
            if (hour >= 23 or hour < 6) and now - self._state_since > 60:
                return "sleeping"
        return st

    def run(self) -> None:
        self.root.mainloop()
