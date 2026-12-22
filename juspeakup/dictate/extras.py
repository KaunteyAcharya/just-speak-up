"""Dictation extras: voice commands, personal dictionary, snippets, per-app style.

Everything here is plain text processing that runs after speech recognition and
cleanup, so it is instant and works without the local AI.

Files (in the config folder, editable from the Settings page):

* ``dictionary.txt``: one word per line ("JuSpeakUp", "Kubernetes") to fix
  spelling and capitals, or ``heard => wanted`` to fix a word the speech model
  keeps mishearing ("cube control => kubectl").
* ``snippets.json``: {"my address": "12 Park Street, ...", ...}. Say the trigger
  on its own and the saved text is typed instead.
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from juspeakup.paths import config_dir

# ---------- voice commands ----------

_P = r"[\s,.;:!?]*"  # punctuation the speech model put around a spoken command
_PUNCT_COMMANDS = [
    (rf"{_P}\bnew paragraph\b{_P}", "\n\n"),
    (rf"{_P}\bnew line\b{_P}", "\n"),
    (rf"{_P}\bfull stop\b{_P}", ". "),
    (rf"{_P}\bperiod{_P}$", "."),
    (rf"{_P}\bcomma\b{_P}", ", "),
    (rf"{_P}\bquestion mark\b{_P}", "? "),
    (rf"{_P}\bexclamation (?:mark|point)\b{_P}", "! "),
    (rf"{_P}\bsemicolon\b{_P}", "; "),
    (rf"{_P}\bcolon\b{_P}", ": "),
    (rf"{_P}\bopen (?:bracket|paren(?:thesis)?)\b{_P}", " ("),
    (rf"{_P}\bclose (?:bracket|paren(?:thesis)?)\b{_P}", ") "),
    (rf"{_P}\bdash\b{_P}", " - "),
]
_UNDO = re.compile(r"^\W*(?:delete|scratch|undo|remove) (?:that|this|last)\W*$", re.I)
_BULLETS = re.compile(r"[\s,.;:]*\b(?:make (?:it|this|that) (?:a |into a )?|as a )?bullet(?:ed)? (?:list|points)\W*$", re.I)
_NUMBERED = re.compile(r"[\s,.;:]*\b(?:make (?:it|this|that) (?:a |into a )?|as a )?numbered list\W*$", re.I)


def _sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+|,\s*(?:and\s+)?(?=\w)", text)
    return [p.strip().rstrip(".").strip() for p in parts if p.strip(" .,")]


def apply_commands(text: str) -> tuple[str, str | None]:
    """Spoken punctuation and formatting. Returns (text, action) where action is
    None, or 'undo' when the whole utterance was "delete that"."""
    if _UNDO.match(text):
        return "", "undo"
    t = text
    as_list = None
    if _BULLETS.search(t):
        t, as_list = _BULLETS.sub("", t), "- "
    elif _NUMBERED.search(t):
        t, as_list = _NUMBERED.sub("", t), "1. "
    for pat, rep in _PUNCT_COMMANDS:
        t = re.sub(pat, rep, t, flags=re.I)
    t = re.sub(r"[ \t]+\n", "\n", t)
    t = re.sub(r"\n[ \t]+", "\n", t)
    t = re.sub(r" {2,}", " ", t).strip(" ")
    # capital letter after a sentence end or new line
    t = re.sub(r"([.!?]\s+|\n)([a-z])", lambda m: m.group(1) + m.group(2).upper(), t)
    if as_list:
        items = _sentences(t)
        if as_list == "- ":
            t = "\n".join(f"- {s[:1].upper() + s[1:]}" for s in items)
        else:
            t = "\n".join(f"{i}. {s[:1].upper() + s[1:]}" for i, s in enumerate(items, 1))
    return t, None


# ---------- personal dictionary ----------


def dictionary_path() -> Path:
    return config_dir() / "dictionary.txt"


def load_dictionary(path: Path | None = None) -> list[tuple[str, str]]:
    """[(heard, wanted)]; plain words map to themselves (fixes spacing and capitals)."""
    p = path or dictionary_path()
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = re.split(r"(?:^|\s)#", line, maxsplit=1)[0].strip()  # a comment; "C#" is a word
        if not line:
            continue
        if "=>" in line:
            a, b = (x.strip() for x in line.split("=>", 1))
            if a and b:
                out.append((a, b))
        else:
            out.append((line, line))
    return out


def _loose(word: str) -> str:
    """Regex that also matches the word split by spaces/hyphens at capital or letter-digit
    boundaries: 'JuSpeakUp' matches 'ju speak up', 'Ju-Speak-Up', 'juspeakup'."""
    parts = re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+|[^\w\s]", word) or [word]
    return r"[\s-]?".join(re.escape(p) for p in parts)


def apply_dictionary(text: str, entries: list[tuple[str, str]]) -> str:
    for heard, wanted in sorted(entries, key=lambda e: -len(e[0])):
        pat = _loose(heard) if heard == wanted else re.escape(heard).replace(r"\ ", r"[\s-]+")
        text = re.sub(rf"(?<![\w]){pat}(?![\w])", wanted, text, flags=re.I)
    return text


# ---------- snippets ----------


def snippets_path() -> Path:
    return config_dir() / "snippets.json"


def load_snippets(path: Path | None = None) -> dict[str, str]:
    p = path or snippets_path()
    try:
        data = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except (OSError, json.JSONDecodeError):
        return {}
    return {str(k): str(v) for k, v in data.items() if str(k).strip()}


def _norm(s: str) -> str:
    return re.sub(r"[^\w\s]", "", s.lower()).strip()


def match_snippet(text: str, snippets: dict[str, str]) -> str | None:
    """The snippet text if the utterance is just a trigger ("my address", "insert my address")."""
    said = re.sub(r"^(?:insert|paste|type|add) ", "", _norm(text))
    for trigger, body in snippets.items():
        if said == _norm(trigger):
            return body
    return None


def insert_snippets(text: str, snippets: dict[str, str]) -> str:
    """Replace each trigger said inside a sentence with its text.

    "Here's my portfolio website." -> "Here's https://kaunteyacharya.com/." Matching ignores
    case and punctuation between the words; longer triggers win over shorter ones.
    """
    for trigger in sorted(snippets, key=len, reverse=True):
        words = _norm(trigger).split()
        if not words:
            continue
        pat = re.compile(r"\b" + r"[\s,.\-]+".join(map(re.escape, words)) + r"\b", re.I)
        text = pat.sub(lambda m, b=snippets[trigger]: b, text)
    return text


# ---------- per-app style ----------

STYLES = {
    # process name (lower-case, without .exe) or window-title keyword -> style
    "slack": "casual", "whatsapp": "casual", "discord": "casual", "telegram": "casual",
    "teams": "casual", "ms-teams": "casual", "signal": "casual", "messenger": "casual",
    "outlook": "formal", "olk": "formal", "thunderbird": "formal", "winword": "formal",
    "gmail": "formal", "mail": "formal", "word": "formal", "google docs": "formal",
    "code": "code", "cursor": "code", "windowsterminal": "code", "powershell": "code",
    "cmd": "code", "pycharm64": "code", "idea64": "code", "devenv": "code", "sublime_text": "code",
    "notepad++": "code", "wt": "code", "terminal": "code", "iterm2": "code",
}
_BROWSERS = {"chrome", "msedge", "firefox", "brave", "opera", "safari", "arc", "vivaldi"}


def foreground_app() -> tuple[str, str]:
    """(process name, window title) of the app the user is typing in. Windows only; ('', '') elsewhere."""
    if sys.platform != "win32":
        return "", ""
    try:
        import ctypes
        from ctypes import wintypes

        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        hwnd = user32.GetForegroundWindow()
        n = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        h = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
        name = ""
        if h:
            size = wintypes.DWORD(512)
            pbuf = ctypes.create_unicode_buffer(512)
            if kernel32.QueryFullProcessImageNameW(h, 0, pbuf, ctypes.byref(size)):
                name = Path(pbuf.value).stem.lower()
            kernel32.CloseHandle(h)
        return name, buf.value
    except Exception:  # noqa: BLE001
        return "", ""


def style_for(process: str, title: str, overrides: dict[str, str] | None = None) -> str:
    table = {**STYLES, **{k.lower(): v for k, v in (overrides or {}).items()}}
    if process in table and process not in _BROWSERS:
        return table[process]
    t = title.lower()
    for key, style in table.items():
        if len(key) > 3 and key in t:  # web apps in a browser: "Inbox - Gmail", "Slack | general"
            return style
    return "normal"


def apply_style(text: str, style: str) -> str:
    if not text or "\n" in text:
        return text
    if style == "casual":
        # chat apps: no full stop at the end of a single short message
        if text.count(". ") == 0 and text.endswith(".") and not text.endswith(".."):
            text = text[:-1]
    elif style == "formal":
        if text[-1] not in ".!?:)\"'":
            text += "."
    elif style == "code":
        text = text.rstrip(".")
    return text


# ---------- whisper mode ----------


def boost_quiet(audio: np.ndarray, target_dbfs: float = -20.0, max_gain: float = 30.0) -> np.ndarray:
    """Raise quiet (whispered) speech to a normal level before recognition."""
    if audio.size == 0:
        return audio
    rms = float(np.sqrt(np.mean(audio**2)) + 1e-9)
    gain = min(max_gain, 10 ** (target_dbfs / 20) / rms)
    if gain <= 1.0:
        return audio
    return np.clip(audio * gain, -1.0, 1.0).astype(np.float32)


# ---------- everything together ----------


@dataclass
class Finished:
    text: str
    action: str | None = None  # None | "undo" | "snippet"
    style: str = "normal"
    notes: list[str] = field(default_factory=list)


def finish(text: str, *, style: str = "normal", dictionary=None, snippets=None) -> Finished:
    """Cleaned recognizer text -> what to type (after snippets, commands, dictionary, style)."""
    snippets = load_snippets() if snippets is None else snippets
    body = match_snippet(text, snippets)
    if body is not None:
        return Finished(body, "snippet", style)
    t, action = apply_commands(text)
    if action:
        return Finished("", action, style)
    t = apply_dictionary(t, load_dictionary() if dictionary is None else dictionary)
    t = apply_style(t, style)
    return Finished(insert_snippets(t, snippets) if snippets else t, None, style)


# ---------- rewrite selected text by voice ----------

_REWRITE_VERBS = re.compile(
    r"^\W*(?:please\s+)?(?:make|rewrite|rephrase|reword|shorten|lengthen|translate|turn|change|fix|"
    r"summari[sz]e|simplify|expand|polish|convert|format|correct)\b",
    re.I,
)

REWRITE_SYSTEM = (
    "You edit text for the user. Apply their spoken instruction to the selected text and "
    "output only the edited text, with no quotes, notes or explanations. Keep the original "
    "language unless the instruction asks for another."
)


def looks_like_instruction(text: str) -> bool:
    return bool(_REWRITE_VERBS.match(text)) and len(text.split()) <= 25


# The rewrite menu (tap the hotkey with text selected). name -> spoken-style instruction;
# None means it is done here without the AI.
REWRITES = {
    "Shorter": "Make this shorter. Keep every fact.",
    "Friendlier": "Make this friendlier and warmer.",
    "Formal": "Make this formal and professional.",
    "Fix grammar": "Fix spelling, grammar and punctuation. Change nothing else.",
    "Bullets": None,
    "Add emoji": "Add a few fitting emoji. Change no words.",
    "Make it a post": "Turn this into a short, engaging social media post.",
    "More hype": "Make this more enthusiastic and energetic.",
}
TRANSLATE_TO = ("Spanish", "French", "German", "Italian", "Portuguese", "Dutch", "English")


def bulletize(text: str) -> str:
    """One bullet per line, or per sentence when it is a single paragraph. No AI needed."""
    lines = [ln.strip(" \t-*•") for ln in text.strip().splitlines() if ln.strip()]
    if len(lines) == 1:
        lines = [p.strip() for p in re.split(r"(?<=[.!?])\s+", lines[0]) if p.strip()]
    return "\n".join("- " + ln for ln in lines)


def rewrite(selection: str, instruction: str, llm) -> str:
    out = llm.ask(REWRITE_SYSTEM, f"Instruction: {instruction}\n\nSelected text:\n{selection}",
                  max_tokens=max(200, len(selection.split()) * 3))
    return out.strip().strip('"').strip()
