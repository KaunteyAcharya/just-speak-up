"""Stand-in for PyAV in the standalone build.

faster-whisper imports `av` at load time to decode files, but VoiceVault always
decodes audio itself (ffmpeg) and passes arrays, so PyAV (~85 MB) is left out.
"""


def open(*_a, **_k):  # noqa: A001
    raise RuntimeError("PyAV is not bundled in the VoiceVault binary; audio is decoded with ffmpeg instead.")


class AudioResampler:  # referenced at import time by some faster-whisper versions
    def __init__(self, *_a, **_k):
        raise RuntimeError("PyAV is not bundled in the VoiceVault binary.")
