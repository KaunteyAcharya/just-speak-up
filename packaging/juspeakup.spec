# PyInstaller spec for standalone JuSpeakUp builds (one folder, zipped per OS).
# Build:  uv run --with pyinstaller pyinstaller packaging/juspeakup.spec --noconfirm
# Models are NOT bundled; they download on first run like the pip version.
from PyInstaller.utils.hooks import collect_all, collect_data_files

datas, binaries, hiddenimports = [], [], []
for pkg in ("sherpa_onnx", "imageio_ffmpeg", "_sounddevice_data", "uvicorn", "faster_whisper", "ctranslate2", "webview", "clr_loader", "pythonnet"):
    try:
        d, b, h = collect_all(pkg)
    except Exception:
        continue
    datas += d
    binaries += b
    hiddenimports += h
datas += collect_data_files("juspeakup", includes=["web/static/*", "web/static/**/*"])
hiddenimports += ["av", "pynput.keyboard._win32", "pynput.mouse._win32", "pynput.keyboard._darwin", "pynput.mouse._darwin", "pynput.keyboard._xorg", "pynput.mouse._xorg", "juspeakup.dictate.bubble", "juspeakup.engines.sherpa", "juspeakup.engines.whisper", "juspeakup.web.app", "juspeakup.ai.voice", "sounddevice"]

EXCLUDES = ["nvidia", "torch", "matplotlib", "IPython", "pytest", "pyarrow", "pandas"]
a = Analysis(
    ["entry.py"],
    pathex=["..", "stubs"],
    datas=datas,
    binaries=binaries,
    hiddenimports=hiddenimports,
    # av: faster-whisper's decoder (JuSpeakUp decodes with ffmpeg); pyarrow: eval only
    excludes=EXCLUDES,
)
# Drop the real PyAV (the stub in packaging/stubs is used instead) and the
# duplicate top-level copy of ctranslate2.dll (the package loads its own copy).
def _keep(entry):
    dest = entry[0].replace("\\", "/")
    return not (dest.startswith(("av.libs/", "av/")) or dest == "ctranslate2.dll")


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
