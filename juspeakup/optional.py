"""The optional extras JuSpeakUp can download, and whether this computer can run them.

Dictation and search need nothing extra. Ju's voice and the AI (summaries, topics,
asking your recordings) are separate downloads that only happen after you say yes.
The page shows these facts in a consent box before anything is fetched.
"""

from __future__ import annotations

import shutil

from juspeakup.hardware import detect
from juspeakup.paths import models_dir

FEATURES = {
    "voice": {
        "title": "Ju's voice",
        "what": "Ju reads answers out loud.",
        "models": [{"name": "Kokoro-82M", "license": "Apache-2.0", "by": "hexgrad (ONNX by k2-fsa/sherpa-onnx)"}],
        "download_mb": 350,
        "disk_mb": 350,
        "ram_gb": 0.8,      # while Ju talks
        "min_ram_gb": 4,
        "good_ram_gb": 4,
        "gpu": False,
        "from": "Hugging Face",
    },
    "european": {
        "title": "European languages",
        "what": "Speak any of 25 European languages; Ju works out which one.",
        "models": [{"name": "Parakeet TDT 0.6B v3", "license": "CC-BY-4.0", "by": "NVIDIA (ONNX by k2-fsa/sherpa-onnx)"}],
        "download_mb": 670,
        "disk_mb": 670,
        "ram_gb": 1.2,      # instead of the English model, not on top of it
        "min_ram_gb": 4,
        "good_ram_gb": 4,
        "gpu": False,
        "from": "Hugging Face",
    },
    "ai": {
        "title": "AI summaries, topics and answers",
        "what": "Summaries of recordings, automatic topics, and asking your recordings questions.",
        "models": [
            {"name": "Qwen3-4B-Instruct", "license": "Apache-2.0", "by": "Alibaba Qwen"},
            {"name": "nomic-embed-text v1.5", "license": "Apache-2.0", "by": "Nomic AI"},
        ],
        "download_mb": 2800,
        "disk_mb": 2800,
        "ram_gb": 4.5,      # while answering
        "min_ram_gb": 6,
        "good_ram_gb": 8,
        "gpu": True,        # uses a graphics card if there is one; works without
        "from": "Ollama (a free app that runs AI models on your computer)",
        "needs_app": "Ollama",
    },
}


def machine() -> dict:
    hw = detect()
    try:
        d = models_dir()
        d.mkdir(parents=True, exist_ok=True)
        free = shutil.disk_usage(d).free / 2**30
    except OSError:
        free = None
    return {"ram_gb": hw.ram_gb, "free_disk_gb": free and round(free, 1), "gpu": hw.cuda or hw.metal, "threads": hw.cpu_threads}


def fit(feature: str, m: dict | None = None) -> dict:
    """{'verdict': 'good'|'slow'|'too_heavy'|'no_space', 'why': plain words} for this computer."""
    f = FEATURES[feature]
    m = m or machine()
    ram, free = m.get("ram_gb"), m.get("free_disk_gb")
    if free is not None and free * 1024 < f["disk_mb"] * 1.2:
        return {"verdict": "no_space", "why": f"Needs {f['disk_mb'] / 1024:.1f} GB of free space; this computer has {free:.1f} GB."}
    if ram is None:
        return {"verdict": "good", "why": "Couldn't read this computer's memory; it should work on most laptops."}
    if ram < f["min_ram_gb"]:
        return {"verdict": "too_heavy", "why": f"Needs at least {f['min_ram_gb']} GB of memory; this computer has {ram:.0f} GB. It would be very slow."}
    if ram < f["good_ram_gb"] or (f["gpu"] and not m.get("gpu") and ram < f["good_ram_gb"] + 4):
        extra = " and no graphics card" if f["gpu"] and not m.get("gpu") else ""
        return {"verdict": "slow", "why": f"This computer has {ram:.0f} GB of memory{extra}: it will work, a bit slowly (answers take 10-30 seconds)."}
    gpu = " and a graphics card" if f["gpu"] and m.get("gpu") else ""
    return {"verdict": "good", "why": f"This computer has {ram:.0f} GB of memory{gpu}: it will run well."}


def info() -> dict:
    m = machine()
    return {"machine": m, "features": {k: {**v, "fit": fit(k, m)} for k, v in FEATURES.items()}}
