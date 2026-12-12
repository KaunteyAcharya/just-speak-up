"""Local web UI and JSON API (`voicevault serve`).

Everything runs on this machine. The server binds to 127.0.0.1 by default;
`--host 0.0.0.0` exposes it to your local network (see Phase 4 for HTTPS so
phone browsers allow the microphone).
"""

from __future__ import annotations

import tempfile
import threading
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from voicevault import __version__
from voicevault.config import Config, load_config
from voicevault.search.index import Index
from voicevault.storage.vault import Vault

STATIC = Path(__file__).parent / "static"
MAX_UPLOAD = 2 * 1024**3  # 2 GB


class EngineHolder:
    """Loads the speech engine once, in the background, and serializes its use."""

    def __init__(self, cfg: Config, loader=None) -> None:
        self.cfg = cfg
        self._loader = loader
        self._engine = None
        self._error: str | None = None
        self._ready = threading.Event()
        self._lock = threading.Lock()  # one transcription at a time (RAM, CPU)

    def start(self) -> None:
        threading.Thread(target=self._load, daemon=True).start()

    def _load(self) -> None:
        try:
            if self._loader:
                self._engine = self._loader()
            else:
                from voicevault.engines import load_engine

                c = self.cfg
                self._engine = load_engine(c.engine, hotwords=c.hotwords(), language=c.language or None, device=c.device)
        except Exception as e:  # surfaced through /api/status
            self._error = str(e)
        finally:
            self._ready.set()

    @property
    def status(self) -> dict:
        if not self._ready.is_set():
            return {"state": "loading"}
        if self._error:
            return {"state": "error", "error": self._error}
        return {"state": "ready", "engine": self._engine.name}

    def transcribe(self, audio):
        self._ready.wait()
        if self._error:
            raise RuntimeError(self._error)
        with self._lock:
            return self._engine.transcribe(audio, use_vad=self.cfg.vad, normalize=self.cfg.normalize)


class EntryPatch(BaseModel):
    segments: list[str] | None = None
    text: str | None = None
    tags: list[str] | None = None
    title: str | None = None


def create_app(cfg: Config | None = None, engine_loader=None) -> FastAPI:
    """Build the FastAPI app. `engine_loader` lets tests inject a fake engine."""
    cfg = cfg or load_config()
    vault = Vault(cfg.vault_path)
    engine = EngineHolder(cfg, engine_loader)
    engine.start()
    app = FastAPI(title="VoiceVault", version=__version__, docs_url="/api/docs", redoc_url=None)
    index_lock = threading.Lock()

    def index() -> Index:
        idx = Index(vault)
        with index_lock:
            idx.sync()
        return idx

    def resolve(entry_id: str) -> str:
        try:
            return vault.resolve(entry_id)
        except (KeyError, ValueError) as e:
            raise HTTPException(404, str(e)) from e

    def entry_json(eid: str) -> dict:
        e = vault.load(eid)
        d = e.to_json()
        d["has_audio"] = e.has_audio
        return d

    @app.get("/", response_class=HTMLResponse)
    def home():
        return (STATIC / "index.html").read_text(encoding="utf-8")

    @app.get("/api/status")
    def status():
        return {"version": __version__, "vault": str(vault.root), **engine.status}

    @app.get("/api/entries")
    def list_entries(q: str = "", tag: str | None = None, since: str | None = None, limit: int = 100):
        idx = index()
        try:
            since_dt = datetime.fromisoformat(since) if since else None
            tags = [tag] if tag else None
            if q.strip():
                hits = idx.search(q, since=since_dt, tags=tags, limit=limit)
                return {"mode": "search", "results": [
                    {"id": h.id, "created": h.created.isoformat(), "start": h.start,
                     "snippet": h.snippet, "tags": h.tags, "title": h.title} for h in hits
                ]}
            return {"mode": "recent", "results": idx.recent(since=since_dt, tags=tags, limit=limit)}
        finally:
            idx.close()

    @app.get("/api/tags")
    def tags():
        idx = index()
        try:
            return [{"tag": t, "count": n} for t, n in idx.all_tags()]
        finally:
            idx.close()

    @app.get("/api/entries/{entry_id}")
    def get_entry(entry_id: str):
        return entry_json(resolve(entry_id))

    @app.get("/api/entries/{entry_id}/audio")
    def get_audio(entry_id: str):
        p = vault.paths(resolve(entry_id))["opus"]
        if not p.exists():
            raise HTTPException(404, "No audio saved for this entry")
        return FileResponse(p, media_type="audio/ogg")

    @app.patch("/api/entries/{entry_id}")
    def patch_entry(entry_id: str, patch: EntryPatch):
        eid = resolve(entry_id)
        try:
            vault.update(eid, segment_texts=patch.segments, text=patch.text, tags=patch.tags, title=patch.title)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return entry_json(eid)

    @app.delete("/api/entries/{entry_id}")
    def delete_entry(entry_id: str):
        vault.delete(resolve(entry_id))
        return {"deleted": entry_id}

    @app.post("/api/transcribe")
    def transcribe(file: UploadFile = File(...), tags: str = Form(""), title: str = Form(""), recorded: str = Form("")):
        """Upload a recording (browser mic or any audio file); returns the saved entry."""
        from voicevault.audio.io import load_audio

        suffix = Path(file.filename or "upload.webm").suffix or ".webm"
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
            size = 0
            while chunk := file.file.read(1 << 20):
                size += len(chunk)
                if size > MAX_UPLOAD:
                    raise HTTPException(413, "File too large")
                tmp.write(chunk)
        try:
            try:
                audio = load_audio(tmp.name)
            except RuntimeError as e:
                raise HTTPException(400, f"Could not read audio: {e}") from e
            if audio.size < 1600:
                raise HTTPException(400, "Recording is empty")
            tr = engine.transcribe(audio)
            created = datetime.fromisoformat(recorded) if recorded else None
            if created and created.tzinfo:
                created = created.astimezone().replace(tzinfo=None)
            e = vault.save(
                tr,
                audio=audio if cfg.keep_audio else None,
                created=created,
                tags=[t.strip().lstrip("#") for t in tags.split(",") if t.strip()],
                title=title,
                source=None if suffix == ".webm" and not file.filename else file.filename,
            )
        finally:
            Path(tmp.name).unlink(missing_ok=True)
        return entry_json(e.id)

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
