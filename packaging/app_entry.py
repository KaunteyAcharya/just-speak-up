"""Entry point for JuSpeakUpApp.exe: the desktop app, with no console window."""

import multiprocessing
import os
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()
    if sys.stdout is None or sys.stderr is None:  # windowed build: keep a log instead of a console
        from platformdirs import user_log_dir

        folder = user_log_dir("juspeakup", appauthor=False)
        os.makedirs(folder, exist_ok=True)
        log = open(os.path.join(folder, "juspeakup.log"), "a", encoding="utf-8", buffering=1)  # noqa: SIM115
        sys.stdout = sys.stderr = log
    from juspeakup.cli import app

    args = sys.argv[1:]
    app(args if args[:1] == ["window"] else ["app", *args], prog_name="juspeakup")
