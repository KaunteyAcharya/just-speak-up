"""Hardware detection: CUDA, Apple Metal, or plain CPU."""

from __future__ import annotations

import os
import platform
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


def _add_nvidia_dll_dirs() -> None:
    """On Windows, make pip-installed CUDA libraries (nvidia-cublas-cu12 etc.) loadable."""
    if sys.platform != "win32":
        return
    for p in sys.path:
        base = Path(p) / "nvidia"
        if base.is_dir():
            for b in base.glob("*/bin"):
                os.add_dll_directory(str(b))
                os.environ["PATH"] = str(b) + os.pathsep + os.environ.get("PATH", "")


@lru_cache(maxsize=1)
def cuda_available() -> bool:
    """True if CTranslate2 sees a CUDA GPU and the cuBLAS library loads."""
    try:
        _add_nvidia_dll_dirs()
        import ctranslate2

        if ctranslate2.get_cuda_device_count() < 1:
            return False
        import ctypes

        if sys.platform == "win32":
            ctypes.CDLL("cublas64_12.dll")
        return True
    except Exception:
        return False


def apple_silicon() -> bool:
    """True on an Apple Silicon Mac (Metal available)."""
    return sys.platform == "darwin" and platform.machine() == "arm64"


@dataclass
class Hardware:
    """Summary of what this machine offers."""

    cuda: bool
    metal: bool
    cpu_threads: int
    ram_gb: float | None

    @property
    def label(self) -> str:
        return "cuda" if self.cuda else "metal" if self.metal else "cpu"


def detect() -> Hardware:
    """Inspect the machine."""
    ram = None
    try:
        if sys.platform == "win32":
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("l", ctypes.c_ulong), ("m", ctypes.c_ulong)] + [
                    (n, ctypes.c_ulonglong)
                    for n in ("t", "a", "tp", "ap", "tv", "av", "ae")
                ]

            s = MS()
            s.l = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s))
            ram = s.t / 2**30
        else:
            ram = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30
    except Exception:
        pass
    return Hardware(cuda_available(), apple_silicon(), os.cpu_count() or 1, ram and round(ram, 1))
