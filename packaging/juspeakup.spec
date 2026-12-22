# PyInstaller spec for standalone JuSpeakUp builds (one folder, zipped per OS).
# Build:  uv run --with pyinstaller pyinstaller packaging/juspeakup.spec --noconfirm
# Models are NOT bundled; they download on first run like the pip version.
from PyInstaller.utils.hooks import collect_all, collect_data_files

datas, binaries, hiddenimports = [], [], []
for pkg in ("sherpa_onnx", "imageio_ffmpeg", "_sounddevice_data", "uvicorn", "webview", "clr_loader", "pythonnet"):
    try:
        d, b, h = collect_all(pkg)
    except Exception:
        continue
    datas += d
    binaries += b
    hiddenimports += h
datas += collect_data_files("juspeakup", includes=["web/static/*", "web/static/**/*"])

# Whisper is fetched by the app the first time someone chooses it (juspeakup/addons.py).
# Write down exactly which files: the ones uv.lock pins for this system, with their checksums.
import json
import sys
import tomllib
from pathlib import Path

from packaging.tags import sys_tags
from packaging.utils import parse_wheel_filename

ADDONS = ("ctranslate2", "tokenizers", "faster-whisper")
tags = {t: i for i, t in enumerate(sys_tags())}
wheels = []
for p in tomllib.loads(Path("../uv.lock").read_text(encoding="utf-8"))["package"]:
    if p["name"] not in ADDONS:
        continue
    fits = []
    for w in p["wheels"]:
        ranks = [tags[t] for t in parse_wheel_filename(w["url"].rsplit("/", 1)[-1])[3] if t in tags]
        if ranks:
            fits.append((min(ranks), w))
    w = min(fits, key=lambda x: x[0])[1]
    wheels.append({"name": p["name"], "url": w["url"], "sha256": w["hash"].removeprefix("sha256:"), "size": w["size"]})
assert len(wheels) == len(ADDONS)
Path("../build").mkdir(exist_ok=True)
Path("../build/addons.json").write_text(json.dumps(wheels, indent=1), encoding="utf-8")
datas += [("../build/addons.json", "juspeakup")]

# what those libraries import, beyond what JuSpeakUp itself uses
hiddenimports += ["yaml", "tqdm", "huggingface_hub", "numpy", "argparse", "ast", "bisect", "collections", "csv", "ctypes", "enum", "functools", "glob", "gzip", "importlib.resources", "io", "itertools", "logging", "queue", "random", "shutil", "string", "struct", "subprocess", "unicodedata", "wave", "zlib"]
hiddenimports += ["av", "pynput.keyboard._win32", "pynput.mouse._win32", "pynput.keyboard._darwin", "pynput.mouse._darwin", "pynput.keyboard._xorg", "pynput.mouse._xorg", "juspeakup.dictate.bubble", "juspeakup.engines.sherpa", "juspeakup.engines.whisper", "juspeakup.web.app", "juspeakup.ai.voice", "sounddevice"]

EXCLUDES = ["faster_whisper", "ctranslate2", "tokenizers", "onnxruntime", "nvidia", "torch", "matplotlib", "IPython", "pytest", "pyarrow", "pandas"]
a = Analysis(
    ["entry.py"],
    pathex=["..", "stubs"],
    datas=datas,
    binaries=binaries,
    hiddenimports=hiddenimports,
    # av: faster-whisper's decoder (JuSpeakUp decodes with ffmpeg); pyarrow: eval only
    excludes=EXCLUDES,
)
# Drop the real PyAV (the stub in packaging/stubs is used instead), including the copies of its
# libraries that PyInstaller puts at the top level: JuSpeakUp decodes with ffmpeg.
def _keep(entry):
    dest = entry[0].replace("\\", "/")
    src = str(entry[1]).replace("\\", "/")
    if sys.platform == "win32":
        # second copies at the top level; numpy and sherpa_onnx load the ones in their own folders
        if "/" not in dest and (dest in ("onnxruntime.dll", "sherpa-onnx-c-api.dll") or dest.startswith("libscipy_openblas")):
            return False
    if dest.startswith("PIL/_avif"):
        return False  # AVIF pictures: never used
    return not (dest.startswith(("av.libs/", "av/")) or "/av.libs/" in src or "/site-packages/av/" in src)


a.binaries = [b for b in a.binaries if _keep(b)]
a.datas = [d for d in a.datas if _keep(d)]
a.pure = [m for m in a.pure if not (m[0] == "av" or m[0].startswith("av.")) or "stubs" in m[1]]
pyz = PYZ(a.pure)
icon = "juspeakup.ico"
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="juspeakup", console=True, upx=False, icon=icon)

# JuSpeakUpApp.exe: the double-click desktop app (no console window). Same files, second launcher.
b = Analysis(["app_entry.py"], pathex=["..", "stubs"], hiddenimports=hiddenimports, excludes=EXCLUDES)
gui = EXE(PYZ(a.pure), b.scripts, [], exclude_binaries=True, name="JuSpeakUpApp", console=False, upx=False, icon=icon)
coll = COLLECT(exe, gui, a.binaries, a.datas, name="juspeakup", upx=False)
