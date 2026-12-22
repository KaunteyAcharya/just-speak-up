"""Ask the floating Ju a question out loud.

Hold the dictation hotkey and start with "Ju, ...": instead of typing the words,
Ju looks through your recordings (the local JuSpeakUp page does the searching
and answering) and says the answer in its own voice. Everything stays on this
computer: the bubble talks only to JuSpeakUp on localhost.
"""

from __future__ import annotations

import io
import json
import queue
import re
import threading
import time
import urllib.error
import urllib.request
import wave

import numpy as np

# Speech recognisers write "Ju" many ways.
_WAKE = re.compile(r"^\s*(?:(?:hey|hi|okay|ok|so)[,\s]+)?(?:ju|joo|jew|jue|jhu|juu)\b[\s,.!?:;-]*", re.I)


def question_from(text: str) -> str | None:
    """'Ju, when is the launch?' -> 'When is the launch?'; anything else -> None."""
    m = _WAKE.match(text or "")
    if not m:
        return None
    q = text[m.end():].strip()
    if len(q.split()) < 2:
        return None
    return q[0].upper() + q[1:]


def _clean(text: str) -> str:
    return re.sub(r"\s*\[\d+(?:\s*,\s*\d+)*\]", "", text).strip()


_END = re.compile(r"(?<=[.!?])[\"')\]]*\s+(?=[A-Z0-9\"'(])")


_CLAUSE = re.compile(r",\s+(?=[^\d\s])")  # not "January 27, 2027"


def split_ready(buf: str, min_len: int = 25, first: bool = False) -> tuple[list[str], str]:
    """Split off the sentences in `buf` that are complete; return them and what is left.

    With first=True a long opening phrase is let go at its first comma, so Ju can start
    talking sooner (a short piece is voiced much faster than a whole sentence).
    """
    if first and not _END.search(buf):
        m = _CLAUSE.search(buf, 20)
        if m and m.start() <= 90:
            return [_clean(buf[:m.start() + 1])], buf[m.end():]
    out, start = [], 0
    for m in _END.finditer(buf):
        piece = buf[start:m.start()]
        if len(piece.strip()) >= min_len:
            out.append(_clean(piece))
            start = m.end()
    return [x for x in out if x], buf[start:]


class Asker:
    """Asks the JuSpeakUp server and plays the spoken answer through the speakers."""

    def __init__(self, base_url: str, voice: str = "") -> None:
        self.base = base_url.rstrip("/")
        self.voice = voice
        self.level = 0.0       # 0..1, for Ju's mouth
        self.answer = ""       # shown beside the bubble while Ju talks
        self._stop = threading.Event()
        self.cold = False      # the AI was not loaded when the user pressed Ju

    def _post(self, path: str, body: dict, timeout: float = 120):
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = r.read()
            return data if r.headers.get_content_type() == "audio/wav" else json.loads(data)

    def stop(self) -> None:
        self._stop.set()

    # Said at once when the answer is slow, so Ju never seems stuck.
    WAKING = "One moment, I'm just waking up. The first question takes a little longer."
    CHECKING = "Let me check."
    FILLER_AFTER = 2.5  # seconds without an answer before Ju says it is checking

    def warm(self) -> None:
        """The user just pressed Ju in talk mode: start loading the AI while they speak."""
        def go():
            try:
                self.cold = not self._post("/api/ai/warm", {}, timeout=5).get("loaded", True)
            except Exception:  # noqa: BLE001 - only a head start
                self.cold = False
        def voice():
            try:
                self._post("/api/voice/warm", {}, timeout=5)  # it rests when Ju has been quiet
            except Exception:  # noqa: BLE001 - only a head start
                pass

        self.cold = False
        threading.Thread(target=go, daemon=True).start()
        threading.Thread(target=voice, daemon=True).start()

    def ask(self, question: str, set_state) -> str:
        """Answer `question` out loud. `set_state(state, message)` updates the bubble.

        The answer streams in; each sentence is voiced as soon as it is complete and
        played while the next ones are still being written and voiced.
        """
        self._stop.clear()
        set_state("working", "Thinking...")
        if not self._voice_ready():  # no voice yet: show the answer instead of going quiet
            return self._show_only(question, set_state)
        sentences: queue.Queue = queue.Queue()
        wavs: queue.Queue = queue.Queue()
        said: list[str] = []
        problem: list[str] = []

        def read_answer():
            buf, started = "", False
            try:
                for d in self._stream(question):
                    if self._stop.is_set():
                        break
                    if d.get("error"):
                        problem.append(f"Sorry, I can't answer right now. {d['error']}")
                        break
                    if "t" in d:
                        buf += d["t"]
                        done, buf = split_ready(buf, first=not said and sentences.empty() and not started)
                        started = started or bool(done)
                        for x in done:
                            sentences.put(x)
                rest = _clean(buf)
                if rest:
                    sentences.put(rest)
            except urllib.error.HTTPError as e:
                msg = json.loads(e.read() or b"{}").get("detail") or str(e)
                problem.append(f"Sorry, I can't answer right now. {msg}")
            except OSError:
                problem.append("Open JuSpeakUp first, then ask me again.")
            finally:
                answered.set()
                sentences.put(None)

        def voice_them():
            try:
                while (x := sentences.get()) is not None:
                    with gate:
                        answered.set()
                    said.append(x)
                    self.answer = " ".join(said)
                    wavs.put(None if self._stop.is_set() else self._fetch(x))
            except urllib.error.HTTPError as e:
                problem.append("Turn on Ju's voice in JuSpeakUp → Ask Ju" if e.code == 409 else str(e))
            except OSError as e:
                problem.append(str(e))
            finally:
                wavs.put(StopIteration)

        gate = threading.Lock()  # a filler line never cuts into the real answer
        answered = threading.Event()

        def filler():
            line = self.WAKING if getattr(self, "cold", False) else self.CHECKING
            if not getattr(self, "cold", False) and answered.wait(self.FILLER_AFTER):
                return
            try:
                wav = self._fetch(line)
            except Exception:  # noqa: BLE001
                return
            with gate:
                if not answered.is_set() and not self._stop.is_set():
                    wavs.put(("filler", wav))
                    set_state("working", line)

        threading.Thread(target=read_answer, daemon=True).start()
        threading.Thread(target=voice_them, daemon=True).start()
        threading.Thread(target=filler, daemon=True).start()
        try:
            first = True
            while (wav := wavs.get()) is not StopIteration:
                if isinstance(wav, tuple):  # ("filler", wav): said while the answer is on its way
                    if not self._stop.is_set():
                        self._play(wav[1])
                    continue
                if first:
                    set_state("speaking", self.answer[:60])
                    first = False
                if not self._stop.is_set():
                    self._play(wav)
        finally:
            self.level = 0.0
        if not said:
            msg = problem[0] if problem else "I couldn't find anything about that in your recordings."
            if problem and problem[0].startswith("Open JuSpeakUp"):
                self.answer = msg
                return msg
            return self._say_only(msg, set_state)
        return problem[0] if problem else self.answer[:60]

    NO_VOICE = "Ju's voice isn't on this computer yet. I've opened JuSpeakUp: say yes there to get it (350 MB, once)."
    on_need_voice = None  # set by the app: opens the page that asks before downloading the voice

    def _voice_ready(self) -> bool:
        """Is Ju's voice on this computer? If not, open the page that offers it (talk mode needs it)."""
        try:
            with urllib.request.urlopen(self.base + "/api/voice", timeout=5) as r:
                if json.loads(r.read()).get("ready", True):
                    return True
        except Exception:  # noqa: BLE001 - can't tell: try speaking as usual
            return True
        try:  # nothing is downloaded here: the page asks first
            if self.on_need_voice:
                self.on_need_voice()
        except Exception:  # noqa: BLE001
            pass
        return False

    def _show_only(self, question: str, set_state) -> str:
        """Write the answer in Ju's card (no voice): kept on screen long enough to read."""
        text, problem = "", ""
        try:
            for d in self._stream(question):
                if self._stop.is_set():
                    break
                if d.get("error"):
                    problem = f"Sorry, I can't answer right now. {d['error']}"
                    break
                text += d.get("t", "")
        except urllib.error.HTTPError as e:
            problem = f"Sorry, I can't answer right now. {json.loads(e.read() or b'{}').get('detail') or e}"
        except OSError:
            return "Open JuSpeakUp first, then ask me again."
        text = re.sub(r"\s*\[\d+(?:\s*,\s*\d+)*\]", "", text).strip()
        body = problem or text or "I couldn't find anything about that in your recordings."
        self.answer = f"{body}\n\n{self.NO_VOICE}"
        set_state("speaking", body[:60])
        end = time.time() + min(30.0, 6 + len(self.answer) / 15)  # roughly reading speed
        while time.time() < end and not self._stop.is_set():
            time.sleep(0.1)
        return body[:60]

    def _stream(self, question: str):
        """The server's answer as it is written: dicts with "t" (text), then "done"."""
        req = urllib.request.Request(self.base + "/api/ask/stream?spoken=true",
                                     data=json.dumps({"question": question}).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=180) as r:
            for line in r:
                yield json.loads(line)

    def _say_only(self, text: str, set_state, fallback_msg: str = "") -> str:
        clean = re.sub(r"\s*\[\d+(?:\s*,\s*\d+)*\]", "", text).strip()
        self.answer = clean or fallback_msg
        if not clean:
            return fallback_msg
        try:
            parts = self._post("/api/speak/split", {"text": clean})["sentences"]
            nxt = self._fetch(parts[0]) if parts else None
            set_state("speaking", clean[:60])
            for i in range(len(parts)):
                wav = nxt
                if i + 1 < len(parts):  # make the next sentence while this one plays
                    box: dict = {}
                    t = threading.Thread(target=lambda p=parts[i + 1], b=box: b.setdefault("w", self._fetch(p)), daemon=True)
                    t.start()
                self._play(wav)
                if self._stop.is_set():
                    break
                if i + 1 < len(parts):
                    t.join()
                    nxt = box.get("w")
        except urllib.error.HTTPError as e:
            if e.code == 409:  # no voice yet: the answer is still shown
                return "Turn on Ju's voice in JuSpeakUp → Ask Ju"
            raise
        finally:
            self.level = 0.0
        return clean[:60]

    def _fetch(self, sentence: str) -> bytes:
        return self._post("/api/speak", {"text": sentence, "voice": self.voice})

    def _play(self, wav: bytes | None) -> None:
        if not wav:
            return
        import sounddevice as sd

        with wave.open(io.BytesIO(wav)) as w:
            rate = w.getframerate()
            audio = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768
        pos = 0
        block = rate // 30

        def cb(out, frames, t, status):
            nonlocal pos
            chunk = audio[pos:pos + frames]
            out[: len(chunk), 0] = chunk
            out[len(chunk):, 0] = 0
            pos += frames
            self.level = float(min(1.0, np.abs(chunk).max() * 2.2)) if len(chunk) else 0.0
            if pos >= len(audio) or self._stop.is_set():
                raise sd.CallbackStop

        done = threading.Event()
        with sd.OutputStream(samplerate=rate, channels=1, dtype="float32", blocksize=block, callback=cb,
                             finished_callback=done.set):
            done.wait(len(audio) / rate + 2)
