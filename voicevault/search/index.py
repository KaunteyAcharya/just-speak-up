"""Full-text search over the vault with SQLite FTS5.

The index lives in the local cache (never in the synced vault) and is only a
cache: it is brought up to date from the files on every use by comparing file
modification times, and can be deleted at any time. Each device therefore has
its own index, and sync can never corrupt it.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from voicevault.paths import cache_dir
from voicevault.storage.vault import Vault

_SCHEMA = """
CREATE TABLE IF NOT EXISTS entries(
  id TEXT PRIMARY KEY, mtime REAL, created TEXT, duration REAL, device TEXT,
  engine TEXT, language TEXT, title TEXT, tags TEXT, text TEXT
);
CREATE VIRTUAL TABLE IF NOT EXISTS segs USING fts5(
  text, id UNINDEXED, idx UNINDEXED, start UNINDEXED, end UNINDEXED,
  tokenize = 'porter unicode61 remove_diacritics 2'
);
CREATE TABLE IF NOT EXISTS tags(id TEXT, tag TEXT);
CREATE INDEX IF NOT EXISTS tags_tag ON tags(tag);
"""


@dataclass
class Hit:
    """One matching segment."""

    id: str
    created: datetime
    start: float
    end: float
    snippet: str  # matched words wrapped in \x02 ... \x03
    tags: list[str]
    title: str


def default_index_path(vault_root: Path) -> Path:
    h = hashlib.sha1(str(Path(vault_root).expanduser().resolve()).encode()).hexdigest()[:10]
    return cache_dir() / f"index-{h}.sqlite"


def fts_query(q: str) -> str:
    """Turn user text into a safe FTS5 query.

    Words are ANDed and prefix-matched ("meet" finds "meeting"). Text in
    double quotes is an exact phrase. OR between words is kept.
    """
    parts: list[str] = []
    for phrase, word in re.findall(r'"([^"]+)"|(\S+)', q):
        if phrase:
            toks = re.findall(r"\w+", phrase)
            if toks:
                parts.append('"' + " ".join(toks) + '"')
        elif word.upper() == "OR" and parts:
            parts.append("OR")
        else:
            toks = re.findall(r"\w+", word)
            parts.extend(f'"{t}"*' for t in toks)
    while parts and parts[-1] == "OR":
        parts.pop()
    return " ".join(parts)


class Index:
    """A search index for one vault."""

    def __init__(self, vault: Vault, path: Path | None = None) -> None:
        self.vault = vault
        self.path = path or default_index_path(vault.root)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path)
        self.db.executescript(_SCHEMA)

    def close(self) -> None:
        self.db.close()

    # ---------- sync ----------

    def sync(self) -> tuple[int, int]:
        """Bring the index up to date with the files. Returns (added_or_updated, removed)."""
        on_disk = {f.stem: f for f in self.vault.json_files()}
        known = dict(self.db.execute("SELECT id, mtime FROM entries"))
        changed = 0
        for eid, f in on_disk.items():
            mt = f.stat().st_mtime
            if known.get(eid) != mt:
                try:
                    self._upsert(json.loads(f.read_text(encoding="utf-8")), mt)
                    changed += 1
                except (ValueError, KeyError):
                    continue  # half-synced or foreign file: try again next time
        gone = [eid for eid in known if eid not in on_disk]
        for eid in gone:
            self._remove(eid)
        self.db.commit()
        return changed, len(gone)

    def rebuild(self) -> int:
        """Drop everything and re-read all files."""
        self.db.executescript("DELETE FROM entries; DELETE FROM segs; DELETE FROM tags;")
        return self.sync()[0]

    def _remove(self, eid: str) -> None:
        for t in ("entries", "segs", "tags"):
            self.db.execute(f"DELETE FROM {t} WHERE id = ?", (eid,))

    def _upsert(self, d: dict, mtime: float) -> None:
        eid = d["id"]
        self._remove(eid)
        tags = list(d.get("tags", []))
        self.db.execute(
            "INSERT INTO entries VALUES (?,?,?,?,?,?,?,?,?,?)",
            (eid, mtime, d["created"], d.get("duration", 0), d.get("device", ""), d.get("engine", ""),
             d.get("language"), d.get("title", ""), json.dumps(tags), d.get("text", "")),
        )
        self.db.executemany(
            "INSERT INTO segs(text, id, idx, start, end) VALUES (?,?,?,?,?)",
            [(s["text"], eid, i, s["start"], s["end"]) for i, s in enumerate(d.get("segments", []))],
        )
        self.db.executemany("INSERT INTO tags VALUES (?,?)", [(eid, t) for t in tags])

    # ---------- query ----------

    def _filters(self, since: datetime | None, until: datetime | None, tags: list[str] | None, alias: str = "e"):
        where, args = [], []
        if since:
            where.append(f"{alias}.created >= ?")
            args.append(since.isoformat(timespec="seconds"))
        if until:
            where.append(f"{alias}.created < ?")
            args.append(until.isoformat(timespec="seconds"))
        for t in tags or []:
            where.append(f"{alias}.id IN (SELECT id FROM tags WHERE tag = ?)")
            args.append(t)
        return where, args

    def search(
        self,
        query: str,
        *,
        since: datetime | None = None,
        until: datetime | None = None,
        tags: list[str] | None = None,
        limit: int = 50,
    ) -> list[Hit]:
        """Matching segments, best match first."""
        q = fts_query(query)
        if not q:
            return []
        where, args = self._filters(since, until, tags)
        sql = (
            "SELECT s.id, e.created, s.start, s.end, "
            "snippet(segs, 0, char(2), char(3), '…', 24), e.tags, e.title "
            "FROM segs s JOIN entries e ON e.id = s.id WHERE segs MATCH ?"
            + "".join(f" AND {w}" for w in where)
            + " ORDER BY bm25(segs), e.created DESC LIMIT ?"
        )
        try:
            rows = self.db.execute(sql, [q, *args, limit]).fetchall()
        except sqlite3.OperationalError:
            return []
        return [
            Hit(r[0], datetime.fromisoformat(r[1]), r[2], r[3], r[4], json.loads(r[5]), r[6]) for r in rows
        ]

    def recent(
        self,
        *,
        since: datetime | None = None,
        until: datetime | None = None,
        tags: list[str] | None = None,
        limit: int = 50,
    ) -> list[dict]:
        """Newest entries (for history lists)."""
        where, args = self._filters(since, until, tags)
        sql = (
            "SELECT id, created, duration, title, tags, substr(text, 1, 200) FROM entries e"
            + (" WHERE " + " AND ".join(where) if where else "")
            + " ORDER BY created DESC LIMIT ?"
        )
        return [
            {"id": r[0], "created": r[1], "duration": r[2], "title": r[3], "tags": json.loads(r[4]), "preview": r[5]}
            for r in self.db.execute(sql, [*args, limit])
        ]

    def all_tags(self) -> list[tuple[str, int]]:
        return list(self.db.execute("SELECT tag, COUNT(*) FROM tags GROUP BY tag ORDER BY 2 DESC"))
