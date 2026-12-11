"""Voice activity detection with Silero VAD (ONNX, via sherpa-onnx)."""

from __future__ import annotations

import numpy as np

from voicevault.audio.io import SAMPLE_RATE


def speech_regions(
    audio: np.ndarray,
    threshold: float = 0.5,
    min_silence: float = 0.3,
    min_speech: float = 0.25,
    pad: float = 0.2,
) -> list[tuple[int, int]]:
    """Return (start, end) sample ranges that contain speech.

    Each region is padded by `pad` seconds so word onsets are not clipped, and
    overlapping regions are merged.
    """
    import sherpa_onnx

    from voicevault.models import ensure_model

    model = ensure_model("silero-vad") / "silero_vad.onnx"
    cfg = sherpa_onnx.VadModelConfig()
    cfg.silero_vad.model = str(model)
    cfg.silero_vad.threshold = threshold
    cfg.silero_vad.min_silence_duration = min_silence
    cfg.silero_vad.min_speech_duration = min_speech
    cfg.silero_vad.max_speech_duration = 1e6  # we split long runs ourselves
    cfg.sample_rate = SAMPLE_RATE
    window = cfg.silero_vad.window_size
    vad = sherpa_onnx.VoiceActivityDetector(cfg, buffer_size_in_seconds=max(60, audio.size / SAMPLE_RATE + 5))

    regions: list[tuple[int, int]] = []

    def drain() -> None:
        while not vad.empty():
            seg = vad.front
            regions.append((seg.start, seg.start + len(seg.samples)))
            vad.pop()

    # Feed exactly one window per call: larger blocks make sherpa drop segments.
    padded = np.pad(audio, (0, (-audio.size) % window))
    for i in range(0, padded.size, window):
        vad.accept_waveform(padded[i : i + window])
        drain()
    vad.flush()
    drain()

    p = int(pad * SAMPLE_RATE)
    merged: list[tuple[int, int]] = []
    for s, e in sorted(regions):
        s, e = max(0, s - p), min(audio.size, e + p)
        if merged and s <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))
    return merged
