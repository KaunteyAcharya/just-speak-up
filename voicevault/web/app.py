"""Local web UI and JSON API (`voicevault serve`).

Everything runs on this machine. The server binds to 127.0.0.1 by default;
`--host 0.0.0.0` exposes it to your local network (see Phase 4 for HTTPS so
phone browsers allow the microphone).
"""

from __future__ import annotations

import hmac
import subprocess
import tempfile
import threading
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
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


LOOPBACK = {"127.0.0.1", "::1", "localhost", "testclient"}
class AskBody(BaseModel):
    question: str
    tags: list[str] | None = None


OPEN_PATHS = {"/setup", "/ca.crt", "/static/style.css", "/manifest.webmanifest", "/static/icon.svg"}
COOKIE = "vv_key"


def create_app(cfg: Config | None = None, engine_loader=None, key: str | None = None, llm=None) -> FastAPI:
    """Build the FastAPI app.

    `engine_loader` lets tests inject a fake engine. Requests from other
    devices must carry the access `key` (once via ?key=..., then a cookie);
    requests from this computer never need it.
    """
    from voicevault.web.net import access_key

    cfg = cfg or load_config()
    vault = Vault(cfg.vault_path)
    engine = EngineHolder(cfg, engine_loader)
    engine.start()
    app = FastAPI(title="VoiceVault", version=__version__, docs_url="/api/docs", redoc_url=None)
    index_lock = threading.Lock()
    ai_lock = threading.Lock()  # one local-AI job at a time (the GPU is small)
    secret = key or access_key()
    if llm is None:
        from voicevault.ai.llm import LLM

        llm = LLM.from_config(cfg)

    @app.middleware("http")
    async def require_key(request: Request, call_next):
        client = request.client.host if request.client else ""
        path = request.url.path
        given = request.query_params.get("key")
        if given is not None and hmac.compare_digest(given, secret):
            # remember the device, then drop the key from the address bar
            url = request.url.remove_query_params("key")
            resp = RedirectResponse(str(url.path) + (f"?{url.query}" if url.query else ""), status_code=303)
            resp.set_cookie(COOKIE, secret, max_age=400 * 86400, httponly=True, samesite="strict",
                            secure=request.url.scheme == "https")
            return resp
        cookie = request.cookies.get(COOKIE, "")
        if client in LOOPBACK or path in OPEN_PATHS or (cookie and hmac.compare_digest(cookie, secret)):
            return await call_next(request)
        if path.startswith("/api/"):
            return JSONResponse({"detail": "Access key required. Scan the QR code from `voicevault serve --lan`."}, 401)
        return HTMLResponse(LOCKED_PAGE, status_code=401)

    @app.get("/setup", response_class=HTMLResponse)
    def setup():
        return (STATIC / "setup.html").read_text(encoding="utf-8")

    @app.get("/ca.crt")
    def ca_cert():
        from voicevault.web.net import ca_der

        return Response(ca_der(), media_type="application/x-x509-ca-cert",
                        headers={"Content-Disposition": 'attachment; filename="VoiceVault-CA.crt"'})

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
    def get_audio(entry_id: str, format: str = "opus"):
        """The recording. `format=m4a` serves AAC for Safari/iPhone (cached locally, outside the vault)."""
        eid = resolve(entry_id)
        p = vault.paths(eid)["opus"]
        if not p.exists():
            raise HTTPException(404, "No audio saved for this entry")
        if format != "m4a":
            return FileResponse(p, media_type="audio/ogg")
        from voicevault.audio.io import ffmpeg_exe
        from voicevault.paths import cache_dir

        out = cache_dir() / "m4a" / f"{eid}.m4a"
        if not out.exists() or out.stat().st_mtime < p.stat().st_mtime:
            out.parent.mkdir(parents=True, exist_ok=True)
            tmp = out.with_suffix(".tmp.m4a")
            r = subprocess.run([ffmpeg_exe(), "-nostdin", "-loglevel", "error", "-y", "-i", str(p),
                                "-c:a", "aac", "-b:a", "64k", "-movflags", "+faststart", str(tmp)],
                               capture_output=True, check=False)
            if r.returncode != 0:
                raise HTTPException(500, "Could not convert audio")
            tmp.replace(out)
        return FileResponse(out, media_type="audio/mp4")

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

    # ---------- dictation (phone bubble) ----------

    @app.get("/dictate", response_class=HTMLResponse)
    def dictate_page():
        return (STATIC / "dictate.html").read_text(encoding="utf-8")

    @app.get("/manifest.webmanifest")
    def manifest():
        return JSONResponse(
            {
                "name": "VoiceVault Dictate",
                "short_name": "Dictate",
                "start_url": "/dictate",
                "scope": "/",
                "display": "standalone",
                "background_color": "#0f0f12",
                "theme_color": "#0f0f12",
                "icons": [{"src": "/static/icon.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "any"}],
            },
            media_type="application/manifest+json",
        )

    @app.get("/sw.js")
    def service_worker():
        # Minimal worker so phones offer "Install app"; it caches nothing (recordings stay on the server).
        return Response("self.addEventListener('fetch', () => {});", media_type="text/javascript")

    @app.post("/api/dictate")
    def dictate(file: UploadFile = File(...), save: bool = Form(True), cleanup: str = Form("")):
        """Short utterance -> cleaned text (for the dictation bubble)."""
        from voicevault.audio.io import load_audio
        from voicevault.dictate.cleanup import clean

        suffix = Path(file.filename or "dictation.webm").suffix or ".webm"
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
            data = file.file.read(MAX_UPLOAD + 1)
            if len(data) > MAX_UPLOAD:
                raise HTTPException(413, "File too large")
            tmp.write(data)
        try:
            try:
                audio = load_audio(tmp.name)
            except RuntimeError as e:
                raise HTTPException(400, f"Could not read audio: {e}") from e
        finally:
            Path(tmp.name).unlink(missing_ok=True)
        if audio.size < 16000 * 0.3:
            return {"text": "", "id": None}
        tr = engine.transcribe(audio)
        mode = cleanup or cfg.dictate_cleanup
        if mode == "llm":
            with ai_lock:
                text = clean(tr.text, "llm", llm)
        else:
            text = clean(tr.text, mode)
        eid = None
        if save and cfg.dictate_save and text:
            eid = vault.save(tr, audio=audio if cfg.keep_audio else None, tags=["dictation"]).id
        return {"text": text, "id": eid}

    # ---------- local AI ----------

    @app.get("/api/ai/status")
    def ai_status():
        return {"model": llm.model, "embed_model": llm.embed_model, "url": llm.url, **llm.status()}

    def _ai_error(e: Exception) -> HTTPException:
        return HTTPException(503, str(e))

    @app.post("/api/entries/{entry_id}/summarize")
    def summarize(entry_id: str):
        from voicevault.ai.assist import summarize_entry
        from voicevault.ai.llm import LLMError

        eid = resolve(entry_id)
        try:
            with ai_lock:
                summarize_entry(vault, eid, llm)
        except LLMError as e:
            raise _ai_error(e) from e
        return entry_json(eid)

    @app.post("/api/ask")
    def ask(body: AskBody):
        from voicevault.ai.assist import answer
        from voicevault.ai.llm import LLMError
        from voicevault.ai.semantic import SemanticIndex

        if not body.question.strip():
            raise HTTPException(400, "Empty question")
        try:
            with ai_lock:
                sem = SemanticIndex(index(), llm)
                a = answer(body.question, sem, llm, tags=body.tags)
        except LLMError as e:
            raise _ai_error(e) from e
        return {
            "answer": a.text,
            "cited": a.cited,
            "sources": [
                {"n": i, "id": p.id, "start": p.start, "end": p.end, "text": p.text, "title": p.title,
                 "created": p.created.isoformat(timespec="seconds"), "tags": p.tags}
                for i, p in enumerate(a.sources, 1)
            ],
        }

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


LOCKED_PAGE = """<!DOCTYPE html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>VoiceVault: locked</title>
<link rel="stylesheet" href="/static/style.css"></head>
<body><main style="max-width:520px;margin:15vh auto;padding:20px" class="card">
<h2>This VoiceVault is private</h2>
<p>Open it by scanning the QR code that <code>voicevault serve --lan</code> prints on the computer,
or add <code>?key=…</code> from that output to this address.</p>
<p><a href="/setup">Phone setup help</a></p></main></body></html>"""
