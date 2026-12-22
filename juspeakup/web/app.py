"""Local web UI and JSON API (`juspeakup serve`).

Everything runs on this machine. The server binds to 127.0.0.1 by default;
`--host 0.0.0.0` exposes it to your local network (see Phase 4 for HTTPS so
phone browsers allow the microphone).
"""

from __future__ import annotations

import hmac
import json
import re
import subprocess
import sys
import tempfile
import threading
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from juspeakup import __version__, problems
from juspeakup.config import Config, load_config
from juspeakup.search.index import Index
from juspeakup.storage.vault import Vault

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # no console window flashes on Windows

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
                from juspeakup.engines.speech import SpeechModel

                self._engine = SpeechModel(lambda: self._make(self.cfg.engine)).wake()
        except Exception as e:  # surfaced through /api/status
            problems.note("speech model", e)
            self._error = str(e)
        finally:
            self._ready.set()

    def _make(self, name: str):
        from juspeakup.engines import load_engine

        c = self.cfg
        return load_engine(name, hotwords=c.hotwords(), language=c.language or None, device=c.device)

    def wake_soon(self) -> None:
        wake = getattr(self._engine, "wake_soon", None)
        if wake:
            wake()

    def switch(self, name: str) -> None:
        """Change the speech model (downloading it first); the old one works until the new one is ready."""
        self._ready.wait()
        from juspeakup.engines.speech import SpeechModel

        if isinstance(self._engine, SpeechModel):
            self._engine.swap(lambda: self._make(name))
        else:  # the first model never loaded (or a test engine)
            self._engine = SpeechModel(lambda: self._make(name)).wake()
        self._error = None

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


class LearnBody(BaseModel):
    heard: str
    wanted: str
    forget: bool = False


class LanguageBody(BaseModel):
    language: str
    download: bool = False


class ChatTurn(BaseModel):
    role: str
    content: str


class AskBody(BaseModel):
    question: str
    tags: list[str] | None = None
    history: list[ChatTurn] = []


OPEN_PATHS = {"/setup", "/ca.crt", "/static/style.css", "/manifest.webmanifest", "/static/icon.svg"}
COOKIE = "vv_key"


class SpeakBody(BaseModel):
    text: str
    voice: str = ""
    speed: float | None = None  # None: the speed chosen in Settings


def create_app(cfg: Config | None = None, engine_loader=None, key: str | None = None, llm=None, on_show=None) -> FastAPI:
    """Build the FastAPI app.

    `engine_loader` lets tests inject a fake engine. Requests from other
    devices must carry the access `key` (once via ?key=..., then a cookie);
    requests from this computer never need it.
    """
    from juspeakup.web.net import access_key

    cfg = cfg or load_config()
    vault = Vault(cfg.vault_path)
    vault.empty_trash(older_than_s=24 * 3600)  # deleted entries can be restored for a day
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

    indexing = threading.Lock()

    def index_for_ask() -> None:
        """Embed new recordings now, so a question asked later doesn't wait for it.
        Only while the AI is already loaded: this never loads a model by itself."""
        if not indexing.acquire(blocking=False):
            return
        try:
            if llm.loaded():
                from juspeakup.ai.semantic import SemanticIndex

                SemanticIndex(index(), llm).sync()
        except Exception:  # noqa: BLE001 - the question will do it instead
            pass
        finally:
            indexing.release()

    def queue_topics(eid: str) -> None:
        threading.Thread(target=index_for_ask, daemon=True).start()
        if cfg.auto_topics:
            topic_jobs.put(eid)

    threading.Thread(target=topic_worker, daemon=True).start()

    warming = threading.Lock()

    def warm_ai() -> None:
        """Load the AI models in the background, once at a time."""
        if not warming.acquire(blocking=False):
            return
        try:
            if llm.status().get("ok") and not llm.loaded():
                llm.warm()
        except Exception:  # noqa: BLE001 - a warm-up is only a head start
            pass
        finally:
            warming.release()

    @app.exception_handler(Exception)
    async def note_error(request: Request, exc: Exception):
        problems.note(f"{request.method} {request.scope.get('route').path if request.scope.get('route') else 'page'}", exc)
        return JSONResponse({"detail": "Something went wrong. It was noted for “Report a problem”."}, 500)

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
            return JSONResponse({"detail": "Access key required. On the computer, open JuSpeakUp → Phone → Show my phone code, and scan it."}, 401)
        return HTMLResponse(LOCKED_PAGE, status_code=401)

    # ---------- phone pairing (no terminal): a second, HTTPS listener on the Wi-Fi ----------
    phone: dict = {}

    def _local_only(request: Request) -> None:
        if (request.client.host if request.client else "") not in LOOPBACK:
            raise HTTPException(403, "Pair a phone from the computer itself.")

    @app.post("/api/phone")
    def phone_start(request: Request):
        _local_only(request)
        from juspeakup.web import net

        if not phone:
            import uvicorn

            port = 8766
            import socket as _s

            for cand in range(8766, 8786):
                with _s.socket() as t:
                    try:
                        t.bind(("0.0.0.0", cand))
                        port = cand
                        break
                    except OSError:
                        continue
            crt, keyfile = net.ensure_server_cert()
            srv = uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=port, log_level="warning", log_config=None,
                                                ssl_certfile=str(crt), ssl_keyfile=str(keyfile)))
            threading.Thread(target=srv.run, daemon=True).start()
            phone.update(port=port, server=srv)
        urls = [f"https://{ip}:{phone['port']}/?key={secret}" for ip in net.lan_ips()]
        ts = net.tailscale()
        if ts and (ts.dns_name or ts.ip):
            urls.append(f"https://{ts.dns_name or ts.ip}:{phone['port']}/?key={secret}")
        return {"urls": urls, "port": phone["port"]}

    @app.delete("/api/phone")
    def phone_stop(request: Request):
        _local_only(request)
        if phone:
            phone.pop("server").should_exit = True
            phone.clear()
        return {"ok": True}

    @app.get("/api/qr.svg")
    def qr_svg(request: Request, text: str):
        _local_only(request)
        import io

        import qrcode
        import qrcode.image.svg

        buf = io.BytesIO()
        qrcode.make(text, image_factory=qrcode.image.svg.SvgPathImage, box_size=12, border=2).save(buf)
        return Response(buf.getvalue(), media_type="image/svg+xml")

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

    # ---------- updates (installed Windows app) ----------
    @app.get("/api/update")
    def update_check(force: bool = False):
        from juspeakup import updates

        if not cfg.check_updates:
            return {"enabled": False, "available": False}
        try:
            res = updates.check(force)
        except Exception as e:
            return {"enabled": True, "available": False, "error": str(e)}
        return {"enabled": True, "one_click": updates.installed_app(), **res}

    @app.get("/api/update/progress")
    def update_progress():
        from juspeakup import updates

        return updates.state

    @app.post("/api/update")
    def update_install(request: Request):
        _local_only(request)
        from juspeakup import updates

        if not updates.installed_app():
            raise HTTPException(400, "One-click update is for the installed Windows app. Reinstall or upgrade with your installer.")
        updates.start()
        return {"ok": True}

    # ---------- one-click local AI setup (Ollama) ----------
    pulls: dict = {}

    def pull_models(names: list[str]) -> None:
        import json as _json
        import urllib.request as _u

        for m in names:
            pulls[m] = {"status": "starting", "done": 0, "total": 0}
            try:
                req = _u.Request(llm.url.rstrip("/") + "/api/pull", data=_json.dumps({"model": m}).encode(),
                                 headers={"Content-Type": "application/json"})
                with _u.urlopen(req, timeout=3600) as r:
                    for line in r:
                        ev = _json.loads(line or b"{}")
                        if ev.get("error"):
                            raise RuntimeError(ev["error"])
                        pulls[m] = {"status": ev.get("status", ""), "done": ev.get("completed", pulls[m]["done"]),
                                    "total": ev.get("total", pulls[m]["total"])}
                pulls[m]["status"] = "success"
            except Exception as e:
                pulls[m] = {"status": "error", "error": str(e), "done": 0, "total": 0}

    @app.get("/api/ai/setup")
    def ai_setup_status():
        st = llm.status()
        running = st["error"] is None
        return {"ollama": running, "ok": st["ok"], "missing": st["missing"], "pulls": pulls,
                "models": [llm.model, llm.embed_model],
                "download": "https://ollama.com/download/OllamaSetup.exe" if sys.platform == "win32" else "https://ollama.com/download"}

    @app.post("/api/ai/setup")
    def ai_setup_start():
        st = llm.status()
        if st["error"] is not None:
            raise HTTPException(409, "Ollama isn't running. Install it from ollama.com, then try again.")
        todo = [m for m in st["missing"] if pulls.get(m, {}).get("status") not in ("starting", "pulling manifest")]
        if todo:
            threading.Thread(target=pull_models, args=(todo,), daemon=True).start()
        return {"started": todo}

    @app.post("/api/app/show")
    def app_show():
        if on_show:
            on_show()
        return {"ok": bool(on_show)}

    @app.get("/api/status")
    def status():
        st = {"version": __version__, "vault": str(vault.root), **engine.status}
        if st["state"] == "loading":
            from juspeakup.models import download_progress

            st["download"] = download_progress()
        return st

    # ---------- speaking language (which speech model) ----------
    lang_state: dict = {"busy": None, "error": None}

    def language_info() -> dict:
        from juspeakup.engines import EUROPEAN, LANGUAGES, language_of
        from juspeakup.models import MODELS, download_progress, is_downloaded

        st = engine.status
        return {
            "current": language_of(st["engine"]) if st["state"] == "ready" else None,
            "busy": lang_state["busy"], "error": lang_state["error"],
            "progress": download_progress() if lang_state["busy"] else None,
            "options": [{"id": k, "name": v["name"], "ready": is_downloaded(v["engine"]),
                         "size_mb": MODELS[v["engine"]].size_mb,
                         "detail": EUROPEAN if k == "eu" else "The most accurate choice for English"}
                        for k, v in LANGUAGES.items()],
        }

    @app.get("/api/language")
    def get_language():
        return language_info()

    @app.post("/api/language")
    def set_language(body: LanguageBody):
        """Switch the speech model. A model that isn't here yet is only downloaded with download=true."""
        from juspeakup.config import set_config_value
        from juspeakup.engines import LANGUAGES
        from juspeakup.models import is_downloaded

        if body.language not in LANGUAGES:
            raise HTTPException(400, "Unknown language")
        name = LANGUAGES[body.language]["engine"]
        if not is_downloaded(name) and not body.download:
            raise HTTPException(409, "This language needs a download first.")
        with index_lock:  # one switch at a time
            if lang_state["busy"]:
                raise HTTPException(409, "Still switching. One moment.")
            lang_state.update(busy=body.language, error=None)

        def work() -> None:
            try:
                engine.switch(name)
                cfg.engine = name
                set_config_value("engine", name)
            except Exception as e:  # noqa: BLE001 - shown on the page; the old model keeps working
                problems.note("language switch", e)
                lang_state["error"] = str(e)
            finally:
                lang_state["busy"] = None

        threading.Thread(target=work, daemon=True).start()
        return language_info()

    @app.post("/api/speech/wake")
    def speech_wake():
        """A recording just started: load the speech model if it is resting."""
        engine.wake_soon()
        return {"ok": True}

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
                               capture_output=True, check=False, creationflags=NO_WINDOW)
            if r.returncode != 0:
                raise HTTPException(500, "Could not convert audio")
            tmp.replace(out)
        return FileResponse(out, media_type="audio/mp4")

    @app.patch("/api/entries/{entry_id}")
    def patch_entry(entry_id: str, patch: EntryPatch):
        eid = resolve(entry_id)
        before = vault.load(eid).text
        try:
            vault.update(eid, segment_texts=patch.segments, text=patch.text, tags=patch.tags, title=patch.title)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        out = entry_json(eid)
        if patch.segments is not None or patch.text is not None:
            from juspeakup import learn

            out["learn"] = learn.corrections(before, vault.load(eid).text)
        return out

    @app.post("/api/learn")
    def learn_word(body: LearnBody):
        """Remember a correction (the person said yes), or take it back with forget=true."""
        from juspeakup import learn

        try:
            (learn.forget if body.forget else learn.remember)(body.heard, body.wanted)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return {"ok": True}

    # ---------- report a problem ----------
    @app.get("/api/problem")
    def problem_report(request: Request):
        """The text of a problem report, for the person to read, edit and copy. Nothing is sent."""
        _local_only(request)
        from juspeakup.ai import voice as v
        from juspeakup.dictate import agent

        st = engine.status
        ai = llm.status()
        ready, rec = v.is_downloaded(), agent.current
        facts = {
            "Speech model": st.get("engine") or problems.scrub(f"{st['state']} {st.get('error', '')}"),
            "Ju's voice": "ready" if ready else "not downloaded",
            "Local AI": "ready" if ai["ok"] else ("models missing" if ai["missing"] else "Ollama isn't running"),
        }
        if rec is not None:
            facts["Floating Ju"] = f"{rec.state}, {'talk' if rec.mode == 'talk' else 'typing'} mode"
        return {"report": problems.report(facts), "url": "https://github.com/KaunteyAcharya/just-speak-up/issues/new"}

    @app.delete("/api/entries/{entry_id}")
    def delete_entry(entry_id: str):
        eid = resolve(entry_id)
        vault.trash(eid)  # recoverable for a while: Undo calls /api/entries/restore
        return {"deleted": eid}

    @app.post("/api/entries/restore")
    def restore_entries(body: dict):
        return {"restored": [i for i in body.get("ids", []) if vault.restore(str(i))]}

    def _pick(rule: str, ids: list[str] | None) -> list[str]:
        """Which entries a clean-up rule covers. Pinned entries are always left alone."""
        from datetime import datetime, timedelta

        now = datetime.now()
        out = []
        for f in vault.json_files():
            eid = f.stem
            if ids is not None and eid not in ids:
                continue
            try:
                e = vault.load(eid)
            except Exception:  # noqa: BLE001
                continue
            if "pinned" in e.tags:
                continue
            age = now - e.created
            dictation = "dictation" in e.tags
            if (rule == "selected"
                    or (rule == "today" and e.created.date() == now.date())
                    or (rule == "dictation_week" and dictation and age > timedelta(days=7))
                    or (rule == "audio_month" and age > timedelta(days=30) and e.has_audio)
                    or (rule == "all")):
                out.append(eid)
        return out

    @app.get("/api/storage")
    def storage():
        audio = text = 0
        for f in vault.json_files():
            s = vault.size_of(f.stem)
            audio, text = audio + s["audio"], text + s["text"]
        return {"entries": len(vault.json_files()), "audio_bytes": audio, "text_bytes": text}

    @app.post("/api/entries/bulk")
    def bulk(body: dict):
        """{rule: selected|today|dictation_week|audio_month|all, ids?, action: delete|remove_audio, dry_run?}"""
        action = body.get("action", "delete")
        if action not in ("delete", "remove_audio"):
            raise HTTPException(400, "Unknown action")
        ids = body.get("ids")
        chosen = _pick(str(body.get("rule", "selected")), [str(i) for i in ids] if ids is not None else None)
        sizes = [vault.size_of(i) for i in chosen]
        freed = sum(s["audio"] + (s["text"] if action == "delete" else 0) for s in sizes)
        if not body.get("dry_run"):
            for i in chosen:
                vault.trash(i) if action == "delete" else vault.remove_audio(i)
        return {"ids": chosen, "count": len(chosen), "bytes": freed, "done": not body.get("dry_run")}

    @app.post("/api/transcribe")
    def transcribe(file: UploadFile = File(...), tags: str = Form(""), title: str = Form(""), recorded: str = Form("")):
        """Upload a recording (browser mic or any audio file); returns the saved entry."""
        from juspeakup import learn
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
            learn.apply_to(tr)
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

    @app.get("/api/settings/app")
    def get_app_settings():
        return {"check_updates": cfg.check_updates, "user_name": cfg.user_name, "about_me": cfg.about_me,
                "voice_name": cfg.voice_name, "voice_speed": cfg.voice_speed}

    @app.put("/api/settings/app")
    def put_app_settings(body: dict):
        from juspeakup.config import set_config_value

        if "voice_speed" in body:
            cfg.voice_speed = round(min(1.5, max(0.7, float(body["voice_speed"]))), 2)
            set_config_value("voice_speed", cfg.voice_speed)
        if "voice_name" in body:
            from juspeakup.ai import voice as v

            if body["voice_name"] in v.VOICES:
                cfg.voice_name = body["voice_name"]
                set_config_value("voice_name", cfg.voice_name)
        if "ju_color" in body:
            if body["ju_color"] in ("volt", "ember", "tide", "bloom", "nova", "flare"):
                cfg.ju_color = body["ju_color"]
                set_config_value("ju_color", cfg.ju_color)
                try:  # recolour the floating Ju when it runs in this process
                    from juspeakup.dictate import bubble

                    bubble.set_personality(cfg.ju_color)
                except Exception:  # noqa: BLE001 - no display or no tkinter: the page still changes
                    pass
        if "about_me" in body:
            cfg.about_me = str(body["about_me"]).strip()[:1500]
            set_config_value("about_me", cfg.about_me)
        if "user_name" in body:
            cfg.user_name = str(body["user_name"]).strip()[:60]
            set_config_value("user_name", cfg.user_name)
        if "check_updates" in body:
            cfg.check_updates = bool(body["check_updates"])
            set_config_value("check_updates", cfg.check_updates)
        return get_app_settings()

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
        from juspeakup import learn
        from juspeakup.audio.io import load_audio
        from juspeakup.dictate.cleanup import clean
        from juspeakup.engines import english_only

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
        english = english_only(tr)
        if mode == "llm":
            with ai_lock:
                text = clean(tr.text, "llm", llm, english=english)
        else:
            text = clean(tr.text, mode, english=english)
        fin = extras.finish(text)
        if fin.action == "undo":
            return {"text": "", "id": None, "action": "undo"}
        text = fin.text
        eid = None
        if save and cfg.dictate_save and text and fin.action != "snippet":
            learn.apply_to(tr)
            eid = vault.save(tr, audio=audio if cfg.keep_audio else None, tags=["dictation"]).id
            queue_topics(eid)
        return {"text": text, "id": eid, "action": fin.action}

    # ---------- local AI ----------

    @app.get("/api/home")
    def home_api():
        """Today, this week, to-dos and dates Ju heard (AI only), and what you talk about."""
        from juspeakup.home import home_data

        entries = []
        for f in vault.json_files():
            try:
                entries.append(vault.load(f.stem))
            except Exception:  # noqa: BLE001 - one bad file must not break the page
                continue
        try:
            ai_ok = bool(llm.status().get("ok"))
        except Exception:  # noqa: BLE001
            ai_ok = False
        return home_data(entries, ai_ok=ai_ok)

    def _gather(q: str):
        from juspeakup.collect import gather

        sem = None
        try:
            if llm.status().get("ok"):
                from juspeakup.ai.semantic import SemanticIndex

                sem = SemanticIndex(index(), llm)
        except Exception:  # noqa: BLE001 - keywords and tags still work without AI
            sem = None
        return gather(vault, index(), q, sem=sem), sem is not None

    @app.get("/api/collect")
    def collect(q: str):
        """Every recording about one topic or project, oldest first, with why each matched."""
        items, by_meaning = _gather(q)
        return {"query": q, "items": items, "by_meaning": by_meaning,
                "words": sum(len(x["text"].split()) for x in items),
                "minutes": round(sum(x["duration"] for x in items) / 60, 1)}

    @app.post("/api/collect/summarize")
    def collect_summarize(body: dict):
        from juspeakup.ai.assist import summarize_topic
        from juspeakup.ai.llm import LLMError

        q = str(body.get("q", "")).strip()
        ids = set(body.get("ids") or [])
        items = [x for x in _gather(q)[0] if not ids or x["id"] in ids]
        if not items:
            raise HTTPException(400, "Nothing to summarize")
        try:
            with ai_lock:
                s = summarize_topic(q, items, llm)
        except LLMError as e:
            raise _ai_error(e) from e
        return {"summary": s, "count": len(items)}

    @app.post("/api/collect/export")
    def collect_export(body: dict):
        """One Markdown file with the summary and everything said, also kept in the vault's Topics folder."""
        from juspeakup.collect import as_markdown

        q = str(body.get("q", "")).strip()
        ids = set(body.get("ids") or [])
        items = [x for x in _gather(q)[0] if not ids or x["id"] in ids]
        md = as_markdown(q, items, str(body.get("summary", "")))
        folder = vault.root / "Topics"
        folder.mkdir(exist_ok=True)
        name = re.sub(r"[^\w\- ]+", "", q).strip()[:60] or "topic"
        (folder / f"{name}.md").write_text(md, encoding="utf-8")
        return {"markdown": md, "file": str(folder / f"{name}.md")}

    @app.post("/api/ai/warm")
    def ai_warm():
        """Ju is about to be asked something: start loading the models now. Says if they were loaded."""
        was = llm.loaded()
        if not was:
            threading.Thread(target=warm_ai, daemon=True).start()
        return {"loaded": was}

    @app.get("/api/ai/status")
    def ai_status():
        st = llm.status()
        return {"model": llm.model, "embed_model": llm.embed_model, "url": llm.url, **st,
                "loaded": bool(st.get("ok")) and llm.loaded()}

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
        from juspeakup.ai.assist import name_from

        heard = name_from(body.question)
        if heard and heard != cfg.user_name:  # "Ju, my name is ..."
            from juspeakup.config import set_config_value

            cfg.user_name = heard
            set_config_value("user_name", heard)
        n = len(vault.json_files())
        about = (f"The user has {n} recording{'s' if n != 1 else ''} saved. "
                 f"You're sitting at the edge of their screen; they hold {cfg.dictate_hotkey} to talk to you." + (f" What they told you about themselves: {cfg.about_me}" if cfg.about_me else ""))
        from juspeakup.home import count_ask

        count_ask()
        try:
            with ai_lock:
                sem = SemanticIndex(index(), llm)
                a = answer(body.question, sem, llm, tags=body.tags,
                           history=[t.model_dump() for t in body.history], name=cfg.user_name, about=about)
        except LLMError as e:
            raise _ai_error(e) from e
        return _answer_json(a)

    @app.post("/api/ask/stream")
    def ask_stream(body: AskBody, spoken: bool = False):
        """The answer as it is written (one JSON object per line), so Ju can start speaking early."""
        from fastapi.responses import StreamingResponse

        from juspeakup.ai.assist import answer_stream, name_from
        from juspeakup.ai.llm import LLMError
        from juspeakup.ai.semantic import SemanticIndex

        if not body.question.strip():
            raise HTTPException(400, "Empty question")
        n = len(vault.json_files())
        about = (f"The user has {n} recording{'s' if n != 1 else ''} saved. "
                 f"You're sitting at the edge of their screen; they hold {cfg.dictate_hotkey} to talk to you." + (f" What they told you about themselves: {cfg.about_me}" if cfg.about_me else ""))
        heard = name_from(body.question)
        if heard and heard != cfg.user_name:
            from juspeakup.config import set_config_value

            cfg.user_name = heard
            set_config_value("user_name", heard)

        from juspeakup.home import count_ask

        count_ask()

        def gen():
            try:
                with ai_lock:
                    sem = SemanticIndex(index(), llm)
                    for kind, val in answer_stream(body.question, sem, llm, tags=body.tags, spoken=spoken,
                                                   history=[t.model_dump() for t in body.history],
                                                   name=cfg.user_name, about=about):
                        yield json.dumps({"t": val} if kind == "text" else {"done": True, **_answer_json(val)}) + "\n"
            except LLMError as e:
                yield json.dumps({"error": str(e)}) + "\n"

        return StreamingResponse(gen(), media_type="application/x-ndjson")

    def _answer_json(a):
        return {
            "answer": a.text,
            "cited": a.cited,
            "sources": [
                {"n": i, "id": p.id, "start": p.start, "end": p.end, "text": p.text, "title": p.title,
                 "created": p.created.isoformat(timespec="seconds"), "tags": p.tags}
                for i, p in enumerate(a.sources, 1)
            ],
        }

    # ---------- Ju's voice (Kokoro, local) ----------
    voice_state: dict = {"voice": None, "error": None, "busy": False}
    voice_lock = threading.Lock()

    def get_voice():
        from juspeakup.ai import voice as v

        with voice_lock:
            if voice_state["voice"] is None:
                ju = v.Voice()
                texts = []  # teach it the names in your recordings up front
                for f in vault.json_files()[-2000:]:
                    try:
                        texts.append(vault.load(f.stem).text)
                    except Exception:  # noqa: BLE001
                        continue
                ju.learn(texts)
                voice_state["voice"] = ju
            return voice_state["voice"]

    def voice_download():
        from juspeakup.ai import voice as v

        try:
            v.download()
            get_voice().say("Hi.")  # load it now, so the first answer is quick
        except Exception as e:  # noqa: BLE001
            problems.note("Ju's voice", e)
            voice_state["error"] = str(e)
        finally:
            voice_state["busy"] = False

    @app.get("/api/optional")
    def optional_info():
        """What each optional download is, how big, and whether this computer can run it."""
        from juspeakup import optional

        return optional.info()

    @app.get("/api/voice")
    def voice_status():
        from juspeakup.ai import voice as v

        return {
            "ready": v.is_downloaded(),
            "busy": voice_state["busy"],
            "progress": v.download_progress(),
            "size_mb": v.SIZE_MB,
            "error": voice_state["error"],
            "voices": [{"id": k, "name": n} for k, (_, n) in v.VOICES.items()],
            "default": v.DEFAULT_VOICE,
        }

    @app.post("/api/voice/setup")
    def voice_setup():
        from juspeakup.ai import voice as v

        if not v.is_downloaded() and not voice_state["busy"]:
            voice_state.update(busy=True, error=None)
            threading.Thread(target=voice_download, daemon=True).start()
        return voice_status()

    @app.post("/api/speak")
    def speak(body: SpeakBody):
        """One sentence of Ju's answer as a WAV (the page asks sentence by sentence)."""
        from juspeakup.ai import voice as v

        if not v.is_downloaded():
            raise HTTPException(409, "Ju's voice isn't downloaded yet.")
        text = body.text.strip()[:1200]
        if not text:
            raise HTTPException(400, "Nothing to say")
        speed = cfg.voice_speed if body.speed is None else body.speed
        voice = body.voice or cfg.voice_name or v.DEFAULT_VOICE
        samples, rate = get_voice().say(text, voice=voice, speed=min(1.5, max(0.7, float(speed))))
        return Response(v.to_wav(samples, rate), media_type="audio/wav", headers={"Cache-Control": "no-store"})

    @app.post("/api/voice/warm")
    def voice_warm():
        """Load Ju's voice in the background (the chat calls this when it opens)."""
        from juspeakup.ai import voice as v

        if v.is_downloaded() and (voice_state["voice"] is None or voice_state["voice"].resting) and not voice_state["busy"]:
            threading.Thread(target=lambda: get_voice().say("Hi."), daemon=True).start()
        return {"ok": True}

    @app.post("/api/speak/split")
    def speak_split(body: SpeakBody):
        from juspeakup.ai import voice as v

        return {"sentences": v.sentences(body.text)}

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
