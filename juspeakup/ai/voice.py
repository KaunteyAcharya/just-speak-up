"""Ju's voice: Kokoro-82M text-to-speech, run locally by sherpa-onnx.

The model (Apache-2.0, about 360 MB) downloads once from a
pinned Hugging Face commit, like the speech-to-text models. Nothing is sent
anywhere: text goes in, audio comes out, on this computer.

sherpa-onnx 2.x reads only words in Kokoro's dictionary, so JuSpeakUp turns
numbers into words and gives Kokoro a small extra dictionary of the names and
jargon in your recordings (simple sound rules; see ``name_phones``).
"""

from __future__ import annotations

import gc
import io
import re
import threading
import time
import wave
from pathlib import Path

import numpy as np

from juspeakup.paths import models_dir

REPO = "csukuangfj/kokoro-multi-lang-v1_0"
REVISION = "f7b96bb6bef5c5da4d3aa4f4e0498fbbf62dc78b"
SIZE_MB = 360  # the full-precision model: on laptop CPUs it is ~3x faster than the int8 one
FILES = ["model.onnx", "voices.bin", "tokens.txt", "lexicon-us-en.txt", "lexicon-gb-en.txt", "LICENSE"]

# Kokoro v1.0 speaker ids (sherpa-onnx order). A few warm, clear English voices.
VOICES = {
    "heart": (3, "Heart (warm, US)"),
    "bella": (2, "Bella (bright, US)"),
    "nicole": (6, "Nicole (soft, US)"),
    "michael": (16, "Michael (calm, US)"),
    "emma": (21, "Emma (UK)"),
    "george": (26, "George (UK)"),
}
DEFAULT_VOICE = "heart"


def folder() -> Path:
    return models_dir() / "kokoro-v1.0"


def is_downloaded() -> bool:
    return (folder() / ".verified").exists()


def download() -> Path:
    """Fetch the voice model once (pinned commit, large files checked against their published SHA-256)."""
    import hashlib
    import json

    from huggingface_hub import HfApi, snapshot_download

    target = folder()
    if is_downloaded():
        return target
    target.mkdir(parents=True, exist_ok=True)
    snapshot_download(REPO, revision=REVISION, local_dir=target, allow_patterns=FILES)
    info = HfApi().model_info(REPO, revision=REVISION, files_metadata=True)
    for s in info.siblings or []:
        if s.rfilename in ("model.onnx", "voices.bin") and s.lfs is not None:
            h = hashlib.sha256()
            with open(target / s.rfilename, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
            if h.hexdigest() != s.lfs.sha256:
                (target / s.rfilename).unlink(missing_ok=True)
                raise RuntimeError(f"Checksum mismatch for the voice model ({s.rfilename}); deleted it, try again.")
    (target / ".verified").write_text(json.dumps({"repo": REPO, "revision": REVISION}), encoding="utf-8")
    return target


def download_progress() -> dict | None:
    f = folder()
    if is_downloaded() or not f.exists():
        return None
    done = sum(p.stat().st_size for p in f.rglob("*") if p.is_file())
    return {"done_mb": round(done / 2**20), "total_mb": SIZE_MB} if done else None


def speakable(text: str) -> str:
    """Turn a written answer into something nice to hear: no citation marks, markdown or URLs."""
    t = re.sub(r"\s*\[\d+(?:\s*,\s*\d+)*\]", "", text)           # [1], [2, 3]
    t = re.sub(r"https?://\S+", "a link", t)
    t = re.sub(r"[*_`#>]+", "", t)                                # markdown marks
    t = re.sub(r"^\s*[-•]\s+", "", t, flags=re.M)                 # bullets
    t = re.sub(r"\s*\n\s*", " ", t)
    return re.sub(r"\s{2,}", " ", t).strip()


class Voice:
    """Loads Kokoro on first use and lets it go after a quiet spell, so it doesn't hold memory."""

    def __init__(self, threads: int = 4, rest_after: float = 15 * 60) -> None:
        self.rest_after = rest_after
        self._used = 0.0
        self._timer: threading.Timer | None = None
        self._tts = None
        self._lock = threading.Lock()
        self.extra = ExtraLexicon()
        self.threads = threads  # busy only while Ju talks (about half the length of what it says), idle otherwise

    def _load(self):
        import sherpa_onnx as so

        d = download()
        cfg = so.OfflineTtsConfig(
            model=so.OfflineTtsModelConfig(
                kokoro=so.OfflineTtsKokoroModelConfig(
                    model=str(d / "model.onnx"), voices=str(d / "voices.bin"), tokens=str(d / "tokens.txt"),
                    lexicon=f"{d / 'lexicon-us-en.txt'},{d / 'lexicon-gb-en.txt'},{self.extra.path}", lang="en-us",
                ),
                num_threads=self.threads, provider="cpu",
            ),
            max_num_sentences=1,
        )
        return so.OfflineTts(cfg)

    @property
    def resting(self) -> bool:
        return self._tts is None

    def _rest_later(self, wait: float | None = None) -> None:
        self._timer = threading.Timer(wait or self.rest_after, self._maybe_rest)
        self._timer.daemon = True
        self._timer.start()

    def _maybe_rest(self) -> None:
        with self._lock:  # never while Ju is talking
            left = self.rest_after - (time.monotonic() - self._used)
            if left > 0.01:
                self._rest_later(max(left, 0.05))
                return
            self._tts = self._timer = None
        gc.collect()

    def learn(self, texts) -> None:
        """Teach Ju the names and jargon in these texts before it needs them (no reload later)."""
        known = _lexicon()
        words: set[str] = set()
        for t in texts:
            words.update(self.extra.missing(t, known))
        with self._lock:
            if self.extra.add(words):
                self._tts = None

    def say(self, text: str, voice: str = DEFAULT_VOICE, speed: float = 1.0) -> tuple[np.ndarray, int]:
        """Speak `text`; returns (float32 samples, sample rate)."""
        text = for_speech(text)
        if not text:
            return np.zeros(0, dtype=np.float32), 24000
        sid = VOICES.get(voice, VOICES[DEFAULT_VOICE])[0]
        with self._lock:
            if self.extra.add(self.extra.missing(text, _lexicon())) or not self.extra.path.exists():
                self._tts = None  # new names: reload so Kokoro sees them
            if self._tts is None:
                self._tts = self._load()
            audio = self._tts.generate(text, sid=sid, speed=speed)
            self._used = time.monotonic()
            if self._timer is None:
                self._rest_later()
        return np.asarray(audio.samples, dtype=np.float32), audio.sample_rate


def to_wav(samples: np.ndarray, rate: int) -> bytes:
    pcm = (np.clip(samples, -1, 1) * 32767).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


def sentences(text: str, max_len: int = 220) -> list[str]:
    """Split an answer into short pieces so Ju starts talking after the first one is ready."""
    t = speakable(text)
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'])", t)
    out: list[str] = []
    for p in parts:
        while len(p) > max_len:  # long sentence: break at a comma
            cut = max((m.start() for m in re.finditer(r", (?!\d)", p[:max_len])), default=-1)
            cut = cut + 1 if cut > 40 else max_len
            out.append(p[:cut].strip())
            p = p[cut:].strip()
        if p:
            out.append(p)
    if out and len(out[0]) > 70:  # start talking sooner: the first piece ends at a comma
        m = re.search(r", (?!\d)", out[0][25:])
        cut = m.start() + 25 if m else -1
        if 0 < cut < len(out[0]) - 15:
            out[0:1] = [out[0][: cut + 1], out[0][cut + 2:]]
    return out


# ---------------------------------------------------------------------------
# Making any text speakable. sherpa-onnx 2.x reads only words in Kokoro's
# dictionary and silently skips the rest (names, digits). So before speaking,
# numbers become words and unknown words are sounded out from known pieces.
# ---------------------------------------------------------------------------

_ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()
_ORD = {"one": "first", "two": "second", "three": "third", "five": "fifth", "eight": "eighth", "nine": "ninth", "twelve": "twelfth"}
MONTHS = "January February March April May June July August September October November December Jan Feb Mar Apr Jun Jul Aug Sep Sept Oct Nov Dec".split()


def number_words(n: int) -> str:
    if n < 0:
        return "minus " + number_words(-n)
    if n < 20:
        return _ONES[n]
    if n < 100:
        return _TENS[n // 10] + ("" if n % 10 == 0 else " " + _ONES[n % 10])
    for size, name in ((10**12, "trillion"), (10**9, "billion"), (10**6, "million"), (1000, "thousand"), (100, "hundred")):
        if n >= size:
            head, rest = divmod(n, size)
            return number_words(head) + " " + name + ("" if rest == 0 else " " + number_words(rest))
    return str(n)


def ordinal_words(n: int) -> str:
    w = number_words(n).split(" ")
    last = w[-1]
    w[-1] = _ORD.get(last) or (last[:-1] + "ieth" if last.endswith("y") else last + "th")
    return " ".join(w)


def year_words(n: int) -> str:
    if 2000 <= n < 2010:
        return number_words(n)
    hi, lo = divmod(n, 100)
    return number_words(hi) + (" hundred" if lo == 0 else (" oh " + _ONES[lo] if lo < 10 else " " + number_words(lo)))


def _num(s: str) -> int:
    return int(s.replace(",", ""))


def say_numbers(t: str) -> str:
    month = "|".join(MONTHS)
    t = re.sub(r"\b(\d{1,2}):(\d{2})\s*([AaPp])\.?[Mm]\.?", lambda m: f"{number_words(int(m[1]))} {'' if m[2] == '00' else ('oh ' if m[2][0] == '0' else '') + number_words(int(m[2]))} {m[3].upper()} M", t)
    t = re.sub(r"\b(\d{1,2}):(\d{2})\b", lambda m: f"{number_words(int(m[1]))} {'oh ' + number_words(int(m[2])) if m[2][0] == '0' and m[2] != '00' else ('' if m[2] == '00' else number_words(int(m[2])))}", t)
    t = re.sub(rf"\b({month})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?\b", lambda m: f"{m[1]} {ordinal_words(int(m[2]))}", t)
    t = re.sub(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({month})\b", lambda m: f"the {ordinal_words(int(m[1]))} of {m[2]}", t)
    t = re.sub(r"\b(1[5-9]\d\d|20\d\d)\b(?![,.]\d)", lambda m: year_words(int(m[1])), t)
    t = re.sub(r"\b(\d+)(st|nd|rd|th)\b", lambda m: ordinal_words(int(m[1])), t)
    cur = {"$": "dollars", "€": "euros", "£": "pounds", "₹": "rupees"}

    def money(m):
        n = m[2]
        whole, _, cents = n.partition(".")
        out = number_words(_num(whole)) + (" " + m[3].strip() if m[3] else "") + " " + cur[m[1]]
        if cents and int(cents):
            out += " and " + number_words(int(cents[:2].ljust(2, "0"))) + " cents"
        return out
    t = re.sub(r"([$€£₹])\s?(\d[\d,]*(?:\.\d+)?)(\s?(?:thousand|million|billion|k\b))?", money, t)
    t = re.sub(r"(\d[\d,]*(?:\.\d+)?)\s?%", lambda m: m[1] + " percent", t)

    def plain(m):
        whole, _, frac = m[0].partition(".")
        out = number_words(_num(whole))
        return out + (" point " + " ".join(_ONES[int(d)] for d in frac) if frac else "")
    t = re.sub(r"\b\d{1,3}(?:,\d{3})+(?:\.\d+)?\b|\b\d+(?:\.\d+)?\b", plain, t)
    return t.replace("&", " and ").replace("+", " plus ").replace("=", " equals ")


_LEX: set[str] | None = None
SAY_AS = {"ollama": "oh lama"}


def _lexicon() -> set[str]:
    global _LEX
    if _LEX is None:
        words: set[str] = set()
        for name in ("lexicon-us-en.txt", "lexicon-gb-en.txt"):
            p = folder() / name
            if p.exists():
                with open(p, encoding="utf-8") as f:
                    words.update(line.split(" ", 1)[0] for line in f)
        _LEX = words
    return _LEX


def sound_out(word: str, known: set[str]) -> str:
    """An unknown word as a few known pieces ('Arjun' -> 'ar jun'), or its letters for short acronyms."""
    w = word.lower()
    if w in known:
        return word
    if w in SAY_AS:
        return SAY_AS[w]
    if word.isupper() and len(word) <= 5:
        return " ".join(word)
    n = len(w)
    best: list[list[str] | None] = [None] * (n + 1)
    best[0] = []
    for i in range(n):
        if best[i] is None:
            continue
        for j in range(n, i, -1):
            piece = w[i:j]
            if (len(piece) >= 2 or piece in ("a", "i", "o")) and piece in known:
                cand = best[i] + [piece]
                if best[j] is None or len(cand) < len(best[j]):
                    best[j] = cand
    if best[n] and len(best[n]) == 1:
        return best[n][0]
    return word  # the extra dictionary sounds it out


def for_speech(text: str) -> str:
    """Everything Ju says goes through here."""
    t = say_numbers(speakable(text))
    known = _lexicon()
    if not known:
        return t
    return re.sub(r"[A-Za-z]+(?:'[A-Za-z]+)?", lambda m: m[0] if m[0].lower() in known else sound_out(m[0], known), t)


# ---------------------------------------------------------------------------
# Names. Kokoro's dictionary has no "Arjun" or "Priya", so JuSpeakUp writes a
# small extra dictionary with simple sound rules (vowels read as in most names:
# a = "ah", i = "ee"), stress on the first syllable.
# ---------------------------------------------------------------------------

_DIGRAPHS = [
    ("tch", "ʧ"), ("sch", "ʃ"), ("ch", "ʧ"), ("sh", "ʃ"), ("th", "θ"), ("ph", "f"), ("ck", "k"), ("ng", "ŋ"),
    ("kh", "k"), ("gh", "ɡ"), ("bh", "b"), ("dh", "d"), ("jh", "ʤ"), ("qu", "kw"), ("wh", "w"),
    ("ee", "i"), ("oo", "u"), ("ea", "i"), ("ai", "I"), ("ay", "A"), ("ei", "A"), ("ey", "A"), ("au", "W"),
    ("aw", "ɔ"), ("ou", "u"), ("ow", "O"), ("oa", "O"), ("oi", "Y"), ("oy", "Y"), ("ie", "i"), ("ue", "u"),
]
_SINGLE = {
    "a": "ɑ", "e": "e", "i": "i", "o": "O", "u": "u", "y": "i",
    "b": "b", "c": "k", "d": "d", "f": "f", "g": "ɡ", "h": "h", "j": "ʤ", "k": "k", "l": "l", "m": "m",
    "n": "n", "p": "p", "q": "k", "r": "ɹ", "s": "s", "t": "t", "v": "v", "w": "w", "x": "ks", "z": "z",
}
_VOWELS = set("ɑeiOuIAWɔYəʌ")


def name_phones(word: str) -> list[str]:
    w = word.lower()
    out: list[str] = []
    i = 0
    while i < len(w):
        for g, p in _DIGRAPHS:
            if w.startswith(g, i):
                out.append(p)
                i += len(g)
                break
        else:
            ch = w[i]
            nxt = w[i + 1] if i + 1 < len(w) else ""
            if ch == "c" and nxt in ("e", "i", "y"):
                out.append("s")
            elif ch == "y" and i == 0:
                out.append("j")
            elif ch == "y" and nxt in "aeiou" and nxt:
                out.append("j")
            elif ch == "e" and i == len(w) - 1 and len(out) > 1:
                pass  # silent final e
            elif ch == "a" and i == len(w) - 1 and len(w) > 2:
                out.append("ə")  # Priya, Neha: final a is soft
            elif ch == "u" and i > 0 and not nxt:
                out.append("u")
            elif ch == "u" and i > 0 and nxt and nxt not in "aeiou" and (i + 2 >= len(w) or w[i + 2] not in "aeiou"):
                out.append("ʌ")  # Arjun, Kunal: closed u
            elif ch in _SINGLE:
                if out and _SINGLE[ch] == out[-1] and ch not in "aeiou":
                    pass  # double consonant
                else:
                    out.append(_SINGLE[ch])
            i += 1
    phones = [p for s in out for p in (list(s) if s in ("ks", "kw") else [s])]
    for k, p in enumerate(phones):  # stress the first vowel
        if p in _VOWELS:
            phones.insert(k, "ˈ")
            break
    return phones


class ExtraLexicon:
    """Words Kokoro doesn't know, with their sounds, in a file Kokoro loads alongside its own."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (folder().parent / "kokoro-extra-words.txt")
        self.words: dict[str, str] = {}
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                if " " in line:
                    k, v = line.split(" ", 1)
                    self.words[k] = v
        self.words.setdefault("ju", "ʤ ˈ u")
        self.words.setdefault("juspeakup", "ʤ ˈ u s p i k ˌ ʌ p")

    def missing(self, text: str, known: set[str]) -> list[str]:
        words = {m.lower() for m in re.findall(r"[A-Za-z]+", text) if not (m.isupper() and len(m) <= 5)}  # API: spelled
        return sorted(w for w in words if w not in known and w not in self.words and len(w) > 1)

    def add(self, words) -> bool:
        new = False
        for w in words:
            w = w.lower()
            if w not in self.words and re.fullmatch(r"[a-z]{2,30}", w):
                self.words[w] = " ".join(name_phones(w))
                new = True
        if new or not self.path.exists():
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text("".join(f"{k} {v}\n" for k, v in sorted(self.words.items())), encoding="utf-8")
        return new
