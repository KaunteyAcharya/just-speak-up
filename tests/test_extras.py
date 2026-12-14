"""Dictation extras, project detection, topics and follow-up questions."""

import numpy as np

from juspeakup.ai.organize import detect_project, needs_topics, suggest_topics
from juspeakup.dictate import extras
from juspeakup.dictate.agent import Dictator
from juspeakup.engines.base import Segment, Transcript


def test_voice_commands():
    f = lambda t: extras.finish(t, dictionary=[], snippets={})  # noqa: E731
    assert f("Hello comma how are you question mark").text == "Hello, how are you?"
    assert f("Dear team, new paragraph. Thanks full stop see you.").text == "Dear team\n\nThanks. See you."
    assert f("Delete that.").action == "undo"
    assert f("Buy milk, eggs, and bread. Make it a bullet list.").text == "- Buy milk\n- Eggs\n- Bread"
    assert f("Call Arjun. Email Priya. Numbered list.").text == "1. Call Arjun\n2. Email Priya"
    assert f("The trial period is long.").text == "The trial period is long."


def test_dictionary_and_snippets(tmp_path):
    p = tmp_path / "dictionary.txt"
    p.write_text("JuSpeakUp\ncube control => kubectl  # mishearing\n\n", encoding="utf-8")
    d = extras.load_dictionary(p)
    assert extras.apply_dictionary("I use ju speak up and Cube Control.", d) == "I use JuSpeakUp and kubectl."
    snips = {"my address": "12 Park Street"}
    assert extras.finish("Insert my address.", dictionary=[], snippets=snips).text == "12 Park Street"
    assert extras.finish("What is my address?", dictionary=[], snippets=snips).action is None


def test_app_styles():
    assert extras.style_for("slack", "") == "casual"
    assert extras.style_for("chrome", "Inbox (3) - Gmail - Google Chrome") == "formal"
    assert extras.style_for("code", "main.py") == "code"
    assert extras.style_for("notepad", "x") == "normal"
    assert extras.apply_style("See you soon.", "casual") == "See you soon"
    assert extras.apply_style("see you soon", "formal") == "see you soon."
    assert extras.apply_style("git status.", "code") == "git status"


def test_whisper_boost():
    quiet = (np.sin(np.linspace(0, 200, 16000)) * 0.005).astype(np.float32)
    loud = extras.boost_quiet(quiet)
    assert np.sqrt(np.mean(loud**2)) > 5 * np.sqrt(np.mean(quiet**2))
    normal = (np.sin(np.linspace(0, 200, 16000)) * 0.3).astype(np.float32)
    assert np.array_equal(extras.boost_quiet(normal), normal)


def test_rewrite_instruction_detection():
    assert extras.looks_like_instruction("Make this shorter.")
    assert extras.looks_like_instruction("translate it to Hindi")
    assert not extras.looks_like_instruction("I think we should meet on Tuesday.")


class _Eng:
    def __init__(self, text):
        self.text = text

    def transcribe(self, audio):
        return Transcript([Segment(self.text, 0, 1)], "fake", 1.0, "en")


def _dictator(text, typed, style=("slack", "")):
    d = Dictator(engine_loader=lambda: _Eng(text), output=typed.append, live=False, app_probe=lambda: style)
    while d.engine is None:
        pass
    d._style = extras.style_for(*style)
    return d


def test_dictator_types_commands_and_history():
    typed = []
    d = _dictator("Sounds good comma see you then.", typed)
    out = d.process(np.zeros(16000, np.float32))
    assert out == "Sounds good, see you then"  # casual: no final full stop
    assert typed == ["Sounds good, see you then "]
    assert list(d.history) == ["Sounds good, see you then"]


def test_project_detection():
    assert detect_project("I am saying this for FFP project. We need the deck.") == "FFP"
    assert detect_project("Uh, this is for the F F P project, okay") == "FFP"
    assert detect_project("Recording this for project Phoenix about the launch") == "Phoenix"
    assert detect_project("Project Atlas: notes from today") == "Atlas"
    assert detect_project("This is for project Blue Harbor. Okay") == "Blue Harbor"
    assert detect_project("We talked about the project timeline") is None
    assert detect_project("Nothing to see here") is None


def test_vault_adds_project_tag(tmp_path):
    from juspeakup.storage.vault import Vault

    v = Vault(tmp_path)
    tr = Transcript([Segment("I'm saying this for the FFP project. Budget is fine.", 0, 3)], "fake", 3.0, "en")
    e = v.save(tr, tags=["dictation"])
    assert e.tags == ["dictation", "project:FFP"]


class _TopicLLM:
    def __init__(self, reply):
        self.reply = reply

    def ask(self, system, user, **kw):
        return self.reply


def test_topics_are_specific_and_reuse_existing():
    text = "We moved the launch date to January twenty seventh because of payment bugs in checkout."
    llm = _TopicLLM('Sure: ["launch date", "Work", "Payment Bugs", "A very long topic name that rambles on"]')
    assert suggest_topics(text, llm, existing=["Launch Date"]) == ["Launch Date", "Payment Bugs"]
    assert suggest_topics("too short", llm) == []
    assert needs_topics(["dictation"]) and not needs_topics(["topic:Launch Date"]) and not needs_topics(["topic"])


def test_follow_up_question_is_rewritten_for_search():
    from datetime import datetime

    from juspeakup.ai.assist import answer
    from juspeakup.ai.semantic import Passage

    seen = {}

    class Sem:
        def search(self, q, **kw):
            seen["q"] = q
            return [Passage("e1", datetime(2026, 1, 5), 0.0, 5.0, "Neha will check the budget.", "", [], 1.0)]

    class LLM:
        def ask(self, system, user, **kw):
            return "What did Neha say about the launch budget?"

        def chat(self, messages, **kw):
            seen["messages"] = messages
            return "She will check the budget [1]."

    history = [{"role": "user", "content": "What about the launch budget?"}, {"role": "assistant", "content": "It is $4,000 [1]."}]
    a = answer("and what did Neha say?", Sem(), LLM(), history=history)
    assert seen["q"] == "What did Neha say about the launch budget?"
    assert [m["role"] for m in seen["messages"]] == ["system", "user", "assistant", "user"]
    assert a.cited == [1]


def test_snippets_work_inside_sentences():
    from juspeakup.dictate.extras import finish

    sn = {"My Portfolio Website": "https://kaunteyacharya.com/"}
    assert finish("My portfolio website.", snippets=sn, dictionary={}).text == "https://kaunteyacharya.com/"
    assert finish("Here is my portfolio website, check it.", snippets=sn, dictionary={}).text == \
        "Here is https://kaunteyacharya.com/, check it."
    assert finish("my portfolio site", snippets=sn, dictionary={}).text != "https://kaunteyacharya.com/"
