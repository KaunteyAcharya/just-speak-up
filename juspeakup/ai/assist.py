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
) -> Answer:
    """Retrieve the best passages and answer from them, with citations.

    ``history`` is the chat so far ([{role: user|assistant, content}]), so
    follow-up questions work.
    """
    history = [m for m in (history or []) if m.get("role") in ("user", "assistant") and m.get("content")]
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
    text = llm.chat(messages, max_tokens=700)
    cited = sorted({int(n) for n in re.findall(r"\[(\d+)\]", text) if 1 <= int(n) <= len(passages)})
    return Answer(text, passages, cited)
