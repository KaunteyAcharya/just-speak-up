"""Entry point for the standalone (PyInstaller) build."""

import multiprocessing

from voicevault.cli import app

if __name__ == "__main__":
    multiprocessing.freeze_support()
    app(prog_name="voicevault")
