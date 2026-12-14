"""Gather everything said about one topic or project, scattered across many recordings."""

from __future__ import annotations

import re

SEM_MIN = 0.58  # similarity (nomic-embed-text) that counts as "about the same thing"
SEM_NEAR_TOP = 0.06  # ...or this close to the best match


def _norm(s: str) -> str:
    return re.sub(r"[\s_\-]+", " ", s).strip().lower()


def gather(vault, index, query: str, sem=None, limit: int = 60) -> list[dict]:
    """Entries about `query`, oldest first. Each says why it matched: tag, words or meaning."""
    q = _norm(query)
    if not q:
        return []
    found: dict[str, dict] = {}

    def add(eid: str, why: str, score: float) -> None:
        cur = found.setdefault(eid, {"why": [], "score": 0.0})
        if why not in cur["why"]:
            cur["why"].append(why)
        cur["score"] = max(cur["score"], score)

    index.sync()
    for f in vault.json_files():  # tags: topic:X, project:X, collection:X or a plain tag
        try:
            e = vault.load(f.stem)
        except Exception:  # noqa: BLE001
            continue
        for t in e.tags:
            name = _norm(t.split(":", 1)[-1])
            if name == q or (len(q) > 3 and q in name):
                add(e.id, "tag", 1.0)
    for h in index.search(query, limit=200):  # the words themselves
        add(h.id, "words", 0.9)
    if sem is not None:  # same meaning, other words
        best: dict[str, float] = {}
        for p in sem.search(query, k=80):
            best[p.id] = max(best.get(p.id, 0.0), p.score)
        if best:
            top = max(best.values())
            for eid, s in best.items():
                if s >= SEM_MIN or s >= top - SEM_NEAR_TOP:
                    add(eid, "meaning", s)

    out = []
    for eid, m in found.items():
        try:
            e = vault.load(eid)
        except Exception:  # noqa: BLE001
            continue
        out.append({"id": e.id, "created": e.created.isoformat(timespec="seconds"), "title": e.title,
                    "text": e.text, "summary": e.summary, "duration": e.duration, "tags": e.tags,
                    "why": m["why"], "score": round(m["score"], 3)})
    out.sort(key=lambda x: -x["score"])
    out = out[:limit]
    out.sort(key=lambda x: x["created"])
    return out


def as_markdown(query: str, items: list[dict], summary: str = "") -> str:
    """One file: the summary (if any), then every recording in date order."""
    from datetime import datetime

    lines = [f"# {query.strip()}", "",
             f"{len(items)} recordings, {items[0]['created'][:10]} to {items[-1]['created'][:10]}." if items else "No recordings.", ""]
    if summary:
        lines += ["## Summary", "", summary.strip(), ""]
    lines += ["## Everything you said", ""]
    for x in items:
        when = datetime.fromisoformat(x["created"]).strftime("%a %d %b %Y, %H:%M")
        lines += [f"### {when}" + (f" · {x['title']}" if x["title"] else ""), "", x["text"].strip(), ""]
    return "\n".join(lines)
