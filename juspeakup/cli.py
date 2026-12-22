"""JuSpeakUp command line."""

from __future__ import annotations

import gc
import sys
import time
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.progress import Progress
from rich.table import Table

from juspeakup import __version__
from juspeakup.config import config_path, load_config, set_config_value

app = typer.Typer(
    help="JuSpeakUp: free, fully local speech-to-text with a searchable voice history.",
    no_args_is_help=True,
    add_completion=False,
)
console = Console()

AUDIO_EXTS = {".wav", ".mp3", ".m4a", ".flac", ".ogg", ".opus", ".webm", ".mp4", ".aac", ".wma", ".mkv", ".mov"}

if sys.platform == "win32":  # make Unicode transcripts print on old consoles
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except Exception:
            pass


@app.command()
def transcribe(
    path: Annotated[Path, typer.Argument(help="Audio/video file, or a folder of them.", exists=True)],
    engine: Annotated[str, typer.Option("--engine", "-e", help="auto or an engine name (see `juspeakup doctor`).")] = "",
    fmt: Annotated[str, typer.Option("--format", "-f", help="txt, md, srt or json.")] = "txt",
    out: Annotated[Path | None, typer.Option("--out", "-o", help="Write next to this path instead of printing.")] = None,
    language: Annotated[str | None, typer.Option("--language", "-l", help="Language code; '' = auto-detect.")] = None,
    no_vad: Annotated[bool, typer.Option("--no-vad", help="Skip voice activity detection.")] = False,
    save: Annotated[bool, typer.Option("--save", "-s", help="Also add each file to the vault.")] = False,
    tag: Annotated[list[str] | None, typer.Option("--tag", "-t", help="Tag(s) for saved entries.")] = None,
) -> None:
    """Transcribe a file or every audio file in a folder (optionally saving to the vault)."""
    from juspeakup.audio.io import load_audio
    from juspeakup.engines import load_engine
    from juspeakup.export import render

    cfg = load_config()
    lang = cfg.language if language is None else language
    files = (
        sorted(p for p in path.rglob("*") if p.suffix.lower() in AUDIO_EXTS)
        if path.is_dir()
        else [path]
    )
    if not files:
        raise typer.BadParameter(f"No audio files found in {path}")
    t0 = time.perf_counter()
    eng = load_engine(engine or cfg.engine, hotwords=cfg.hotwords(), language=lang or None, device=cfg.device)
    console.print(f"[dim]engine: {eng.name} (loaded in {time.perf_counter() - t0:.1f}s)[/dim]", highlight=False)

    for f in files:
        audio = load_audio(f)
        t1 = time.perf_counter()
        with Progress(console=console, transient=True) as prog:
            task = prog.add_task(f"{f.name}", total=None)
            tr = eng.transcribe(
                audio,
                use_vad=cfg.vad and not no_vad,
                normalize=cfg.normalize,
                progress=lambda i, n, t=task: prog.update(t, completed=i, total=n),
            )
        dt = time.perf_counter() - t1
        if save:
            from datetime import datetime

            e = _vault(cfg).save(
                tr, audio=audio if cfg.keep_audio else None,
                created=datetime.fromtimestamp(f.stat().st_mtime), tags=tag, source=f.name,
            )
            console.print(f"[green]saved[/green] {e.id}", highlight=False)
        text = render(tr, fmt)
        if out or len(files) > 1:
            if out and len(files) == 1 and not out.is_dir():
                dest = out
            else:
                dest = (out or f.parent) / f"{f.stem}.{fmt}"
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(text, encoding="utf-8")
            console.print(f"[green]✓[/green] {f.name} → {dest}  ({tr.duration:.1f}s audio in {dt:.1f}s)")
        else:
            sys.stdout.write(text)
            console.print(f"[dim]{tr.duration:.1f}s audio in {dt:.1f}s ({tr.duration / max(dt, 1e-6):.1f}× real time)[/dim]", highlight=False)


def _vault(cfg):
    from juspeakup.storage.vault import Vault

    return Vault(cfg.vault_path)


def _index(cfg):
    from juspeakup.search.index import Index

    idx = Index(_vault(cfg))
    idx.sync()
    return idx


def _parse_date(s: str | None, end: bool = False):
    """'2026-12-11', '2026-12', 'today', 'yesterday', '7d' -> datetime."""
    from datetime import datetime, timedelta

    if not s:
        return None
    now = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    if s == "today":
        d = now
    elif s == "yesterday":
        d = now - timedelta(days=1)
    elif s.endswith("d") and s[:-1].isdigit():
        return now - timedelta(days=int(s[:-1]))
    elif len(s) == 7:
        d = datetime.strptime(s, "%Y-%m")
        if end:
            return (d + timedelta(days=32)).replace(day=1)
        return d
    else:
        d = datetime.fromisoformat(s)
    return d + timedelta(days=1) if end and len(s) <= 10 else d


def _clock(t: float) -> str:
    m, s = divmod(int(t), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02}:{s:02}" if h else f"{m:02}:{s:02}"


@app.command()
def record(
    tag: Annotated[list[str] | None, typer.Option("--tag", "-t", help="Tag(s) for this entry.")] = None,
    title: Annotated[str, typer.Option(help="Optional title.")] = "",
    engine: Annotated[str, typer.Option("--engine", "-e")] = "",
    max_minutes: Annotated[float | None, typer.Option(help="Stop automatically after this long.")] = None,
    mic: Annotated[str | None, typer.Option(help="Input device name or number (default: system mic).")] = None,
) -> None:
    """Record from the microphone, transcribe, and save to the vault. Press Enter to stop."""
    import threading

    from juspeakup.audio.record import record as rec
    from juspeakup.engines import load_engine

    cfg = load_config()
    holder: dict = {}

    def load():  # warm the model up while you speak
        holder["eng"] = load_engine(engine or cfg.engine, hotwords=cfg.hotwords(), language=cfg.language or None, device=cfg.device)

    t = threading.Thread(target=load, daemon=True)
    t.start()
    device = int(mic) if mic and mic.isdigit() else mic
    audio = rec(device=device, max_seconds=max_minutes * 60 if max_minutes else None, console=console)
    if audio.size < 16000 * 0.5:
        console.print("[yellow]Nothing recorded.[/yellow]")
        raise typer.Exit(1)
    with console.status("Transcribing …"):
        t.join()
        tr = holder["eng"].transcribe(audio, use_vad=cfg.vad, normalize=cfg.normalize)
        e = _vault(cfg).save(tr, audio=audio if cfg.keep_audio else None, tags=tag, title=title)
    for s in tr.segments:
        console.print(f"[dim][{_clock(s.start)}][/dim] {s.text}", highlight=False)
    if not tr.segments:
        console.print("[yellow](no speech recognized)[/yellow]")
    console.print(f"[green]saved[/green] {e.id}  [dim]{_vault(cfg).paths(e.id)['md']}[/dim]", highlight=False)


@app.command()
def search(
    query: Annotated[str, typer.Argument(help='Words to find. "exact phrase" and OR work.')],
    since: Annotated[str | None, typer.Option(help="YYYY-MM-DD, YYYY-MM, today, yesterday or Nd (e.g. 7d).")] = None,
    until: Annotated[str | None, typer.Option(help="Same formats as --since (inclusive).")] = None,
    tag: Annotated[list[str] | None, typer.Option("--tag", "-t", help="Only entries with this tag.")] = None,
    limit: Annotated[int, typer.Option("-n")] = 20,
) -> None:
    """Full-text search across everything you have said."""
    idx = _index(load_config())
    hits = idx.search(query, since=_parse_date(since), until=_parse_date(until, end=True), tags=tag, limit=limit)
    if not hits:
        console.print("No matches.")
        raise typer.Exit(1)
    for h in hits:
        from rich.markup import escape

        snippet = escape(h.snippet).replace("\x02", "[bold yellow]").replace("\x03", "[/bold yellow]")
        tags = f" [magenta]#{' #'.join(h.tags)}[/magenta]" if h.tags else ""
        console.print(f"[cyan]{h.id}[/cyan] [dim]@{_clock(h.start)}[/dim]{tags}\n   {snippet}")


@app.command("list")
def list_cmd(
    since: Annotated[str | None, typer.Option(help="YYYY-MM-DD, today, 7d …")] = None,
    tag: Annotated[list[str] | None, typer.Option("--tag", "-t")] = None,
    limit: Annotated[int, typer.Option("-n")] = 20,
) -> None:
    """Show the most recent entries."""
    rows = _index(load_config()).recent(since=_parse_date(since), tags=tag, limit=limit)
    t = Table("id", "length", "tags", "start of transcript")
    for r in rows:
        t.add_row(r["id"], _clock(r["duration"]), " ".join(r["tags"]), (r["title"] or r["preview"])[:70])
    console.print(t)


@app.command()
def show(entry: Annotated[str, typer.Argument(help="Entry id, a unique prefix of it, or 'last'.")] = "last") -> None:
    """Print one entry with timestamps."""
    v = _vault(load_config())
    try:
        e = v.load(v.resolve(entry))
    except KeyError as err:
        raise typer.BadParameter(str(err)) from err
    console.print(f"[bold]{e.title or e.id}[/bold]  [dim]{e.created:%Y-%m-%d %H:%M} · {_clock(e.duration)} · {e.engine} · {e.device}[/dim]", highlight=False)
    if e.tags:
        console.print("[magenta]#" + " #".join(e.tags) + "[/magenta]")
    for s in e.segments:
        console.print(f"[dim][{_clock(s.start)}][/dim] {s.text}", highlight=False)
    p = v.paths(e.id)
    console.print(f"[dim]{p['md']}" + (f"\n{p['opus']}" if e.has_audio else "") + "[/dim]", highlight=False)


@app.command()
def export(
    entry: Annotated[str | None, typer.Argument(help="Entry id/prefix/'last'. Omit with --all.")] = None,
    fmt: Annotated[str, typer.Option("--format", "-f", help="md, txt, srt or json.")] = "md",
    out: Annotated[Path | None, typer.Option("--out", "-o", help="File (one entry) or folder (--all).")] = None,
    all_: Annotated[bool, typer.Option("--all", help="Export every entry (use with --since/--tag).")] = False,
    since: Annotated[str | None, typer.Option()] = None,
    tag: Annotated[list[str] | None, typer.Option("--tag", "-t")] = None,
) -> None:
    """Export entries as md, txt, srt or json."""
    from juspeakup.export import render

    cfg = load_config()
    v = _vault(cfg)
    if all_:
        ids = [r["id"] for r in _index(cfg).recent(since=_parse_date(since), tags=tag, limit=10**9)]
    elif entry:
        ids = [v.resolve(entry)]
    else:
        raise typer.BadParameter("Give an entry id or --all")
    if len(ids) > 1 or (out and out.is_dir()) or all_:
        folder = out or Path("juspeakup-export")
        folder.mkdir(parents=True, exist_ok=True)
        for eid in ids:
            (folder / f"{eid}.{fmt}").write_text(render(v.load(eid).as_transcript(), fmt), encoding="utf-8")
        console.print(f"[green]✓[/green] {len(ids)} entries → {folder}")
        return
    text = render(v.load(ids[0]).as_transcript(), fmt)
    if out:
        out.write_text(text, encoding="utf-8")
        console.print(f"[green]✓[/green] {out}")
    else:
        sys.stdout.write(text)


@app.command()
def tag(
    entry: Annotated[str, typer.Argument(help="Entry id/prefix/'last'.")],
    tags: Annotated[list[str] | None, typer.Argument(help="Tags to add.")] = None,
    remove: Annotated[list[str] | None, typer.Option("--remove", "-r", help="Tag to remove.")] = None,
) -> None:
    """Add or remove tags on an entry."""
    v = _vault(load_config())
    eid = v.resolve(entry)
    cur = set(v.load(eid).tags) | {t.lstrip("#") for t in tags or []}
    cur -= {t.lstrip("#") for t in remove or []}
    e = v.update(eid, tags=sorted(cur))
    console.print(f"{eid}: " + (" ".join("#" + t for t in e.tags) or "(no tags)"))


@app.command()
def delete(
    entry: Annotated[str, typer.Argument(help="Entry id/prefix/'last'.")],
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Don't ask for confirmation.")] = False,
) -> None:
    """Delete an entry's audio and transcript files."""
    v = _vault(load_config())
    eid = v.resolve(entry)
    if not yes and not typer.confirm(f"Delete {eid} (audio + transcript)?"):
        raise typer.Exit(1)
    v.delete(eid)
    console.print(f"deleted {eid}")


@app.command()
def reindex() -> None:
    """Rebuild the search index from the vault files."""
    cfg = load_config()
    from juspeakup.search.index import Index

    n = Index(_vault(cfg)).rebuild()
    console.print(f"Indexed {n} entries from {cfg.vault_path}")


def _free_port(host: str, start: int, tries: int = 20) -> int:
    """First port from `start` that is really free.

    Windows lets 0.0.0.0:<port> be bound even while another program holds
    127.0.0.1:<port>, after which "localhost" reaches that other program. So
    a port only counts as free if nothing answers on it locally AND it binds.
    """
    import socket

    for p in range(start, start + tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as c:
            c.settimeout(0.3)
            if c.connect_ex(("127.0.0.1", p)) == 0:
                continue  # someone is already listening
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((host, p))
                return p
            except OSError:
                continue
    raise typer.BadParameter(f"Ports {start}-{start + tries - 1} are all in use; pass --port")


@app.command()
def serve(
    lan: Annotated[bool, typer.Option("--lan", help="Open to your phone/other devices: HTTPS + access key + QR code.")] = False,
    host: Annotated[str | None, typer.Option(help="Bind address (default 127.0.0.1, or 0.0.0.0 with --lan).")] = None,
    port: Annotated[int, typer.Option()] = 8765,
    https: Annotated[bool | None, typer.Option("--https/--http", help="HTTPS with a local certificate (default: on with --lan).")] = None,
    open_browser: Annotated[bool | None, typer.Option("--open/--no-open", help="Open the browser on this computer (default: yes, except with --lan).")] = None,
    reset_key: Annotated[bool, typer.Option("--reset-key", help="Make a new access key (logs out all phones).")] = False,
) -> None:
    """Start the web UI. Use --lan to record from your phone."""
    import threading
    import webbrowser

    import uvicorn

    from juspeakup.web import net
    from juspeakup.web.app import create_app

    host = host or ("0.0.0.0" if lan else "127.0.0.1")
    use_https = lan if https is None else https
    port = _free_port(host, port)
    key = net.reset_access_key() if reset_key else net.access_key()
    scheme = "https" if use_https else "http"
    ssl = {}
    if use_https:
        crt, keyfile = net.ensure_server_cert()
        ssl = {"ssl_certfile": str(crt), "ssl_keyfile": str(keyfile)}

    local = f"{scheme}://localhost:{port}"
    console.print(f"JuSpeakUp on this computer: [bold]{local}[/bold]   (Ctrl+C to stop)")
    if host == "0.0.0.0":
        urls = [f"{scheme}://{ip}:{port}/?key={key}" for ip in net.lan_ips()]
        ts = net.tailscale()
        if ts and (ts.dns_name or ts.ip):
            urls.append(f"{scheme}://{ts.dns_name or ts.ip}:{port}/?key={key}")
        if urls:
            console.print("\n[bold]On your phone[/bold] (same Wi-Fi), scan this or open the link:")
            _print_qr(urls[0])
            for u in urls:
                console.print(f"  {u}", highlight=False)
            if ts:
                console.print("  [dim](the last link works from anywhere on your Tailscale network)[/dim]")
        else:
            console.print("[yellow]No network address found. Are you connected to Wi-Fi?[/yellow]")
        console.print(
            "\n[dim]The ?key= part pairs the phone once; keep it private (new key: --reset-key)."
            + ("\nFirst visit shows a certificate warning: open /setup on the phone to remove it for good." if use_https else "")
            + ("\nWindows: allow the firewall prompt for Private networks." if sys.platform == "win32" else "")
            + "[/dim]"
        )
        if not use_https:
            console.print("[yellow]Plain HTTP: phone browsers will block the microphone (uploads still work).[/yellow]")
    if open_browser is None:
        open_browser = not lan  # --lan is for the phone; the laptop would only see a cert warning
    if open_browser:
        threading.Timer(1.5, lambda: webbrowser.open(local)).start()
    uvicorn.run(create_app(key=key), host=host, port=port, log_level="warning", **ssl)


def _print_qr(text: str) -> None:
    """Show a QR code in the terminal (half-height blocks, works in Windows Terminal)."""
    import qrcode

    qr = qrcode.QRCode(border=2, error_correction=qrcode.constants.ERROR_CORRECT_L)
    qr.add_data(text)
    qr.make(fit=True)
    m = qr.get_matrix()
    if len(m) % 2:
        m.append([False] * len(m[0]))
    lines = []
    for y in range(0, len(m), 2):
        row = ""
        for top, bottom in zip(m[y], m[y + 1], strict=True):
            row += {(True, True): "█", (True, False): "▀", (False, True): "▄", (False, False): " "}[(top, bottom)]
        lines.append(row)
    console.print("\n".join(lines), style="black on white", highlight=False)


@app.command("eval")
def eval_cmd(
    engines: Annotated[str, typer.Option(help="Comma-separated engines to compare.")] = "parakeet-v2,parakeet-v3,qwen3-asr-0.6b,whisper-turbo",
    n: Annotated[int, typer.Option(help="LibriSpeech test-clean utterances to use.")] = 200,
    long: Annotated[bool, typer.Option(help="Also test long recordings built from the same clips.")] = True,
    clips: Annotated[Path | None, typer.Option(help="Folder of your own clips with .txt references.")] = None,
    ablate: Annotated[str, typer.Option(help="Engine to re-run with normalization on and VAD off ('' to skip).")] = "parakeet-v2",
    out: Annotated[Path, typer.Option(help="Where to write results.md/json.")] = Path("eval"),
) -> None:
    """Measure WER and speed of every engine on public and your own test clips."""
    from juspeakup import evaluate as ev
    from juspeakup.engines import load_engine

    console.print(f"Loading {n} LibriSpeech test-clean clips …")
    items = ev.librispeech(n)
    sets = [("librispeech-clean", items)]
    if long:
        sets.append(("long-form (~3 min)", ev.make_long(items)))
    if clips:
        own = ev.user_clips(clips)
        if own:
            sets.append(("your clips", own))
        else:
            console.print(f"[yellow]No audio+.txt pairs in {clips}[/yellow]")

    results = []
    names = [e.strip() for e in engines.split(",") if e.strip()]
    for name in names:
        try:
            eng = load_engine(name)
        except Exception as e:
            console.print(f"[red]Skipping {name}: {e}[/red]")
            continue
        for label, data in sets:
            r = ev.run_one(eng, data, label)
            results.append(r)
            console.print(f"  {name:16} {label:20} WER {r.wer * 100:5.2f}%  {r.rtfx:6.1f}× real time")
        if name == ablate:
            for variant, kw in (("with loudness norm", {"normalize": True}), ("no VAD", {"use_vad": False})):
                for label, data in sets:
                    r = ev.run_one(eng, data, label, variant=variant, **kw)
                    results.append(r)
                    console.print(f"  {name:16} {label:20} WER {r.wer * 100:5.2f}%  [{variant}]")
        del eng
        gc.collect()  # keep only one model in RAM at a time

    md = ev.save(results, out)
    console.print(f"\n{ev.to_markdown(results)}\nSaved to {md}")


@app.command()
def dictate(
    hotkey: Annotated[str | None, typer.Option("--hotkey", "-k", help="Hold-to-talk keys, e.g. ctrl+alt, ctrl_r, f9.")] = None,
    bubble: Annotated[bool, typer.Option("--bubble/--no-bubble", help="Show the floating mic bubble.")] = True,
    cleanup: Annotated[str | None, typer.Option("--cleanup", help="off | basic | llm (local AI rewrite).")] = None,
    save: Annotated[bool | None, typer.Option("--save/--no-save", help="Keep dictations in the vault.")] = None,
    engine: Annotated[str | None, typer.Option("--engine", "-e")] = None,
) -> None:
    """Type with your voice in any app: hold the hotkey (or click the bubble), speak, release."""
    from juspeakup.dictate.agent import Dictator, claim_ju, listen_hotkey

    if not claim_ju():
        console.print("[yellow]Ju is already running on this computer.[/yellow] Use that one, or right-click it → Quit first.")
        raise typer.Exit(1)
    from juspeakup.engines import load_engine

    cfg = load_config()
    hotkey = hotkey or cfg.dictate_hotkey
    cleanup = cleanup or cfg.dictate_cleanup
    keep = cfg.dictate_save if save is None else save
    from juspeakup.ai.llm import LLM

    llm = LLM.from_config(cfg)  # also used for "make this shorter" rewrites of selected text
    if not llm.status()["ok"]:
        if cleanup == "llm":
            console.print("[yellow]Local AI not available; using basic cleanup.[/yellow]")
            cleanup = "basic"
        llm = None

    def saver(tr, audio):
        _vault(cfg).save(tr, audio=audio if cfg.keep_audio else None, tags=["dictation"])

    from juspeakup.dictate.askju import Asker
    from juspeakup.engines.speech import SpeechModel

    d = Dictator(
        engine_loader=SpeechModel(
            lambda: load_engine(engine or cfg.engine, hotwords=cfg.hotwords(), language=cfg.language or None, device=cfg.device)).wake,
        cleanup=cleanup, method=cfg.dictate_method, save=saver if keep else None, llm=llm,
        live=cfg.dictate_live, whisper=cfg.dictate_whisper,
        asker=Asker("http://127.0.0.1:8765"),  # talk mode asks `juspeakup serve`
        mode=cfg.ju_mode, on_mode=lambda m: set_config_value("ju_mode", m),
    )
    _log_to_file()
    d.listeners.append(lambda: console.print(f"[dim]{d.state}:[/dim] {d.message}", highlight=False))
    listen_hotkey(hotkey, d)
    console.print(
        f"[bold]JuSpeakUp dictation[/bold]: hold [cyan]{hotkey}[/cyan] (or click the bubble), speak, release. "
        "Text is typed where your cursor is. Ctrl+C here to quit."
    )
    try:
        if bubble:
            from juspeakup.dictate.bubble import Bubble, set_personality

            set_personality(cfg.ju_color)
            Bubble(d, hotkey).run()
        else:
            while True:
                time.sleep(1)
    except KeyboardInterrupt:
        pass


@app.command("app")
def desktop_app(
    open_browser: Annotated[bool, typer.Option("--open/--no-open", help="Open the JuSpeakUp page now.")] = True,
    port: Annotated[int, typer.Option()] = 8765,
) -> None:
    """The desktop app: the JuSpeakUp page plus Ju for dictation, in one program (what the installer runs)."""
    import threading
    import webbrowser

    import uvicorn

    from juspeakup.dictate.agent import Dictator, listen_hotkey
    from juspeakup.engines import load_engine
    from juspeakup.engines.speech import SpeechModel
    from juspeakup.web import net
    from juspeakup.web.app import create_app

    cfg = load_config()
    from juspeakup import problems
    from juspeakup.paths import config_dir

    problems.watch()
    marker = config_dir() / "app.url"
    running = _running_app(marker)
    if running:  # already open: bring up its window (second click on the shortcut)
        import urllib.request

        try:
            urllib.request.urlopen(urllib.request.Request(running + "/api/app/show", method="POST"), timeout=2)
        except Exception:
            webbrowser.open(running)
        return

    from juspeakup.dictate.agent import claim_ju

    if not claim_ju():  # a Ju from `juspeakup dictate` (or an older install) is already on screen
        _tell("Ju is already running on this computer (maybe from a terminal, 'juspeakup dictate').\n\n"
              "Right-click that Ju and choose Quit, then open JuSpeakUp again.")
        return

    # one speech model in memory for the page and for dictation; it rests when nobody speaks
    speech = SpeechModel(lambda: load_engine(cfg.engine, hotwords=cfg.hotwords(), language=cfg.language or None, device=cfg.device))

    from juspeakup.ai.llm import LLM

    llm = LLM.from_config(cfg)
    if not llm.status()["ok"]:
        llm = None
    port = _free_port("127.0.0.1", port)
    url = f"http://localhost:{port}"
    shown = []  # set below: opens the app window (for a second click on the shortcut)
    web = create_app(cfg=cfg, engine_loader=speech.wake, key=net.access_key(), on_show=lambda: shown and shown[0]())
    server = uvicorn.Server(uvicorn.Config(web,
                                           host="127.0.0.1", port=port, log_level="warning", log_config=None))
    threading.Thread(target=server.run, daemon=True).start()
    marker.write_text(url, encoding="utf-8")

    def saver(tr, audio):
        _vault(cfg).save(tr, audio=audio if cfg.keep_audio else None, tags=["dictation"])

    from juspeakup.dictate.askju import Asker

    wins: list = []  # the app window, once made below

    def on_mode(m):
        set_config_value("ju_mode", m)
        from juspeakup.ai import voice as v

        if m == "talk" and not v.is_downloaded() and wins:
            wins[0].open("/?setup=voice")  # offers the voice; downloads only on "yes"

    d = Dictator(engine_loader=speech.wake, cleanup=cfg.dictate_cleanup if llm or cfg.dictate_cleanup != "llm" else "basic",
                 method=cfg.dictate_method, save=saver if cfg.dictate_save else None, llm=llm,
                 live=cfg.dictate_live, whisper=cfg.dictate_whisper, asker=Asker(url),
                 mode=cfg.ju_mode, on_mode=lambda m: on_mode(m))
    _log_to_file()
    listen_hotkey(cfg.dictate_hotkey, d)
    win = _Window(url)

    def offer_voice():  # the page shows what the voice is and downloads it only on "yes"
        win.open("/?setup=voice")

    d.asker.on_need_voice = offer_voice
    wins.append(win)
    shown.append(win.open)
    if open_browser:
        threading.Timer(1.0, win.open).start()
    from juspeakup.dictate.bubble import Bubble, set_personality

    try:
        set_personality(cfg.ju_color)
        Bubble(d, cfg.dictate_hotkey, on_open=win.open).run()
    except KeyboardInterrupt:
        pass
    finally:
        win.close()
        server.should_exit = True
        marker.unlink(missing_ok=True)


@app.command("window", hidden=True)
def app_window(url: str) -> None:
    """Show the JuSpeakUp page in its own app window (used by `juspeakup app`)."""
    import webview

    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
    from juspeakup.paths import config_dir

    webview.create_window("JuSpeakUp", url, width=1280, height=860, min_size=(420, 560), background_color="#fff7f5")
    webview.start(private_mode=False, storage_path=str(config_dir() / "window"))


class _Window:
    """The app window runs in its own process (it and Ju's bubble each need a main thread)."""

    def __init__(self, url: str) -> None:
        self.url, self.proc = url, None
        self._url = url

    def _cmd(self) -> list[str]:
        if getattr(sys, "frozen", False):
            return [sys.executable, "window", self._url]
        return [sys.executable, "-m", "juspeakup.cli", "window", self._url]

    def open(self, path: str = "") -> None:
        import subprocess
        import webbrowser

        NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

        url = self.url + path
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()  # reopen in front
        try:
            import webview  # noqa: F401

            self._url = url
            self.proc = subprocess.Popen(self._cmd(), creationflags=NO_WINDOW)
        except Exception:
            webbrowser.open(url)  # no window support here: use the browser

    def close(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()


def _tell(message: str) -> None:
    """A small message box (the desktop app has no console to print to)."""
    try:
        import tkinter as tk
        from tkinter import messagebox

        root = tk.Tk()
        root.withdraw()
        messagebox.showinfo("JuSpeakUp", message)
        root.destroy()
    except Exception:
        console.print(message)


def _log_to_file() -> None:
    """Dictation notes (which app text was typed into) go to ju.log in the settings folder."""
    import logging
    from logging.handlers import RotatingFileHandler

    from juspeakup.paths import config_dir

    h = RotatingFileHandler(config_dir() / "ju.log", maxBytes=200_000, backupCount=1, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    lg = logging.getLogger("juspeakup.dictate")
    lg.setLevel(logging.INFO)
    lg.addHandler(h)


def _running_app(marker) -> str | None:
    """URL of a JuSpeakUp app that is already running, if any."""
    import urllib.request

    try:
        url = marker.read_text(encoding="utf-8").strip()
        with urllib.request.urlopen(url + "/api/status", timeout=1) as r:
            return url if r.status == 200 else None
    except Exception:
        return None


def _llm_or_exit(cfg):
    from juspeakup.ai.llm import LLM

    llm = LLM.from_config(cfg)
    st = llm.status()
    if not st["ok"]:
        if st["missing"]:
            console.print("[red]Missing local AI models.[/red] Run: " + "; ".join(f"ollama pull {m}" for m in st["missing"]))
        else:
            console.print(f"[red]No local AI server at {cfg.llm_url}.[/red] Install Ollama (https://ollama.com), then: ollama pull {cfg.llm_model}; ollama pull {cfg.embed_model}")
        raise typer.Exit(1)
    return llm


@app.command()
def summarize(entry: Annotated[str, typer.Argument(help="Entry id, prefix or 'last'.")] = "last") -> None:
    """Summarize a recording with the local AI (key points, decisions, action items) and save it."""
    from juspeakup.ai.assist import summarize_entry

    cfg = load_config()
    llm = _llm_or_exit(cfg)
    v = _vault(cfg)
    eid = v.resolve(entry)
    with console.status("Summarizing with the local AI …") as st:
        s = summarize_entry(v, eid, llm, progress=lambda i, n: st.update(f"Summarizing part {i} of {n} …"))
    from rich.markdown import Markdown

    console.print(Markdown(s))
    console.print(f"[green]saved[/green] to {v.paths(eid)['md']}", highlight=False)


@app.command()
def ask(
    question: Annotated[list[str], typer.Argument(help="Your question, e.g. what did I say about the budget?")],
    tag: Annotated[list[str] | None, typer.Option("--tag", "-t")] = None,
) -> None:
    """Ask a question about everything you have recorded; answers cite the recordings."""
    from juspeakup.ai.assist import answer
    from juspeakup.ai.semantic import SemanticIndex

    cfg = load_config()
    llm = _llm_or_exit(cfg)
    sem = SemanticIndex(_index(cfg), llm)
    with Progress(console=console, transient=True) as prog:
        task = prog.add_task("Indexing recordings for search by meaning", total=None)
        sem.sync(progress=lambda i, n: prog.update(task, completed=i, total=n))
    with console.status("Thinking …"):
        a = answer(" ".join(question), sem, llm, tags=tag)
    from rich.markdown import Markdown

    console.print(Markdown(a.text))
    if a.sources:
        console.print("\n[bold]Sources[/bold]")
        for i, p in enumerate(a.sources, 1):
            if a.cited and i not in a.cited:
                continue
            console.print(f"[cyan][{i}][/cyan] {p.created:%d %b %Y %H:%M} [dim]{p.id} @ {_clock(p.start)}[/dim]  {p.text[:110]}…", highlight=False)


@app.command()
def doctor() -> None:
    """Check hardware, models and folders."""
    from juspeakup import hardware
    from juspeakup.engines import ENGINES, pick_engine
    from juspeakup.models import MODELS, is_downloaded, models_dir

    cfg = load_config()
    hw = hardware.detect()
    t = Table(title=f"JuSpeakUp {__version__}", show_header=False)
    t.add_row("Accelerator", hw.label)
    t.add_row("CPU threads", str(hw.cpu_threads))
    t.add_row("RAM", f"{hw.ram_gb} GB" if hw.ram_gb else "?")
    t.add_row("Config", f"{config_path()} ({'found' if config_path().exists() else 'defaults'})")
    t.add_row("Hotwords", f"{cfg.hotwords_path} ({len(cfg.hotwords())} terms)")
    t.add_row("Vault folder", str(cfg.vault_path))
    from juspeakup.storage.vault import device_id

    t.add_row("Device id", device_id())
    t.add_row("Model cache", str(models_dir()))
    t.add_row("Auto engine", pick_engine(cfg.language or "en"))
    from juspeakup.ai.llm import LLM

    st = LLM.from_config(cfg).status()
    if st["ok"]:
        llm_row = f"[green]ready[/green] {cfg.llm_model} + {cfg.embed_model} at {cfg.llm_url}"
    elif st["missing"]:
        llm_row = "[yellow]missing models[/yellow]: run " + "; ".join(f"ollama pull {m}" for m in st["missing"])
    else:
        llm_row = f"[dim]not running ({cfg.llm_url}); summaries/ask need Ollama: https://ollama.com[/dim]"
    t.add_row("Local AI", llm_row)
    t.add_row("Dictation hotkey", f"hold {cfg.dictate_hotkey} (cleanup: {cfg.dictate_cleanup})")
    console.print(t)
    m = Table("Engine / model", "Downloaded", "License", "Description")
    for name, spec in MODELS.items():
        m.add_row(name, "✓" if is_downloaded(name) else "-", spec.license, ENGINES.get(name, "voice activity detection"))
    console.print(m)


@app.command()
def download(names: Annotated[list[str] | None, typer.Argument(help="Models to fetch (default: VAD + default engine).")] = None) -> None:
    """Download models ahead of time (otherwise they download on first use)."""
    from juspeakup.models import ensure_model

    for name in names or ["silero-vad", "parakeet-v2"]:
        console.print(f"[green]✓[/green] {name}: {ensure_model(name)}")


@app.callback(invoke_without_command=True)
def _main(version: Annotated[bool, typer.Option("--version", help="Show version.")] = False) -> None:
    if version:
        console.print(__version__)
        raise typer.Exit()


def main() -> None:  # pragma: no cover
    app()


if __name__ == "__main__":  # pragma: no cover
    main()
