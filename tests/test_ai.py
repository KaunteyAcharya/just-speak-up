"""Dictation, local-AI summaries and ask-your-vault, with fake engines and a fake LLM."""

from __future__ import annotations

import time
from datetime import datetime

import numpy as np
import pytest

from juspeakup.ai.assist import answer, summarize_entry, summarize_text, time_filter
from juspeakup.ai.llm import LLM
from juspeakup.ai.semantic import SemanticIndex, chunk_segments
from juspeakup.dictate.agent import Dictator
from juspeakup.dictate.cleanup import basic_cleanup, clean, llm_cleanup
from juspeakup.dictate.hotkey import HoldDetector, parse_hotkey
from juspeakup.engines.base import Segment, Transcript
from juspeakup.search.index import Index
from juspeakup.storage.vault import Vault

# ---------------- fakes ----------------

TOPICS = ["budget", "money", "holiday", "travel", "code", "python"]


class FakeLLM:
    """Embeds by topic words; chat echoes a canned reply and records prompts."""

    model, embed_model = "fake", "fake-embed"

    def __init__(self, reply="Answer [1]."):
        self.reply, self.prompts = reply, []

    def status(self):
        return {"ok": True, "models": [], "missing": [], "error": None}

    def ask(self, system, user, **kw):
        self.prompts.append(user)
        return self.reply(user) if callable(self.reply) else self.reply

    def chat(self, messages, **kw):
        return self.ask(messages[0]["content"], messages[-1]["content"], **kw)

    def embed(self, texts, query=False):
        def vec(t):
            t = t.lower()
            v = np.array([t.count(w) for w in TOPICS], np.float32)
            v[0] += v[1]  # "money" means budget
            v[1] += v[0]
            v[2] += v[3]
            return v + 1e-3
        m = np.stack([vec(t) for t in texts])
        return m / np.linalg.norm(m, axis=1, keepdims=True)


def tr(*texts, start=0.0):
    segs, t = [], start
    for x in texts:
        segs.append(Segment(x, t, t + 2, 0.9, "en"))
        t += 2
    return Transcript(segs, "fake", t, "en")


# ---------------- cleanup ----------------


def test_basic_cleanup_drops_fillers_keeps_words():
    assert basic_cleanup("um so I think, uh, we should go") == "So I think, we should go"
    assert basic_cleanup("Umbrella and hummus") == "Umbrella and hummus"
    assert basic_cleanup("  uh ") == ""


def test_llm_cleanup_guards_against_answers():
    long_answer = FakeLLM("Paris is the capital of France. It has many museums, cafés and a famous tower.")
    assert llm_cleanup("what is the capital of france", long_answer) == "What is the capital of france"
    good = FakeLLM("Let's move the meeting to Thursday at 3.")
    assert llm_cleanup("um let's move the meeting to friday no thursday at 3", good) == "Let's move the meeting to Thursday at 3."

    class Broken(FakeLLM):
        def chat(self, *a, **k):
            raise RuntimeError("down")
    assert llm_cleanup("uh hello there friend", Broken()) == "Hello there friend"
    assert clean(" raw  text ", "off") == "raw  text"


# ---------------- hotkey ----------------


def test_parse_hotkey():
    assert parse_hotkey("Ctrl+Alt") == [{"ctrl", "ctrl_l", "ctrl_r"}, {"alt", "alt_l", "alt_r", "alt_gr"}]
    assert parse_hotkey("ctrl_r") == [{"ctrl_r"}]
    assert parse_hotkey("win+f9") == [{"cmd", "cmd_l", "cmd_r"}, {"f9"}]
    with pytest.raises(ValueError):
        parse_hotkey("+")


def make_det(spec="ctrl+alt"):
    ev, now = [], [0.0]
    det = HoldDetector(spec, lambda: ev.append("start"), lambda: ev.append("stop"), lambda: ev.append("cancel"),
                       clock=lambda: now[0])
    return det, ev, now


def test_hold_to_talk_start_stop():
    det, ev, now = make_det()
    det.press("ctrl_l")
    assert ev == []
    det.press("alt_l")
    det.press("alt_l")  # key repeat
    assert ev == ["start"]
    now[0] = 2.0
    det.release("alt_l")
    det.release("ctrl_l")
    assert ev == ["start", "stop"]


def test_shortcut_and_short_tap_cancel():
    det, ev, now = make_det()
    det.press("ctrl_l"); det.press("alt_l"); det.press("t")  # Ctrl+Alt+T is a shortcut
    assert ev == ["start", "cancel"]
    det.release("t"); det.release("alt_l"); det.release("ctrl_l")
    det.press("ctrl_l"); det.press("c"); det.press("alt_l")  # spoiled hold never starts
    assert ev == ["start", "cancel"]
    det.release("c"); det.release("alt_l"); det.release("ctrl_l")
    det.press("ctrl_r"); det.press("alt_gr"); now[0] += 0.1; det.release("alt_gr")  # too short
    assert ev[-2:] == ["start", "cancel"]


def test_single_key_hotkey():
    det, ev, now = make_det("ctrl_r")
    det.press("ctrl_l")
    assert ev == []
    det.press("ctrl_r"); now[0] = 1; det.release("ctrl_r")
    assert ev == ["start", "stop"]


# ---------------- dictator ----------------


class WordEngine:
    def transcribe(self, audio, **kw):
        return tr("um hello world")


def test_dictator_types_and_saves(tmp_path):
    typed, saved = [], []
    d = Dictator(engine_loader=WordEngine, output=typed.append, save=lambda t, a: saved.append(t.text))
    for _ in range(100):
        if d.state == "idle":
            break
        time.sleep(0.01)
    assert d.process(np.zeros(16000, np.float32)) == "Hello world"
    assert typed == ["Hello world "]
    assert saved == ["um hello world"]
    assert d.process(np.zeros(100, np.float32)) == ""  # too short to be speech


def test_dictator_waits_for_hotkey_release():
    typed, held = [], [True]
    d = Dictator(engine_loader=WordEngine, output=typed.append)
    d.keys_held = lambda: held[0]
    import threading

    threading.Timer(0.2, lambda: held.__setitem__(0, False)).start()
    t0 = time.monotonic()
    d.process(np.zeros(16000, np.float32))
    assert time.monotonic() - t0 >= 0.15 and typed


# ---------------- summaries ----------------


def test_summarize_short_and_long(monkeypatch):
    llm = FakeLLM("**Key points**\n- a")
    assert summarize_text("too short to summarize", llm) == "too short to summarize"
    text = " ".join(["word"] * 100)
    assert summarize_text(text, llm).startswith("**Key points**")
    assert len(llm.prompts) == 1
    monkeypatch.setattr("juspeakup.ai.assist.PART_WORDS", 40)
    llm2 = FakeLLM("notes")
    summarize_text(text, llm2)
    assert len(llm2.prompts) == 4  # 3 parts + 1 combine
    assert "notes taken in order" in llm2.prompts[-1]


def test_summary_saved_to_entry(tmp_path):
    v = Vault(tmp_path)
    e = v.save(tr(*["We agreed the budget is ten thousand."] * 5))
    summarize_entry(v, e.id, FakeLLM("Budget agreed."))
    e2 = v.load(e.id)
    assert e2.summary == "Budget agreed." and e2.segments == e.segments
    assert "## Summary" in v.paths(e.id)["md"].read_text(encoding="utf-8")


# ---------------- semantic search + ask ----------------


def test_chunk_segments_overlap():
    segs = [{"text": " ".join(["w"] * 40), "start": i, "end": i + 1} for i in range(5)]
    ch = chunk_segments(segs, max_words=90)
    assert [(c[0], c[1]) for c in ch] == [(0, 2), (1, 3), (2, 4), (3, 5)]
    assert chunk_segments([]) == []


def vault_with_topics(tmp_path):
    v = Vault(tmp_path / "vault")
    v.save(tr("We need to cut the budget for next quarter."), created=datetime(2026, 12, 1, 10))
    v.save(tr("I booked travel for the holiday in Goa."), created=datetime(2026, 12, 5, 10))
    v.save(tr("Refactor the python code tomorrow."), created=datetime(2026, 12, 12, 10))
    return v


def test_semantic_finds_by_meaning(tmp_path):
    v = vault_with_topics(tmp_path)
    sem = SemanticIndex(Index(v, tmp_path / "i.sqlite"), FakeLLM())
    assert sem.sync() == 3 and sem.sync() == 0
    hits = sem.search("how much money do we have", k=1)
    assert "budget" in hits[0].text
    hits = sem.search("Goa", k=1)  # keyword-only match still wins
    assert "Goa" in hits[0].text
    # editing an entry re-embeds it; deleting removes it
    eid = hits[0].id
    v.update(eid, text="Now about python code.")
    assert sem.sync() == 1
    v.delete(eid)
    sem.sync()
    assert all(h.id != eid for h in sem.search("holiday", k=5))


def test_ask_cites_sources(tmp_path):
    v = vault_with_topics(tmp_path)
    sem = SemanticIndex(Index(v, tmp_path / "i.sqlite"), FakeLLM())
    llm = FakeLLM("You said to cut the budget [1].")
    a = answer("what did I say about money?", sem, llm, k=2)
    assert a.cited == [1] and "budget" in a.sources[0].text
    assert "[1] (Tue 01 Dec 2026" in llm.prompts[0]


def test_time_filter():
    now = datetime(2026, 12, 13, 15)  # a Sunday
    assert time_filter("what did I say yesterday", now) == (datetime(2026, 12, 12), datetime(2026, 12, 13))
    assert time_filter("last week's plans", now) == (datetime(2026, 11, 30), datetime(2026, 12, 7))
    assert time_filter("past 3 days", now)[0] == datetime(2026, 12, 10)
    assert time_filter("the budget", now) == (None, None)


def test_llm_status_without_server():
    st = LLM(url="http://127.0.0.1:9").status()
    assert st["ok"] is False and st["error"]


def test_llm_strips_reasoning(monkeypatch):
    llm = LLM(model="qwen3:4b-instruct")
    monkeypatch.setattr(llm, "_post", lambda path, body: {"message": {"content": "<think>hmm</think>\nHello."}})
    assert llm.chat([{"role": "user", "content": "hi"}]) == "Hello."
    monkeypatch.setattr(llm, "_post", lambda path, body: {"message": {"content": "reasoning...</think>Done."}})
    assert llm.chat([{"role": "user", "content": "hi"}]) == "Done."


# ---------------- web ----------------


def test_web_dictate_summarize_ask(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from juspeakup.config import Config
    from juspeakup.web.app import create_app

    monkeypatch.setenv("JUSPEAKUP_HOME", str(tmp_path / "home"))
    cfg = Config(vault=str(tmp_path / "vault"), keep_audio=False, auto_topics=False)

    class E:
        name = "fake"

        def transcribe(self, audio, **kw):
            return tr("um the budget is ten thousand")

    llm = FakeLLM(lambda user: "Summary." if "Transcript" in user or "transcript" in user else "It is ten thousand [1].")
    c = TestClient(create_app(cfg, engine_loader=lambda: E(), key="k", llm=llm))
    for _ in range(100):
        if c.get("/api/status").json().get("state") == "ready":
            break
        time.sleep(0.02)
    import io
    import wave

    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
        w.writeframes((np.random.default_rng(0).normal(0, 3000, 16000)).astype("<i2").tobytes())
    r = c.post("/api/dictate", files={"file": ("d.wav", buf.getvalue(), "audio/wav")}, data={"save": "true"})
    assert r.status_code == 200, r.text
    assert r.json()["text"] == "The budget is ten thousand"
    eid = r.json()["id"]
    assert c.get(f"/api/entries/{eid}").json()["tags"] == ["dictation"]

    r = c.post(f"/api/entries/{eid}/summarize")
    assert r.status_code == 200 and r.json()["summary"]
    r = c.post("/api/ask", json={"question": "how much is the budget?"})
    assert r.status_code == 200
    assert r.json()["cited"] == [1] and r.json()["sources"][0]["id"] == eid

    assert c.get("/dictate").status_code == 200
    assert c.get("/manifest.webmanifest").json()["start_url"] == "/dictate"
    assert c.get("/sw.js").status_code == 200
    assert c.post("/api/ask", json={"question": " "}).status_code == 400


def test_talk_mode_answers_typing_mode_types():
    from juspeakup.dictate.askju import question_from

    assert question_from("Ju, when is the launch?") == "When is the launch?"
    assert question_from("Hey Joo what did Arjun promise") == "What did Arjun promise"
    assert question_from("June is the launch month") is None

    class AskEngine:
        def transcribe(self, audio, **kw):
            return tr("Ju, when is the launch?")

    class FakeAsker:
        def __init__(self):
            self.asked = []

        def ask(self, q, set_state):
            self.asked.append(q)
            return "January 27"

        def stop(self):
            pass

    typed, modes, asker = [], [], FakeAsker()
    d = Dictator(engine_loader=AskEngine, output=typed.append, asker=asker, on_mode=modes.append)
    for _ in range(100):
        if d.state == "idle":
            break
        time.sleep(0.01)
    assert d.mode == "type"
    d.process(np.zeros(16000, np.float32))
    assert asker.asked == [] and typed  # typing mode: typed, even when it starts with "Ju"
    d.set_mode("talk")
    assert modes == ["talk"] and d.mode == "talk"
    typed.clear()
    assert d.process(np.zeros(16000, np.float32)) == "January 27"
    assert asker.asked == ["When is the launch?"] and typed == []
    d.set_mode("type")
    d.ask_next = True  # "Ask Ju one question" from the menu
    d.process(np.zeros(16000, np.float32))
    assert len(asker.asked) == 2 and typed == [] and d.ask_next is False
    assert Dictator(engine_loader=AskEngine, mode="talk").mode == "talk"


def test_asker_plays_the_answer(monkeypatch):
    from juspeakup.ai.voice import to_wav
    from juspeakup.dictate import askju

    a = askju.Asker("http://x")
    calls, played, states = [], [], []

    def post(path, body, timeout=120):
        calls.append(path)
        return to_wav(np.zeros(2400, np.float32), 24000)

    def stream(q):  # the answer arrives in small pieces, as the model writes it
        for piece in ["The launch is on ", "January 27 [1]. Arjun", " books it."]:
            yield {"t": piece}
        yield {"done": True}

    monkeypatch.setattr(a, "_post", post)
    monkeypatch.setattr(a, "_stream", stream)
    monkeypatch.setattr(a, "_play", played.append)
    a.ask("When is the launch?", lambda s, m="": states.append(s))
    assert calls.count("/api/speak") == 2 and len(played) == 2
    assert states == ["working", "speaking"] and a.answer == "The launch is on January 27. Arjun books it."


def test_asker_says_a_line_when_the_answer_is_slow(monkeypatch):
    import time as _t

    from juspeakup.ai.voice import to_wav
    from juspeakup.dictate import askju

    a = askju.Asker("http://x")
    a.FILLER_AFTER = 0.05
    spoken, played = [], []

    def post(path, body, timeout=120):
        spoken.append(body.get("text"))
        return to_wav(np.zeros(240, np.float32), 24000)

    def stream(q):  # the model is slow to start
        _t.sleep(0.4)
        yield {"t": "It is sunny today."}
        yield {"done": True}

    monkeypatch.setattr(a, "_post", post)
    monkeypatch.setattr(a, "_stream", stream)
    monkeypatch.setattr(a, "_play", played.append)
    a.ask("Weather?", lambda s, m="": None)
    assert spoken == [a.CHECKING, "It is sunny today."] and len(played) == 2

    a.cold, spoken[:] = True, []  # not loaded yet: Ju says so straight away
    a.ask("Weather?", lambda s, m="": None)
    assert spoken[0] == a.WAKING

def test_small_talk_and_names():
    from juspeakup.ai.assist import answer, is_small_talk, name_from

    for q in ["Hi Ju", "Good morning!", "What are you doing?", "Who are you", "What's my name?",
              "Tell me a joke", "what time is it", "thanks", "How are you doing today?"]:
        assert is_small_talk(q), q
    for q in ["When is the launch?", "What did Arjun promise about the budget?", "Hindi words I used"]:
        assert not is_small_talk(q), q
    assert name_from("my name is kauntey") == "Kauntey"
    assert name_from("Ju, call me Kay") == "Kay"
    assert name_from("my name is not important") is None

    class Chat:
        def __init__(self):
            self.msgs = None

        def chat(self, messages, **kw):
            self.msgs = messages
            return "Hey Kauntey! Just hanging out at the edge of your screen."

    class NoSearch:
        def search(self, *a, **k):
            raise AssertionError("small talk must not search the recordings")

    llm = Chat()
    a = answer("Hi Ju, what are you doing?", NoSearch(), llm, name="Kauntey", about="The user has 3 recordings saved.")
    assert a.text.startswith("Hey Kauntey") and a.sources == []
    assert "Kauntey" in llm.msgs[0]["content"] and "3 recordings" in llm.msgs[0]["content"]


def test_ju_remembers_your_name(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from juspeakup.config import Config
    from juspeakup.web.app import create_app

    monkeypatch.setenv("JUSPEAKUP_HOME", str(tmp_path))

    class Chat:
        def chat(self, messages, **kw):
            return "Nice to meet you!"

        def status(self):
            return {"ok": True}

    cfg = Config(vault=str(tmp_path / "v"))
    c = TestClient(create_app(cfg=cfg, engine_loader=WordEngine, llm=Chat()))
    assert c.post("/api/ask", json={"question": "Ju, my name is Kauntey"}).json()["answer"] == "Nice to meet you!"
    assert c.get("/api/settings/app").json()["user_name"] == "Kauntey"
    c.put("/api/settings/app", json={"user_name": "Kay"})
    assert cfg.user_name == "Kay"


def test_ju_replies_are_short_and_plain():
    from juspeakup.ai.assist import tidy_reply

    t = tidy_reply("Sure! Why did the computer go to *therapy*? Deep issues. Another one? Want more? 😄")
    assert t == "Sure! Why did the computer go to therapy? Deep issues."


def test_answer_streams_and_keeps_spoken_answers_short():
    from juspeakup.ai.assist import answer_stream

    class Sem:
        def search(self, q, **kw):
            from datetime import datetime

            from juspeakup.ai.semantic import Passage
            return [Passage("e1", datetime(2026, 12, 10), 0.0, 5.0, "We moved the launch to January 27.", "Sync", [])]

    class LLM:
        def chat_stream(self, messages, max_tokens=0, **kw):
            self.system, self.max = messages[0]["content"], max_tokens
            yield from ["The launch ", "is January 27 [1]."]

    llm = LLM()
    out = list(answer_stream("When is the launch?", Sem(), llm, spoken=True))
    assert [v for k, v in out if k == "text"] == ["The launch ", "is January 27 [1]."]
    kind, a = out[-1]
    assert kind == "done" and a.cited == [1] and a.text == "The launch is January 27 [1]."
    assert "spoken out loud" in llm.system and llm.max <= 250


def test_double_click_switches_mode_without_listening():
    """Press, release, press (double), release: only the mode changes; Ju must not start listening."""
    from types import SimpleNamespace

    from juspeakup.dictate.bubble import Bubble

    toggled, scheduled = [], []
    d = SimpleNamespace(mode="type", asker=object(), toggle=lambda: toggled.append(1),
                        set_mode=lambda m: setattr(d, "mode", m))
    b = Bubble.__new__(Bubble)
    b.d, b._moved, b._drag, b._click_job, b._after_double = d, False, None, None, False
    b.root = SimpleNamespace(after=lambda ms, f: scheduled.append(f) or "job", after_cancel=lambda j: scheduled.clear())
    b._show_tip = lambda: None
    b._release(None)   # first click
    b._double(None)    # second press: switch mode, cancel the pending click
    b._release(None)   # second release: must NOT schedule a click
    for f in scheduled:
        f()
    assert d.mode == "talk" and toggled == []


def test_topic_summary_drops_copied_placeholder():
    from juspeakup.ai.assist import summarize_topic

    class L:
        def ask(self, *a, **k):
            return "<2-4 sentences: what x is>\n\nX is a site.\n\n**Key points**\n- a"

    assert summarize_topic("x", [{"created": "2026-12-01T10:00:00", "text": "x talk"}], L()).startswith("X is a site.")


def test_asker_without_a_voice_shows_the_answer(monkeypatch):
    """Talk mode before Ju's voice is downloaded: the answer is shown and the voice is offered, not downloaded."""
    import io
    import json as _json

    from juspeakup.dictate import askju

    a = askju.Asker("http://x")
    offered, posted, states = [], [], []
    a.on_need_voice = lambda: offered.append(True)
    monkeypatch.setattr(askju.urllib.request, "urlopen", lambda *a_, **k: io.BytesIO(_json.dumps({"ready": False}).encode()))
    monkeypatch.setattr(a, "_post", lambda path, body, timeout=0: posted.append(path))
    monkeypatch.setattr(a, "_stream", lambda q: iter([{"t": "You said the EXE file "}, {"t": "was ready [2]."}, {"done": True}]))
    monkeypatch.setattr(askju.time, "time", iter(range(0, 10_000, 100)).__next__)
    out = a.ask("what about the exe?", lambda s, m: states.append(s))
    assert out == "You said the EXE file was ready."
    assert "speaking" in states and "350 MB" in a.answer and "[2]" not in a.answer
    assert offered == [True] and posted == []  # nothing downloaded without a yes
