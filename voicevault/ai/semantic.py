"""Search by meaning, combined with keyword search.

Transcripts are split into passages of a few sentences (with their start
time), embedded by the local embedding model, and stored as float32 blobs in
the same local-cache SQLite file as the keyword index. Queries combine both
rankings with reciprocal rank fusion, so exact names still win and "money"
also finds "budget".
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime

import numpy as np

from voicevault.search.index import Index

_SCHEMA = """
CREATE TABLE IF NOT EXISTS passages(
  id TEXT, n INTEGER, start REAL, end REAL, text TEXT, model TEXT, mtime REAL, v BLOB
);
CREATE INDEX IF NOT EXISTS passages_id ON passages(id);
"""

MAX_WORDS = 90


@dataclass
class Passage:
    """A few consecutive sentences from one entry."""

    id: str
    created: datetime
    start: float
    end: float
    text: str
    title: str
    tags: list[str]
    score: float = 0.0


def chunk_segments(segments: list[dict], max_words: int = MAX_WORDS) -> list[tuple[float, float, str]]:
    """Group sentence segments into passages of up to `max_words`, overlapping by one sentence."""
    out: list[tuple[float, float, str]] = []
    i = 0
    while i < len(segments):
        j, words = i, 0
        while j < len(segments) and (j == i or words + len(segments[j]["text"].split()) <= max_words):
            words += len(segments[j]["text"].split())
            j += 1
        text = " ".join(s["text"] for s in segments[i:j]).strip()
        if text:
            out.append((segments[i]["start"], segments[j - 1]["end"], text))
        if j >= len(segments):
            break
        i = j - 1 if j - 1 > i else j  # one sentence of overlap
    return out


class SemanticIndex:
    """Embeddings for every passage in the vault, kept in step with the keyword index."""

    def __init__(self, index: Index, llm) -> None:
        self.index, self.llm, self.db = index, llm, index.db
        self.db.executescript(_SCHEMA)

    def sync(self, progress=None) -> int:
        """Embed new or changed entries. Returns how many entries were (re)embedded."""
        self.index.sync()
        model = self.llm.embed_model
        entries = dict(self.db.execute("SELECT id, mtime FROM entries"))
        done = {r[0]: (r[1], r[2]) for r in self.db.execute("SELECT id, MAX(mtime), MAX(model) FROM passages GROUP BY id")}
        for gone in set(done) - set(entries):
            self.db.execute("DELETE FROM passages WHERE id = ?", (gone,))
        todo = [eid for eid, mt in entries.items() if done.get(eid) != (mt, model)]
        for k, eid in enumerate(todo):
            try:
                data = self.index.vault.load(eid).to_json()
            except (KeyError, ValueError):
                continue
            chunks = chunk_segments(data["segments"])
            if data.get("summary"):
                plain = re.sub(r"\*\*|^\s*[-*] (\[[ x]\] )?", "", data["summary"], flags=re.M)
                chunks.insert(0, (0.0, 0.0, "Summary: " + " ".join(plain.split())))
            vecs = self.llm.embed([c[2] for c in chunks]) if chunks else []
            self.db.execute("DELETE FROM passages WHERE id = ?", (eid,))
            self.db.executemany(
                "INSERT INTO passages VALUES (?,?,?,?,?,?,?,?)",
                [(eid, n, c[0], c[1], c[2], model, entries[eid], np.asarray(v, np.float32).tobytes())
                 for n, (c, v) in enumerate(zip(chunks, vecs, strict=True))]
                or [(eid, -1, 0, 0, "", model, entries[eid], b"")],  # marker: entry has no text
            )
            self.db.commit()
            if progress:
                progress(k + 1, len(todo))
        return len(todo)

    def search(
        self,
        query: str,
        *,
        k: int = 8,
        since: datetime | None = None,
        until: datetime | None = None,
        tags: list[str] | None = None,
    ) -> list[Passage]:
        """Best passages for `query`: meaning and keywords fused, best first."""
        self.sync()
        where, args = self.index._filters(since, until, tags)
        sql = (
            "SELECT p.id, p.n, p.start, p.end, p.text, p.v, e.created, e.title, e.tags "
            "FROM passages p JOIN entries e ON e.id = p.id WHERE p.n >= 0"
            + "".join(f" AND {w}" for w in where)
        )
        rows = self.db.execute(sql, args).fetchall()
        if not rows:
            return []
        mat = np.stack([np.frombuffer(r[5], np.float32) for r in rows])
        q = self.llm.embed([query], query=True)[0]
        sims = mat @ q
        sem_rank = {i: r for r, i in enumerate(np.argsort(-sims)[: max(k * 4, 20)])}

        # keyword hits -> the passage that contains them
        kw_rank: dict[int, int] = {}
        by_entry: dict[str, list[int]] = {}
        for i, r in enumerate(rows):
            by_entry.setdefault(r[0], []).append(i)
        for rank, h in enumerate(self.index.search(query, since=since, until=until, tags=tags, limit=k * 4)):
            for i in by_entry.get(h.id, []):
                if rows[i][2] - 0.01 <= h.start <= rows[i][3] + 0.01 and i not in kw_rank:
                    kw_rank[i] = rank
                    break

        fused: dict[int, float] = {}
        for ranks in (sem_rank, kw_rank):
            for i, r in ranks.items():
                fused[i] = fused.get(i, 0.0) + 1.0 / (60 + r)
        best = sorted(fused, key=lambda i: -fused[i])[:k]
        return [
            Passage(rows[i][0], datetime.fromisoformat(rows[i][6]), rows[i][2], rows[i][3], rows[i][4],
                    rows[i][7], json.loads(rows[i][8]), float(sims[i]))
            for i in best
        ]
