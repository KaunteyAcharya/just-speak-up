"""Render a Transcript as txt, srt, md or json."""

from __future__ import annotations

import json

from voicevault.engines.base import Transcript


def _srt_time(t: float) -> str:
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


def _clock(t: float) -> str:
    m, s = divmod(int(t), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02}:{s:02}" if h else f"{m:02}:{s:02}"


def render(t: Transcript, fmt: str) -> str:
    """Return the transcript in the given format."""
    if fmt == "txt":
        return t.text + "\n"
    if fmt == "json":
        return json.dumps(t.to_dict(), indent=2, ensure_ascii=False) + "\n"
    if fmt == "srt":
        return "\n".join(
            f"{i}\n{_srt_time(s.start)} --> {_srt_time(s.end)}\n{s.text}\n"
            for i, s in enumerate(t.segments, 1)
        )
    if fmt == "md":
        return "\n".join(f"**[{_clock(s.start)}]** {s.text}  " for s in t.segments) + "\n"
    raise ValueError(f"Unknown format {fmt!r} (use txt, srt, md or json)")
