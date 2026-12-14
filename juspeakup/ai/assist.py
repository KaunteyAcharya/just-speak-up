"""Meeting summaries and "ask your vault" answers, using the local language model.

Both are written to stay faithful to what was said: the model only sees the
transcript (or the retrieved passages), is told not to add anything, and every
answer cites the passages it used so you can click through and listen.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from juspeakup.ai.semantic import Passage

PART_WORDS = 2200  # one map step; fits a 4B model's 8k context with room for output

SUMMARY_SYSTEM = (
    "You summarize transcripts of the user's own recordings (meetings, notes, calls). "
    "Use only what is in the transcript; never invent names, numbers, dates or decisions. "
    "Transcripts come from speech recognition and may contain misheard words: do not repeat "
    "obvious errors as facts. Write in the transcript's language. Use Markdown."
)

SUMMARY_FORMAT = (
    "Use exactly this Markdown layout, keeping the bold headings; drop a section only if "
    "it would be empty:\n\n"
    "<2-4 sentences on what this was about>\n\n"
    "**Key points**\n- ...\n\n"
    "**Decisions**\n- ...\n\n"
    "**Action items**\n- [ ] Who: what (when)\n\n"
    "No other headings and no preamble. Do not repeat decisions or action items under key points."
)

NOTES_PROMPT = (
    "This is part {i} of {n} of a longer transcript. Write dense bullet notes of everything "
    "important in it: topics, facts, numbers, names, decisions, tasks with owners and dates. "
    "Only what is said. No preamble.\n\n---\n{text}"
)


def _split_words(text: str, size: int) -> list[str]:
    words = text.split()
    return [" ".join(words[i : i + size]) for i in range(0, len(words), size)] or [""]


def summarize_text(text: str, llm, *, title: str = "", progress=None) -> str:
    """Summary of any length of transcript (map-reduce over parts when it is long)."""
    text = text.strip()
    if len(text.split()) < 25:
        return text  # nothing to condense
    parts = _split_words(text, PART_WORDS)
    head = f"Title: {title}\n" if title else ""
    if len(parts) == 1:
        return llm.ask(SUMMARY_SYSTEM, f"{SUMMARY_FORMAT}\n\n{head}Transcript:\n---\n{text}", max_tokens=900)
    notes = []
    for i, part in enumerate(parts, 1):
        if progress:
            progress(i, len(parts) + 1)
        notes.append(llm.ask(SUMMARY_SYSTEM, NOTES_PROMPT.format(i=i, n=len(parts), text=part), max_tokens=700))
    if progress:
        progress(len(parts) + 1, len(parts) + 1)
    joined = "\n\n".join(f"Notes on part {i}:\n{n}" for i, n in enumerate(notes, 1))
    return llm.ask(
        SUMMARY_SYSTEM,
        f"{SUMMARY_FORMAT}\n\nThese are notes taken in order on one long recording.\n{head}\n{joined}",
        max_tokens=1100,
    )


def summarize_entry(vault, entry_id: str, llm, progress=None) -> str:
    """Summarize an entry and save the summary into its .json and .md files."""
    e = vault.load(entry_id)
    s = summarize_text(e.text, llm, title=e.title, progress=progress)
    vault.update(entry_id, summary=s)
    return s


TOPIC_FORMAT = (
    "These are separate recordings by the same person, in date order, that all touch on "
    "\"{topic}\". They are scattered: each one may also talk about other things. Write one clean "
    "summary of everything about \"{topic}\" only, ignoring unrelated parts. Use exactly this "
    "Markdown layout, keeping the bold headings; drop a section only if it would be empty. "
    "Start with two to four plain sentences on what {topic} is and where it stands now, then:\n\n"
    "**Key points**\n- ...\n\n"
    "**Decisions**\n- ...\n\n"
    "**Open to-dos**\n- [ ] ...\n\n"
    "**Ideas and questions**\n- ...\n\n"
    "**How it developed**\n- <date>: ...\n\n"
    "When later recordings change an earlier plan, say what changed. Only list decisions "
    "that were clearly made. No preamble."
)


def _drop_placeholders(text: str) -> str:
    return re.sub(r"^\s*<[^>\n]{3,120}>\s*\n+", "", text.strip())


def summarize_topic(topic: str, items: list[dict], llm, progress=None) -> str:
    """One summary of a topic from many scattered recordings (dated, oldest first)."""
    from datetime import datetime as _dt

    blocks = [f"[{_dt.fromisoformat(x['created']).strftime('%a %d %b %Y %H:%M')}]\n{x['text'].strip()}"
              for x in items if x.get("text", "").strip()]
    if not blocks:
        return ""
    fmt = TOPIC_FORMAT.format(topic=topic)
    text = "\n\n".join(blocks)
    parts, cur = [], []
    for b in blocks:  # keep each recording whole inside one part
        if cur and len(" ".join(cur + [b]).split()) > PART_WORDS:
            parts.append("\n\n".join(cur))
            cur = []
        cur.append(b)
    parts.append("\n\n".join(cur))
    if len(parts) == 1:
        return _drop_placeholders(llm.ask(SUMMARY_SYSTEM, f"{fmt}\n\nRecordings:\n---\n{text}", max_tokens=1100))
    notes = []
    for i, part in enumerate(parts, 1):
        if progress:
            progress(i, len(parts) + 1)
        notes.append(llm.ask(SUMMARY_SYSTEM,
                             f"These are dated recordings, part {i} of {len(parts)}. Write dense dated bullet notes of "
                             f"everything said about \"{topic}\" only: facts, decisions, tasks, ideas, changes "
                             f"of plan. Skip anything else. No preamble.\n\n---\n{part}",
                             max_tokens=700))
    if progress:
        progress(len(parts) + 1, len(parts) + 1)
    joined = "\n\n".join(f"Notes, part {i}:\n{n}" for i, n in enumerate(notes, 1))
    return _drop_placeholders(llm.ask(
        SUMMARY_SYSTEM, f"{fmt}\n\nThese are dated notes taken in order from the recordings.\n\n{joined}", max_tokens=1200))


# ---------- ask ----------

ASK_SYSTEM = (
    "You answer questions about the user's own voice recordings, using ONLY the numbered "
    "excerpts provided. Each excerpt shows when it was recorded. The user is the speaker. "
    "Cite excerpts in square brackets after the sentence that uses them, like [2] or [1][3]. "
    "If the excerpts do not contain the answer, say you couldn't find it in the recordings. "
    "Never invent details. Excerpts come from speech recognition and may contain misheard "
    "words. Answer concisely in the question's language. Today is {today}."
)


@dataclass
class Answer:
    text: str
    sources: list[Passage] = field(default_factory=list)
    cited: list[int] = field(default_factory=list)  # 1-based excerpt numbers used


def time_filter(question: str, now: datetime | None = None) -> tuple[datetime | None, datetime | None]:
    """Rough date range from words like 'today', 'yesterday', 'last week', 'this month'."""
    now = now or datetime.now()
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    q = question.lower()
    if "yesterday" in q:
        return day - timedelta(days=1), day
    if "today" in q:
        return day, None
    if "last week" in q:
        start = day - timedelta(days=day.weekday() + 7)
        return start, start + timedelta(days=7)
    if "this week" in q:
        return day - timedelta(days=day.weekday()), None
    if "last month" in q:
        first = day.replace(day=1)
        prev = (first - timedelta(days=1)).replace(day=1)
        return prev, first
    if "this month" in q:
        return day.replace(day=1), None
    m = re.search(r"(?:last|past)\s+(\d+)\s+days?", q)
    if m:
        return day - timedelta(days=int(m.group(1))), None
    return None, None


CONDENSE_SYSTEM = (
    "Rewrite the user's latest follow-up question as one standalone question that makes sense "
    "without the conversation (replace 'it', 'that', 'she' and so on with what they refer to). "
    "Output only the rewritten question."
)


def standalone_question(question: str, history: list[dict], llm) -> str:
    """Turn a follow-up ('and what did Neha say?') into a full question for searching."""
    if not history:
        return question
    convo = "\n".join(f"{m['role'].capitalize()}: {m['content'][:600]}" for m in history[-6:])
    try:
        q = llm.ask(CONDENSE_SYSTEM, f"Conversation:\n{convo}\n\nFollow-up: {question}", max_tokens=80).strip()
    except Exception:  # noqa: BLE001 - fall back to searching with the raw question
        return question
    return q.strip('"') if 3 <= len(q) <= 400 else question


def answer(
    question: str,
    sem,
    llm,
    *,
    k: int = 8,
    tags: list[str] | None = None,
    now: datetime | None = None,
    history: list[dict] | None = None,
    name: str = "",
    about: str = "",
) -> Answer:
    """Retrieve the best passages and answer from them, with citations.

    ``history`` is the chat so far ([{role: user|assistant, content}]), so
    follow-up questions work.
    """
    prep = _prepare(question, sem, llm, k=k, tags=tags, now=now, history=history, name=name, about=about)
    if isinstance(prep, Answer):
        return prep
    messages, passages = prep
    return _finish(llm.chat(messages, max_tokens=700), passages)


SPOKEN = ("\n\nThis answer will be spoken out loud: reply in at most three short sentences, plain words, "
          "no lists or headings. Still put the [n] numbers after facts.")


def answer_stream(question: str, sem, llm, **kw):
    """Like answer(), but yields the text in pieces as the model writes it, then the full Answer.

    Yields ("text", piece) any number of times, then ("done", Answer). With spoken=True the
    reply is kept short, for Ju to say out loud.
    """
    spoken = kw.pop("spoken", False)
    if spoken:
        kw.setdefault("k", 5)  # fewer excerpts: a short spoken answer needs less, and starts sooner
    prep = _prepare(question, sem, llm, **kw)
    if isinstance(prep, Answer):
        yield ("text", prep.text)
        yield ("done", prep)
        return
    messages, passages = prep
    if spoken:
        messages[0] = {"role": "system", "content": messages[0]["content"] + SPOKEN}
    parts = []
    for piece in llm.chat_stream(messages, max_tokens=220 if spoken else 700):
        parts.append(piece)
        yield ("text", piece)
    yield ("done", _finish("".join(parts).strip(), passages))


def _finish(text: str, passages) -> Answer:
    cited = sorted({int(n) for n in re.findall(r"\[(\d+)\]", text) if 1 <= int(n) <= len(passages)})
    return Answer(text, passages, cited)


def _prepare(question, sem, llm, *, k=8, tags=None, now=None, history=None, name="", about=""):
    """Everything before the model writes: an early Answer, or (messages, passages)."""
    history = [m for m in (history or []) if m.get("role") in ("user", "assistant") and m.get("content")]
    if is_small_talk(question) or name_from(question):
        return Answer(chat_reply(question, llm, name=name, about=about, now=now, history=history))
    search_q = standalone_question(question, history, llm)
    since, until = time_filter(search_q, now)
    passages = sem.search(search_q, k=k, since=since, until=until, tags=tags)
    if not passages and (since or until):
        passages = sem.search(search_q, k=k, tags=tags)  # the date words may not have been a filter
    if not passages:
        return Answer("I couldn't find anything about that in your recordings.")
    excerpts = "\n\n".join(
        f"[{i}] ({p.created.strftime('%a %d %b %Y, %H:%M')}"
        + (f', "{p.title}"' if p.title else "")
        + f")\n{p.text}"
        for i, p in enumerate(passages, 1)
    )
    today = (now or datetime.now()).strftime("%A %d %B %Y")
    messages = [{"role": "system", "content": ASK_SYSTEM.format(today=today)}]
    for m in history[-6:]:
        messages.append({"role": m["role"], "content": m["content"][:1500]})
    messages.append({"role": "user", "content": f"Excerpts:\n\n{excerpts}\n\nQuestion: {question}"})
    return messages, passages


# ---------- small talk ----------
# Greetings, "who are you", "what's my name" and so on don't need your recordings.
# Ju answers those itself, warmly and briefly, and never makes up anything about
# your past (that only ever comes from recordings, with sources).

_SMALL_TALK = re.compile(
    r"^\s*(?:(?:hi|hello|hey|yo|hiya|good\s+(?:morning|afternoon|evening|night)|namaste|thanks?|thank\s+you|"
    r"bye|goodbye|see\s+you|good\s+job|well\s+done|nice|cool|awesome)\b"
    r"|.*\b(?:how\s+are\s+you|how'?s\s+it\s+going|what'?s\s+up|what\s+are\s+you\s+(?:doing|up\s+to)|"
    r"who\s+are\s+you|what\s+are\s+you|what\s+can\s+you\s+do|what\s+is\s+your\s+name|what'?s\s+your\s+name|"
    r"your\s+name|my\s+name|who\s+am\s+i|do\s+you\s+know\s+me|call\s+me\b|how\s+old\s+am\s+i|"
    r"what\s+do\s+i\s+(?:like|love|hate|dislike|enjoy)|what\s+do\s+you\s+know\s+about\s+me|tell\s+me\s+about\s+me|"
    r"tell\s+me\s+a\s+joke|a\s+joke|make\s+me\s+(?:laugh|smile)|"
    r"what\s+time\s+is\s+it|what'?s\s+the\s+time|what\s+day\s+is\s+(?:it|today)|what'?s\s+the\s+date|today'?s\s+date|"
    r"are\s+you\s+(?:there|listening|awake|real|happy|ok|okay)|i\s+love\s+you|you'?re\s+(?:cute|great|awesome|funny))\b)",
    re.I,
)
_NAME = re.compile(r"\b(?:my\s+name\s+is|my\s+name'?s|call\s+me|i'?m\s+called)\s+([A-Za-z][A-Za-z'\-]{1,30}(?:\s+[A-Z][A-Za-z'\-]{1,30})?)", re.I)
_NOT_NAMES = {"not", "just", "so", "very", "really", "going", "the", "a", "an", "back", "fine", "good", "here"}

JU_SYSTEM = (
    "You are Ju, a small, friendly, round helper who lives on the user's computer inside JuSpeakUp. "
    "You turn their speech into text and remember their recordings, all offline on this device. "
    "Talk like a warm friend: short (one or two sentences), playful, never cheesy, no emojis, no Markdown. "
    "If asked for a joke, tell exactly one short, clean joke. "
    "{name_line} Right now: {now}. {about} "
    "If they told you things about themselves (above), use them naturally when it fits; never invent more. "
    "Never claim to remember anything about the user's past or plans: that comes only from their "
    "recordings, which you search when they ask about them. If they ask about something they said "
    "or did, tell them to ask you about it directly, like 'Ju, what did I decide about ...'."
)


def is_small_talk(question: str) -> bool:
    return bool(_SMALL_TALK.match(question or ""))


def name_from(text: str) -> str | None:
    """'my name is Kauntey' -> 'Kauntey'."""
    m = _NAME.search(text or "")
    if not m:
        return None
    name = m.group(1).strip(" .,'-")
    if name.split()[0].lower() in _NOT_NAMES:
        return None
    return " ".join(w[:1].upper() + w[1:] for w in name.split())


def chat_reply(question: str, llm, *, name: str = "", about: str = "", now: datetime | None = None,
               history: list[dict] | None = None) -> str:
    now = now or datetime.now()
    name_line = (f"The user's name is {name}; use it now and then, not every time."
                 if name else "You don't know the user's name yet; if it fits, ask what you should call them.")
    system = JU_SYSTEM.format(name_line=name_line, now=now.strftime("%A %d %B %Y, %H:%M"), about=about)
    messages = [{"role": "system", "content": system}]
    for m in (history or [])[-4:]:
        messages.append({"role": m["role"], "content": m["content"][:800]})
    messages.append({"role": "user", "content": question})
    return tidy_reply(llm.chat(messages, max_tokens=120))


def tidy_reply(text: str, max_sentences: int = 3) -> str:
    """Ju speaks this: no emojis or Markdown, and short."""
    t = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]", "", text)
    t = re.sub(r"[*_`#]+", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    parts = re.split(r"(?<=[.!?])\s+", t)
    return " ".join(parts[:max_sentences]).strip()
