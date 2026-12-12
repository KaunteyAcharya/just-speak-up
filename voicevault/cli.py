"""VoiceVault command line."""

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

from voicevault import __version__
from voicevault.config import config_path, load_config

app = typer.Typer(
    help="VoiceVault: free, fully local speech-to-text with a searchable voice history.",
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
    engine: Annotated[str, typer.Option("--engine", "-e", help="auto or an engine name (see `voicevault doctor`).")] = "",
    fmt: Annotated[str, typer.Option("--format", "-f", help="txt, md, srt or json.")] = "txt",
    out: Annotated[Path | None, typer.Option("--out", "-o", help="Write next to this path instead of printing.")] = None,
    language: Annotated[str | None, typer.Option("--language", "-l", help="Language code; '' = auto-detect.")] = None,
    no_vad: Annotated[bool, typer.Option("--no-vad", help="Skip voice activity detection.")] = False,
    save: Annotated[bool, typer.Option("--save", "-s", help="Also add each file to the vault.")] = False,
    tag: Annotated[list[str] | None, typer.Option("--tag", "-t", help="Tag(s) for saved entries.")] = None,
) -> None:
    """Transcribe a file or every audio file in a folder (optionally saving to the vault)."""
    from voicevault.audio.io import load_audio
    from voicevault.engines import load_engine
    from voicevault.export import render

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
    from voicevault.storage.vault import Vault

    return Vault(cfg.vault_path)


def _index(cfg):
    from voicevault.search.index import Index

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

    from voicevault.audio.record import record as rec
    from voicevault.engines import load_engine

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
    from voicevault.export import render

    cfg = load_config()
    v = _vault(cfg)
    if all_:
        ids = [r["id"] for r in _index(cfg).recent(since=_parse_date(since), tags=tag, limit=10**9)]
    elif entry:
        ids = [v.resolve(entry)]
    else:
        raise typer.BadParameter("Give an entry id or --all")
    if len(ids) > 1 or (out and out.is_dir()) or all_:
        folder = out or Path("voicevault-export")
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
    from voicevault.search.index import Index

    n = Index(_vault(cfg)).rebuild()
    console.print(f"Indexed {n} entries from {cfg.vault_path}")


def _free_port(host: str, start: int, tries: int = 20) -> int:
    """First port from `start` that can be bound on `host` (another app may hold the default)."""
    import socket

    for p in range(start, start + tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((host, p))
                return p
            except OSError:
                continue
    raise typer.BadParameter(f"Ports {start}-{start + tries - 1} are all in use; pass --port")


@app.command()
def serve(
    host: Annotated[str, typer.Option(help="127.0.0.1 = this computer only; 0.0.0.0 = your local network.")] = "127.0.0.1",
    port: Annotated[int, typer.Option()] = 8765,
    open_browser: Annotated[bool, typer.Option("--open/--no-open", help="Open the browser.")] = True,
) -> None:
    """Start the local web UI."""
    import threading
    import webbrowser

    import uvicorn

    from voicevault.web.app import create_app

    port = _free_port(host, port)
    url = f"http://{'localhost' if host in ('127.0.0.1', '0.0.0.0') else host}:{port}"
    console.print(f"VoiceVault web UI: [bold]{url}[/bold]  (Ctrl+C to stop)")
    if host == "0.0.0.0":
        console.print("[yellow]Reachable from your network. Phone browsers need HTTPS for the mic; see the README.[/yellow]")
    if open_browser:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    uvicorn.run(create_app(), host=host, port=port, log_level="warning")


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
    from voicevault import evaluate as ev
    from voicevault.engines import load_engine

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
def doctor() -> None:
    """Check hardware, models and folders."""
    from voicevault import hardware
    from voicevault.engines import ENGINES, pick_engine
    from voicevault.models import MODELS, is_downloaded, models_dir

    cfg = load_config()
    hw = hardware.detect()
    t = Table(title=f"VoiceVault {__version__}", show_header=False)
    t.add_row("Accelerator", hw.label)
    t.add_row("CPU threads", str(hw.cpu_threads))
    t.add_row("RAM", f"{hw.ram_gb} GB" if hw.ram_gb else "?")
    t.add_row("Config", f"{config_path()} ({'found' if config_path().exists() else 'defaults'})")
    t.add_row("Hotwords", f"{cfg.hotwords_path} ({len(cfg.hotwords())} terms)")
    t.add_row("Vault folder", str(cfg.vault_path))
    from voicevault.storage.vault import device_id

    t.add_row("Device id", device_id())
    t.add_row("Model cache", str(models_dir()))
    t.add_row("Auto engine", pick_engine(cfg.language or "en"))
    console.print(t)
    m = Table("Engine / model", "Downloaded", "License", "Description")
    for name, spec in MODELS.items():
        m.add_row(name, "✓" if is_downloaded(name) else "-", spec.license, ENGINES.get(name, "voice activity detection"))
    console.print(m)


@app.command()
def download(names: Annotated[list[str] | None, typer.Argument(help="Models to fetch (default: VAD + default engine).")] = None) -> None:
    """Download models ahead of time (otherwise they download on first use)."""
    from voicevault.models import ensure_model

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
