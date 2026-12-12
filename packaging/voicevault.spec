# PyInstaller spec for standalone VoiceVault builds (one folder, zipped per OS).
# Build:  uv run --with pyinstaller pyinstaller packaging/voicevault.spec --noconfirm
# Models are NOT bundled; they download on first run like the pip version.
from PyInstaller.utils.hooks import collect_all, collect_data_files

datas, binaries, hiddenimports = [], [], []
for pkg in ("sherpa_onnx", "imageio_ffmpeg", "_sounddevice_data", "uvicorn", "faster_whisper", "ctranslate2"):
    try:
        d, b, h = collect_all(pkg)
    except Exception:
        continue
    datas += d
    binaries += b
    hiddenimports += h
datas += collect_data_files("voicevault", includes=["web/static/*"])
hiddenimports += ["av", "pynput.keyboard._win32", "pynput.mouse._win32", "pynput.keyboard._darwin", "pynput.mouse._darwin", "pynput.keyboard._xorg", "pynput.mouse._xorg", "voicevault.dictate.bubble", "voicevault.engines.sherpa", "voicevault.engines.whisper", "voicevault.web.app", "sounddevice"]

a = Analysis(
    ["entry.py"],
    pathex=["..", "stubs"],
    datas=datas,
    binaries=binaries,
    hiddenimports=hiddenimports,
    # av: faster-whisper's decoder (VoiceVault decodes with ffmpeg); pyarrow: eval only
    excludes=["nvidia", "torch", "matplotlib", "IPython", "pytest", "pyarrow", "pandas"],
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
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="voicevault", console=True, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name="voicevault", upx=False)
