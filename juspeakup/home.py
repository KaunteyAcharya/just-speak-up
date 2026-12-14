"""The home page's numbers: today, this week, things Ju heard you promise, what you talk about.

Everything is worked out on this computer from the vault. To-dos and dates come only
from AI summaries (so they are shown only when the AI is set up).
"""

from __future__ import annotations

import json
import re
from collections import Counter
from datetime import date, datetime, timedelta

from juspeakup.paths import config_dir

DICTATION = "dictation"
MONTHS = "january|february|march|april|may|june|july|august|september|october|november|december"
_WHEN = re.compile(rf"\b(?:{MONTHS}|monday|tuesday|wednesday|thursday|friday|saturday|sunday|tomorrow|tonight|"
                   r"next week|next month|end of the (?:week|month)|deadline|due|by \w+day)\b", re.I)
_TODO = re.compile(r"^\s*[-*]\s*\[( |x)\]\s*(.+)$", re.M)
_STOP = set("""I I'm I've I'll I'd The A An And But So Then Also Okay OK Yes No Yeah Hi Hello Hey Thanks This That
These Those It It's We We're We'll You You're They He She My Our Your There Here What When Where Why How Who
Which If Or Not Just Now Well Oh Let Let's Can Could Should Would Will Do Did Does Is Are Was Were Be Been Maybe
First Second Next Last Today Tomorrow Yesterday Monday Tuesday Wednesday Thursday Friday Saturday Sunday January
February March April May June July August September October November December Ju Jew Juju Summary Key Decisions Action
Ctrl Alt Alter Shift Enter Tab Escape Delete Okay Hmm Sorry Please Thank Thanks Sure Right""".split())


def _usage_file():
    return config_dir() / "usage.json"


def count_ask(today: date | None = None) -> None:
    """Remember that Ju was asked a question today (only a number per day is kept)."""
    day = (today or date.today()).isoformat()
    try:
        data = json.loads(_usage_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data.setdefault(day, {})
    data[day]["asks"] = data[day].get("asks", 0) + 1
    keep = sorted(data)[-120:]
    try:
        _usage_file().parent.mkdir(parents=True, exist_ok=True)
        _usage_file().write_text(json.dumps({k: data[k] for k in keep}), encoding="utf-8")
    except OSError:
        pass


def _asks() -> dict:
    try:
        return {k: v.get("asks", 0) for k, v in json.loads(_usage_file().read_text(encoding="utf-8")).items()}
    except (OSError, ValueError):
        return {}


def home_data(entries, *, ai_ok: bool, now: datetime | None = None) -> dict:
    """`entries`: Entry objects (any order). Returns what the home page shows."""
    now = now or datetime.now()
    today = now.date()
    week = [today - timedelta(days=i) for i in range(6, -1, -1)]
    asks = _asks()
    per_day = {d: {"minutes": 0.0, "words": 0, "recordings": 0, "dictations": 0} for d in week}
    days_with = set()
    names: Counter = Counter()
    topics: Counter = Counter()
    todos, upcoming, latest = [], [], []
    for e in sorted(entries, key=lambda e: e.created, reverse=True):
        d = e.created.date()
        days_with.add(d)
        if d in per_day:
            p = per_day[d]
            p["minutes"] += e.duration / 60
            p["words"] += len(e.text.split())
            p["dictations" if DICTATION in e.tags else "recordings"] += 1
        if (today - d).days <= 30:
            for t in e.tags:
                if t.startswith(("topic:", "project:")):
                    topics[t.split(":", 1)[1]] += 1
            for m in re.finditer(r"(?<![.!?]\s)(?<!^)\b([A-Z][a-z]{2,})\b", e.text):
                if m.group(1) not in _STOP:
                    names[m.group(1)] += 1
        if len(latest) < 5 and e.text.strip():  # newest first, dictations included
            latest.append({"id": e.id, "title": e.title or (e.text[:80] + ("…" if len(e.text) > 80 else "")),
                           "created": e.created.isoformat(timespec="seconds"), "duration": e.duration,
                           "dictation": DICTATION in e.tags})
        if ai_ok and e.summary and (today - d).days <= 14:
            for done, item in _TODO.findall(e.summary):
                if done == " " and len(todos) < 8:
                    todos.append({"text": item.strip(), "id": e.id, "created": e.created.isoformat(timespec="seconds")})
            for line in e.summary.splitlines():
                line = re.sub(r"^\s*[-*]\s*(\[[ x]\]\s*)?", "", line).strip()
                if line and _WHEN.search(line) and len(upcoming) < 6 and not line.endswith(":"):
                    upcoming.append({"text": line, "id": e.id, "created": e.created.isoformat(timespec="seconds")})
    streak, d = 0, today if today in days_with else today - timedelta(days=1)
    while d in days_with:
        streak, d = streak + 1, d - timedelta(days=1)
    t = per_day[today]
    return {
        "today": {"minutes": round(t["minutes"], 1), "words": t["words"], "recordings": t["recordings"],
                  "dictations": t["dictations"], "asks": asks.get(today.isoformat(), 0)},
        "week": [{"day": d.isoformat(), "minutes": round(p["minutes"], 1), "words": p["words"],
                  "count": p["recordings"] + p["dictations"]} for d, p in per_day.items()],
        "week_asks": sum(asks.get(d.isoformat(), 0) for d in week),
        "streak": streak,
        "total": len(entries),
        "ai": ai_ok,
        "todos": todos,
        "upcoming": upcoming,
        "people": [n for n, c in names.most_common(8) if c >= 3],
        "topics": [n for n, _ in topics.most_common(6)],
        "latest": latest,
    }
