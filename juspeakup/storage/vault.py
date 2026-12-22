"""The vault: one folder of plain files, safe to sync between devices.

Layout::

    <vault>/YYYY/MM/DD/<YYYY-MM-DDTHH-MM-SS>_<device>.opus   audio (optional)
    <vault>/YYYY/MM/DD/<YYYY-MM-DDTHH-MM-SS>_<device>.json   segments + metadata (source of truth)
    <vault>/YYYY/MM/DD/<YYYY-MM-DDTHH-MM-SS>_<device>.md     readable transcript with YAML header

Every file name carries the device id, so two devices never write the same
file and sync tools never see conflicts. Files are written atomically (temp
file + rename), so a sync tool never picks up a half-written file.
"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import numpy as np

from juspeakup.audio.io import SAMPLE_RATE, ffmpeg_exe
from juspeakup.engines.base import Segment, Transcript
from juspeakup.paths import config_dir

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # no console window flashes on Windows

SCHEMA = 1
_ID_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2})-(\d{2})-(\d{2})_([a-z0-9-]+)$")


def device_id() -> str:
    """A short, stable id for this machine, e.g. 'laptop-3f9a'. Created once."""
    p = config_dir() / "device_id"
    if p.exists():
        return p.read_text(encoding="utf-8").strip()
    host = re.sub(r"[^a-z0-9]+", "-", socket.gethostname().lower()).strip("-")[:20] or "device"
    did = f"{host}-{uuid.uuid4().hex[:4]}"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(did, encoding="utf-8")
    return did


@dataclass
class Entry:
    """One saved recording."""

    id: str
    created: datetime
    device: str
    duration: float
    engine: str
    language: str | None
    segments: list[Segment]
    tags: list[str] = field(default_factory=list)
    title: str = ""
    source: str | None = None
    has_audio: bool = False
    summary: str = ""

    @property
    def text(self) -> str:
        return " ".join(s.text for s in self.segments).strip()

    def to_json(self) -> dict:
        return {
            "schema": SCHEMA,
            "id": self.id,
            "created": self.created.isoformat(timespec="seconds"),
            "device": self.device,
            "duration": round(self.duration, 3),
            "engine": self.engine,
            "language": self.language,
            "title": self.title,
            "tags": self.tags,
            "source": self.source,
            "summary": self.summary,
            "text": self.text,
            "segments": [s.__dict__ for s in self.segments],
        }

    @classmethod
    def from_json(cls, d: dict, has_audio: bool = False) -> Entry:
        return cls(
            id=d["id"],
            created=datetime.fromisoformat(d["created"]),
            device=d.get("device", ""),
            duration=d.get("duration", 0.0),
            engine=d.get("engine", ""),
            language=d.get("language"),
            segments=[Segment(**s) for s in d.get("segments", [])],
            tags=list(d.get("tags", [])),
            title=d.get("title", ""),
            source=d.get("source"),
            has_audio=has_audio,
            summary=d.get("summary", ""),
        )

    def as_transcript(self) -> Transcript:
        return Transcript(self.segments, self.engine, self.duration, self.language)


def _atomic_write(path: Path, data: bytes) -> None:
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:6]}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _clock(t: float) -> str:
    m, s = divmod(int(t), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02}:{s:02}" if h else f"{m:02}:{s:02}"


def render_markdown(e: Entry) -> str:
    """Human-readable transcript with a YAML header (values JSON-quoted, which is valid YAML)."""
    head = {
        "id": e.id,
        "date": e.created.isoformat(timespec="seconds"),
        "duration": round(e.duration, 1),
        "device": e.device,
        "engine": e.engine,
        "language": e.language,
        "tags": e.tags,
    }
    lines = ["---"] + [f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in head.items()] + ["---", ""]
    lines.append(f"# {e.title or e.created.strftime('%A %d %B %Y, %H:%M')}")
    lines.append("")
    if e.summary:
        lines += ["## Summary", "", e.summary.strip(), "", "## Transcript", ""]
    for s in e.segments:
        lines.append(f"**[{_clock(s.start)}]** {s.text}  ")
    return "\n".join(lines) + "\n"


class Vault:
    """Read and write entries in a vault folder."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root).expanduser()

    # ---------- paths ----------

    def folder_for(self, entry_id: str) -> Path:
        m = _ID_RE.match(entry_id)
        if not m:
            raise ValueError(f"Not a JuSpeakUp id: {entry_id!r}")
        return self.root / m.group(1) / m.group(2) / m.group(3)

    def paths(self, entry_id: str) -> dict[str, Path]:
        base = self.folder_for(entry_id) / entry_id
        return {ext: base.with_suffix("." + ext) for ext in ("json", "md", "opus")}

    def json_files(self) -> list[Path]:
        """All entry JSON files, oldest first."""
        return sorted(self.root.glob("[0-9][0-9][0-9][0-9]/[0-9][0-9]/[0-9][0-9]/*.json"))

    # ---------- write ----------

    def new_id(self, created: datetime, device: str | None = None) -> str:
        did = device or device_id()
        base = created.strftime("%Y-%m-%dT%H-%M-%S")
        eid = f"{base}_{did}"
        n = 1
        while self.paths(eid)["json"].exists():  # two saves in the same second
            n += 1
            eid = f"{base}_{did}-{n}"
        return eid

    def save(
        self,
        transcript: Transcript,
        *,
        audio: np.ndarray | None = None,
        created: datetime | None = None,
        tags: list[str] | None = None,
        title: str = "",
        source: str | None = None,
    ) -> Entry:
        """Write a new entry (json + md, and opus if audio is given)."""
        created = (created or datetime.now()).replace(microsecond=0)
        tags = list(tags or [])
        if not any(t.startswith("project:") for t in tags):
            from juspeakup.ai.organize import project_tag

            pt = project_tag(transcript.text)  # "I'm saying this for the FFP project" -> project:FFP
            if pt:
                tags.append(pt)
        eid = self.new_id(created)
        p = self.paths(eid)
        p["json"].parent.mkdir(parents=True, exist_ok=True)
        has_audio = False
        if audio is not None and audio.size:
            encode_opus(audio, p["opus"])
            has_audio = True
        e = Entry(
            eid, created, device_id(), transcript.duration, transcript.engine,
            transcript.language, transcript.segments, sorted(set(tags or [])), title, source, has_audio,
        )
        self.write(e)
        return e

    def write(self, e: Entry) -> None:
        """(Re)write an entry's json and md files."""
        p = self.paths(e.id)
        _atomic_write(p["json"], json.dumps(e.to_json(), indent=2, ensure_ascii=False).encode("utf-8"))
        _atomic_write(p["md"], render_markdown(e).encode("utf-8"))

    def update(
        self,
        entry_id: str,
        *,
        text: str | None = None,
        segment_texts: list[str] | None = None,
        tags: list[str] | None = None,
        title: str | None = None,
        summary: str | None = None,
    ) -> Entry:
        """Edit an entry.

        `segment_texts` edits each segment in place and keeps its timestamps
        (empty strings delete a segment). `text` replaces everything with one
        segment, for free-form rewrites.
        """
        e = self.load(entry_id)
        if segment_texts is not None:
            if len(segment_texts) != len(e.segments):
                raise ValueError("segment_texts must have one string per segment")
            for seg, t in zip(e.segments, segment_texts, strict=True):
                if t.strip() != seg.text:
                    seg.text, seg.confidence = t.strip(), None
            e.segments = [s for s in e.segments if s.text]
        elif text is not None and text.strip() != e.text:
            end = e.segments[-1].end if e.segments else e.duration
            e.segments = [Segment(text.strip(), 0.0, end, None, e.language)]
        if tags is not None:
            e.tags = sorted({t.strip() for t in tags if t.strip()})
        if title is not None:
            e.title = title
        if summary is not None:
            e.summary = summary.strip()
        self.write(e)
        return e

    def delete(self, entry_id: str) -> None:
        for path in self.paths(entry_id).values():
            path.unlink(missing_ok=True)

    # ---------- trash: deletes that can be undone for a while ----------

    @property
    def trash_dir(self) -> Path:
        return self.root / ".trash"

    def trash(self, entry_id: str) -> None:
        """Move an entry's files to .trash (restore() brings them back; empty_trash() removes them)."""
        self.trash_dir.mkdir(parents=True, exist_ok=True)
        for path in self.paths(entry_id).values():
            if path.exists():
                target = self.trash_dir / path.name
                path.replace(target)
                os.utime(target)  # the trash clock starts now

    def restore(self, entry_id: str) -> bool:
        back = False
        for ext, path in self.paths(entry_id).items():
            t = self.trash_dir / f"{entry_id}.{ext}"
            if t.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                t.replace(path)
                back = True
        return back

    def empty_trash(self, older_than_s: float = 0) -> int:
        """Delete trashed files (only those trashed more than `older_than_s` seconds ago)."""
        import time

        n = 0
        if self.trash_dir.exists():
            for f in self.trash_dir.iterdir():
                if time.time() - f.stat().st_mtime >= older_than_s:
                    f.unlink(missing_ok=True)
                    n += 1
        return n

    def remove_audio(self, entry_id: str) -> int:
        """Delete only the audio; the transcript stays searchable. Returns bytes freed."""
        p = self.paths(entry_id)["opus"]
        size = p.stat().st_size if p.exists() else 0
        p.unlink(missing_ok=True)
        return size

    def size_of(self, entry_id: str) -> dict:
        p = self.paths(entry_id)
        s = {ext: (q.stat().st_size if q.exists() else 0) for ext, q in p.items()}
        return {"audio": s["opus"], "text": s["json"] + s["md"]}

    # ---------- read ----------

    def load(self, entry_id: str) -> Entry:
        p = self.paths(entry_id)
        if not p["json"].exists():
            raise KeyError(entry_id)
        return Entry.from_json(json.loads(p["json"].read_text(encoding="utf-8")), p["opus"].exists())

    def resolve(self, prefix: str) -> str:
        """Find the unique entry id starting with `prefix` (or 'last' for the newest)."""
        files = self.json_files()
        if prefix == "last":
            if not files:
                raise KeyError("The vault is empty")
            return max(files, key=lambda f: f.stem).stem
        hits = [f.stem for f in files if f.stem.startswith(prefix)]
        if prefix in hits:  # an exact id wins ("X" vs "X-2", saved in the same second)
            return prefix
        if "_" in prefix and _ID_RE.match(prefix):  # a whole id that is gone is not a prefix of another
            raise KeyError(f"No entry {prefix!r}")
        if len(hits) == 1:
            return hits[0]
        raise KeyError(f"{'No' if not hits else len(hits)} entries match {prefix!r}")


def encode_opus(audio: np.ndarray, dest: Path, bitrate: str = "24k") -> None:
    """Encode 16 kHz mono float audio to Ogg/Opus (speech-tuned, ~180 KB per minute)."""
    tmp = dest.with_name(f".{dest.name}.{uuid.uuid4().hex[:6]}.tmp")
    cmd = [
        ffmpeg_exe(), "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "f32le", "-ar", str(SAMPLE_RATE), "-ac", "1", "-i", "-",
        "-c:a", "libopus", "-b:a", bitrate, "-application", "voip", "-f", "ogg", str(tmp),
    ]
    proc = subprocess.run(cmd, input=audio.astype(np.float32).tobytes(), capture_output=True, check=False, creationflags=NO_WINDOW)
    if proc.returncode != 0:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"Opus encoding failed: {proc.stderr.decode(errors='replace')}")
    os.replace(tmp, dest)
