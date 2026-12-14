"""Ask the floating Ju a question out loud.

Hold the dictation hotkey and start with "Ju, ...": instead of typing the words,
Ju looks through your recordings (the local JuSpeakUp page does the searching
and answering) and says the answer in its own voice. Everything stays on this
computer: the bubble talks only to JuSpeakUp on localhost.
"""

from __future__ import annotations

import io
import json
import re
import threading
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


class Asker:
    """Asks the JuSpeakUp server and plays the spoken answer through the speakers."""

    def __init__(self, base_url: str, voice: str = "") -> None:
        self.base = base_url.rstrip("/")
        self.voice = voice
        self.level = 0.0       # 0..1, for Ju's mouth
        self.answer = ""       # shown beside the bubble while Ju talks
        self._stop = threading.Event()

    def _post(self, path: str, body: dict, timeout: float = 120):
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = r.read()
            return data if r.headers.get_content_type() == "audio/wav" else json.loads(data)

    def stop(self) -> None:
        self._stop.set()

    def ask(self, question: str, set_state) -> str:
        """Answer `question` out loud. `set_state(state, message)` updates the bubble."""
        self._stop.clear()
        set_state("working", "Thinking...")
        try:
            a = self._post("/api/ask", {"question": question})
        except urllib.error.HTTPError as e:
            msg = json.loads(e.read() or b"{}").get("detail") or str(e)
            return self._say_only(f"Sorry, I can't answer right now. {msg}", set_state)
        except OSError:
            return self._say_only("", set_state, "Open JuSpeakUp first, then ask me again.")
        text = a.get("answer", "").strip() or "I couldn't find anything about that in your recordings."
        return self._say_only(text, set_state)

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
