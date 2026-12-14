"""Local web UI and JSON API (`juspeakup serve`).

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

from juspeakup import __version__
from juspeakup.config import Config, load_config
from juspeakup.search.index import Index
from juspeakup.storage.vault import Vault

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
                from juspeakup.engines import load_engine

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
class DictationSettings(BaseModel):
    dictionary: str = ""
    snippets: dict[str, str] = {}


class ChatTurn(BaseModel):
    role: str
    content: str


class AskBody(BaseModel):
    question: str
    tags: list[str] | None = None
    history: list[ChatTurn] = []


OPEN_PATHS = {"/setup", "/ca.crt", "/static/style.css", "/manifest.webmanifest", "/static/icon.svg"}
COOKIE = "vv_key"


def create_app(cfg: Config | None = None, engine_loader=None, key: str | None = None, llm=None) -> FastAPI:
    """Build the FastAPI app.

    `engine_loader` lets tests inject a fake engine. Requests from other
    devices must carry the access `key` (once via ?key=..., then a cookie);
    requests from this computer never need it.
    """
    from juspeakup.web.net import access_key

    cfg = cfg or load_config()
    vault = Vault(cfg.vault_path)
    engine = EngineHolder(cfg, engine_loader)
    engine.start()
    app = FastAPI(title="JuSpeakUp", version=__version__, docs_url="/api/docs", redoc_url=None)
    index_lock = threading.Lock()
    ai_lock = threading.Lock()  # one local-AI job at a time (the GPU is small)
    secret = key or access_key()
    if llm is None:
        from juspeakup.ai.llm import LLM

        llm = LLM.from_config(cfg)

    # ---------- background topic tagging (local AI) ----------
    import queue as _queue

    topic_jobs: _queue.Queue = _queue.Queue()

    def topic_worker() -> None:
        from juspeakup.ai.organize import TOPIC_PREFIX, tag_topics

        while True:
            eid = topic_jobs.get()
            try:
                if not llm.status().get("ok"):
                    continue
                idx = index()
                try:
                    existing = [t[len(TOPIC_PREFIX):] for t, _ in idx.all_tags() if t.startswith(TOPIC_PREFIX)]
                finally:
                    idx.close()
                with ai_lock:
                    tag_topics(vault, eid, llm, existing)
            except Exception:  # noqa: BLE001 - topics are a bonus; never crash the server
                pass

    def queue_topics(eid: str) -> None:
        if cfg.auto_topics:
            topic_jobs.put(eid)

    threading.Thread(target=topic_worker, daemon=True).start()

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
            return JSONResponse({"detail": "Access key required. Scan the QR code from `juspeakup serve --lan`."}, 401)
        return HTMLResponse(LOCKED_PAGE, status_code=401)

    @app.get("/setup", response_class=HTMLResponse)
    def setup():
        return (STATIC / "setup.html").read_text(encoding="utf-8")

    @app.get("/ca.crt")
    def ca_cert():
        from juspeakup.web.net import ca_der

        return Response(ca_der(), media_type="application/x-x509-ca-cert",
                        headers={"Content-Disposition": 'attachment; filename="JuSpeakUp-CA.crt"'})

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
            total = idx.db.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
            return {"mode": "recent", "total": total, "results": idx.recent(since=since_dt, tags=tags, limit=limit)}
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
        from juspeakup.audio.io import ffmpeg_exe
        from juspeakup.paths import cache_dir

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
        from juspeakup.audio.io import load_audio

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
            queue_topics(e.id)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
        return entry_json(e.id)

    # ---------- dictation (phone bubble) ----------

    @app.get("/dictate", response_class=HTMLResponse)
    def dictate_page():
        return (STATIC / "dictate.html").read_text(encoding="utf-8")

    @app.get("/settings", response_class=HTMLResponse)
    def settings_page():
        return (STATIC / "settings.html").read_text(encoding="utf-8")

    @app.get("/api/settings/dictation")
    def get_dictation_settings():
        from juspeakup.dictate import extras

        p = extras.dictionary_path()
        return {
            "dictionary": p.read_text(encoding="utf-8") if p.exists() else "",
            "snippets": extras.load_snippets(),
        }

    @app.put("/api/settings/dictation")
    def put_dictation_settings(body: DictationSettings):
        import json as _json

        from juspeakup.dictate import extras

        d = extras.dictionary_path()
        d.parent.mkdir(parents=True, exist_ok=True)
        d.write_text(body.dictionary.strip() + "\n" if body.dictionary.strip() else "", encoding="utf-8")
        snips = {k.strip(): v for k, v in body.snippets.items() if k.strip() and v.strip()}
        extras.snippets_path().write_text(_json.dumps(snips, indent=2, ensure_ascii=False), encoding="utf-8")
        return get_dictation_settings()

    @app.get("/manifest.webmanifest")
    def manifest():
        return JSONResponse(
            {
                "name": "JuSpeakUp Dictate",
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
    def dictate(
        file: UploadFile = File(...),
        save: bool = Form(True),
        cleanup: str = Form(""),
        whisper: bool = Form(False),
        partial: bool = Form(False),
    ):
        """Short utterance -> cleaned text (for the dictation bubble)."""
        from juspeakup.audio.io import load_audio
        from juspeakup.dictate.cleanup import clean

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
        from juspeakup.dictate import extras

        if audio.size < 16000 * 0.3:
            return {"text": "", "id": None, "action": None}
        if whisper or cfg.dictate_whisper:
            audio = extras.boost_quiet(audio)
        tr = engine.transcribe(audio)
        if partial:  # live words while still speaking: raw text, nothing saved
            return {"text": tr.text.strip(), "id": None, "action": None}
        mode = cleanup or cfg.dictate_cleanup
        if mode == "llm":
            with ai_lock:
                text = clean(tr.text, "llm", llm)
        else:
            text = clean(tr.text, mode)
        fin = extras.finish(text)
        if fin.action == "undo":
            return {"text": "", "id": None, "action": "undo"}
        text = fin.text
        eid = None
        if save and cfg.dictate_save and text and fin.action != "snippet":
            eid = vault.save(tr, audio=audio if cfg.keep_audio else None, tags=["dictation"]).id
            queue_topics(eid)
        return {"text": text, "id": eid, "action": fin.action}

    # ---------- local AI ----------

    @app.get("/api/ai/status")
    def ai_status():
        return {"model": llm.model, "embed_model": llm.embed_model, "url": llm.url, **llm.status()}

    def _ai_error(e: Exception) -> HTTPException:
        return HTTPException(503, str(e))

    @app.post("/api/entries/{entry_id}/summarize")
    def summarize(entry_id: str):
        from juspeakup.ai.assist import summarize_entry
        from juspeakup.ai.llm import LLMError

        eid = resolve(entry_id)
        try:
            with ai_lock:
                summarize_entry(vault, eid, llm)
        except LLMError as e:
            raise _ai_error(e) from e
        return entry_json(eid)

    @app.post("/api/topics/backfill")
    def topics_backfill():
        """Queue topic tagging for every recording that has none yet."""
        from juspeakup.ai.organize import needs_topics

        n = 0
        for f in vault.json_files():
            try:
                e = vault.load(f.stem)
            except Exception:  # noqa: BLE001
                continue
            if needs_topics(e.tags) and len(e.text.split()) >= 8:
                topic_jobs.put(e.id)
                n += 1
        return {"queued": n}

    @app.post("/api/ask")
    def ask(body: AskBody):
        from juspeakup.ai.assist import answer
        from juspeakup.ai.llm import LLMError
        from juspeakup.ai.semantic import SemanticIndex

        if not body.question.strip():
            raise HTTPException(400, "Empty question")
        try:
            with ai_lock:
                sem = SemanticIndex(index(), llm)
                a = answer(body.question, sem, llm, tags=body.tags,
                           history=[t.model_dump() for t in body.history])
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
<meta name="viewport" content="width=device-width, initial-scale=1"><title>JuSpeakUp: locked</title>
<link rel="stylesheet" href="/static/style.css"></head>
<body><main style="max-width:520px;margin:15vh auto;padding:20px" class="card">
<h2>This JuSpeakUp is private</h2>
<p>Open it by scanning the QR code that <code>juspeakup serve --lan</code> prints on the computer,
or add <code>?key=…</code> from that output to this address.</p>
<p><a href="/setup">Phone setup help</a></p></main></body></html>"""
