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
) -> None:
    """Transcribe a file or every audio file in a folder."""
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
