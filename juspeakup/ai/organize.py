"""Organize recordings automatically: projects you name out loud, and topic chips.

Projects: say it in the first few seconds, e.g. "I'm saying this for the FFP
project" or "Project Phoenix: ...", and the recording gets the tag
``project:FFP``. This is plain pattern matching, no AI needed.

Topics: the local AI reads a recording and picks 1-3 short, specific topics
("Launch date", "User testing budget"), reusing topics you already have so
they group well. They are stored as ``topic:...`` tags.
"""

from __future__ import annotations

import json
import re

PROJECT_PREFIX = "project:"
TOPIC_PREFIX = "topic:"

_NAME = r"((?:[\w.&'-]+\s+){0,3}?[\w.&'-]+)"
_PROJECT_PATTERNS = [
    # "... for the FFP project", "this is about Phoenix project"
    re.compile(rf"\b(?:for|about|on|regarding|re)\s+(?:the\s+|our\s+|my\s+|a\s+)?{_NAME}\s+project\b", re.I),
    # "... for project FFP", "project: Phoenix" (later words only if Capitalized)
    re.compile(r"\bfor\s+(?:the\s+)?project\s+(?:called\s+|named\s+)?([\w.&'-]+(?:\s+[\w.&'-]+){0,2})", re.I),
    re.compile(r"^\W*project\s*[:,-]?\s+(?:called\s+|named\s+)?([\w.&'-]+(?:\s+[\w.&'-]+){0,2})", re.I),
]
_STOP = {"this", "that", "the", "a", "an", "my", "our", "new", "same", "whole", "big", "next", "is", "was", "it"}


def _tidy_name(raw: str) -> str | None:
    name = raw.strip(" .,:;-'\"")
    # spelled-out letters from speech recognition: "F F P", "F.F.P." -> "FFP"
    if re.fullmatch(r"(?:[A-Za-z][.\s]*){2,6}", name) and re.search(r"[.\s]", name):
        name = re.sub(r"[.\s]", "", name)
    words = name.split()
    while words and words[0].lower() in _STOP:
        words.pop(0)
    if not words or len(words) > 4:
        return None
    name = " ".join(words)
    if len(name) < 2:
        return None
    if len(name) <= 4 and " " not in name:
        return name.upper()
    if name.islower():
        name = name.title()
    return name


def detect_project(text: str, head_words: int = 30) -> str | None:
    """Project name if the speaker announced one at the start, else None."""
    head = " ".join(text.split()[:head_words])
    for pat in _PROJECT_PATTERNS:
        m = pat.search(head)
        if m:
            raw = m.group(1)
            if pat is not _PROJECT_PATTERNS[0]:  # keep only the first word plus Capitalized followers
                ws = re.split(r"[,.:;!?]\s", raw + " ")[0].split()
                keep = ws[:1]
                for w in ws[1:]:
                    if not w[:1].isupper():
                        break
                    keep.append(w)
                raw = " ".join(keep)
            name = _tidy_name(raw)
            if name:
                return name
    return None


def project_tag(text: str) -> str | None:
    p = detect_project(text)
    return PROJECT_PREFIX + p if p else None


# ---------- topics (local AI) ----------

TOPIC_SYSTEM = (
    "You label voice recordings with topics so they can be browsed later. Read the transcript "
    "and give 1 to 3 topics that are specific to what it is about: names of projects, products, "
    "people, places, events or concrete subjects (for example 'Launch date', 'Payment bugs', "
    "'Goa trip', 'Blog idea'). Never use vague categories like Work, Personal, Health, Ideas, "
    "Meeting or Notes. Each topic is 1 to 3 words in Title Case. Reuse a topic from the "
    "existing list when it fits, spelled exactly the same. Output only a JSON array of strings."
)


def suggest_topics(text: str, llm, existing: list[str] | None = None, max_words: int = 1500) -> list[str]:
    """1-3 specific topics for a transcript (empty list if the model gives nothing usable)."""
    words = text.split()
    if len(words) < 8:
        return []
    known = ", ".join((existing or [])[:60]) or "(none yet)"
    out = llm.ask(
        TOPIC_SYSTEM,
        f"Existing topics: {known}\n\nTranscript:\n{' '.join(words[:max_words])}",
        max_tokens=60,
    )
    m = re.search(r"\[.*?\]", out, re.S)
    try:
        items = json.loads(m.group(0)) if m else []
    except json.JSONDecodeError:
        items = [s for s in re.split(r"[,\n]", out.strip("[] \n")) if s.strip()]
    by_lower = {e.lower(): e for e in existing or []}
    topics: list[str] = []
    for it in items:
        t = re.sub(r"\s+", " ", str(it)).strip(" \"'.#-")
        if not t or len(t) > 40 or len(t.split()) > 4:
            continue
        t = by_lower.get(t.lower(), t)
        if t.lower() in {"work", "personal", "health", "ideas", "meeting", "notes", "general", "misc"}:
            continue
        if t not in topics:
            topics.append(t)
    return topics[:3]


def tag_topics(vault, entry_id: str, llm, existing: list[str] | None = None) -> list[str]:
    """Add topic tags to an entry (replacing earlier AI topics). Returns the topics."""
    e = vault.load(entry_id)
    projects = {t[len(PROJECT_PREFIX):].lower() for t in e.tags if t.startswith(PROJECT_PREFIX)}
    topics = [
        t for t in suggest_topics(e.text, llm, existing)
        if re.sub(r"\s*project$", "", t.lower()) not in projects  # the project already has its chip
    ]
    tags = [t for t in e.tags if not t.startswith(TOPIC_PREFIX)] + [TOPIC_PREFIX + t for t in topics]
    if not topics:
        tags.append(TOPIC_PREFIX.rstrip(":"))  # marker: looked at, nothing specific (hidden in the UI)
    vault.update(entry_id, tags=tags)
    return topics


def needs_topics(tags: list[str]) -> bool:
    return not any(t.startswith(TOPIC_PREFIX) or t == TOPIC_PREFIX.rstrip(":") for t in tags)
