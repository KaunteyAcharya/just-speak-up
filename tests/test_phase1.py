"""Fast tests for Phase 1: no model downloads (a fake engine stands in)."""

from __future__ import annotations

import json

import numpy as np
import pytest
from typer.testing import CliRunner

from juspeakup.audio.chunk import Chunk, merge_overlap, plan_chunks
from juspeakup.audio.io import SAMPLE_RATE, normalize_loudness
from juspeakup.engines.base import ChunkResult, Engine, Word, run_pipeline
from juspeakup.engines.sherpa import tokens_to_words
from juspeakup.evaluate import Item, make_long, normalize_text, wer
from juspeakup.export import render

SR = SAMPLE_RATE


# ---------- chunk planning ----------

def test_short_regions_pack_into_one_chunk():
    regions = [(0, 2 * SR), (int(2.5 * SR), 5 * SR)]
    assert plan_chunks(regions, max_len=25) == [Chunk(0, 5 * SR)]


def test_long_gap_starts_new_chunk():
    regions = [(0, 2 * SR), (10 * SR, 12 * SR)]
    assert len(plan_chunks(regions, max_len=25, max_gap=1.0)) == 2


def test_long_region_split_with_overlap():
    chunks = plan_chunks([(0, 60 * SR)], max_len=25, overlap=2)
    assert chunks[0] == Chunk(0, 25 * SR, 0)
    assert chunks[1].start == 23 * SR and chunks[1].overlap_before == 2 * SR
    assert chunks[-1].end == 60 * SR
    assert all(c.end - c.start <= 25 * SR for c in chunks)


# ---------- overlap merge ----------

def test_merge_exact_overlap():
    assert merge_overlap(["the", "quick", "brown", "fox", "jumps"], ["fox", "jumps", "over", "the", "dog"]) == 2


def test_merge_ignores_case_and_punct():
    assert merge_overlap(["Hello,", "World."], ["world", "again"]) == 1


def test_merge_no_overlap():
    assert merge_overlap(["a", "b"], ["c", "d"]) == 0


def test_merge_tolerates_one_misheard_word():
    prev = ["we", "went", "to", "the", "market", "on", "sunday"]
    nxt = ["the", "market", "in", "sunday", "and", "bought"]
    assert merge_overlap(prev, nxt) == 4


# ---------- audio ----------

def test_normalize_brings_quiet_speech_up_without_clipping():
    t = np.arange(SR * 2) / SR
    quiet = (0.01 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    out = normalize_loudness(quiet)
    assert np.sqrt(np.mean(out**2)) > 0.05
    assert np.max(np.abs(out)) <= 0.95 + 1e-6


def test_normalize_leaves_silence_alone():
    z = np.zeros(SR, dtype=np.float32)
    assert np.array_equal(normalize_loudness(z), z)


# ---------- engine pipeline with a fake engine ----------

class FakeEngine(Engine):
    """Says 'wN' for each second of audio it gets, with real timestamps."""

    name = "fake"
    max_chunk = 10.0

    def transcribe_chunk(self, samples):
        n = int(round(samples.size / SR))
        return ChunkResult(
            words=[Word(f"w{i}.", float(i), float(i) + 0.5, 0.9) for i in range(n)], language="en"
        )


def test_pipeline_offsets_and_segments():
    audio = np.random.default_rng(0).normal(0, 0.1, 4 * SR).astype(np.float32)
    tr = run_pipeline(FakeEngine(), audio, use_vad=False)
    assert tr.text == "w0. w1. w2. w3."
    assert [s.start for s in tr.segments] == [0.0, 1.0, 2.0, 3.0]
    assert tr.segments[0].confidence == 0.9
    assert tr.duration == 4.0


def test_pipeline_long_audio_dedupes_overlap():
    class Counting(Engine):
        name = "counting"
        max_chunk = 10.0

        def transcribe_chunk(self, samples):
            # each second of audio has its own constant value: one word per value heard
            vals = np.round((samples - 0.5) * 1000).astype(int)
            order = vals[np.sort(np.unique(vals, return_index=True)[1])]
            return ChunkResult(words=[Word(f"s{v}") for v in order])

    # equal loudness everywhere (no pauses), so every cut must overlap and dedupe
    audio = np.repeat(0.5 + np.arange(25, dtype=np.float32) / 1000, SR)
    tr = run_pipeline(Counting(), audio, use_vad=False, normalize=False)
    assert tr.text.split() == [f"s{i}" for i in range(25)]


def test_tokens_to_words():
    w = tokens_to_words([" Hel", "lo", ",", " world"], [0.0, 0.1, 0.2, 0.5], [0.1, 0.1, 0.0, 0.2], [0.0, 0.0, 0.0, -0.1])
    assert [x.text for x in w] == ["Hello,", "world"]
    assert w[0].start == 0.0 and w[1].end == pytest.approx(0.7)
    assert w[0].confidence == 1.0 and w[1].confidence < 1.0


# ---------- eval helpers ----------

def test_normalize_text_and_wer():
    assert normalize_text("Hello, World! It's 3-D.") == "hello world it's three d"
    assert wer(["HELLO WORLD"], ["hello, world."]) == 0.0
    assert wer(["a b c d"], ["a b x d"]) == 0.25


def test_make_long_joins_refs():
    items = [Item(str(i), np.zeros(SR * 100, np.float32), f"r{i}") for i in range(3)]
    long = make_long(items, target_sec=150)
    assert [x.ref for x in long] == ["r0 r1", "r2"]


# ---------- export + CLI ----------

def _fake_transcript():
    audio = np.random.default_rng(1).normal(0, 0.1, 2 * SR).astype(np.float32)
    return run_pipeline(FakeEngine(), audio, use_vad=False)


def test_render_formats():
    tr = _fake_transcript()
    assert render(tr, "txt").strip() == "w0. w1."
    assert "00:00:01,000 --> 00:00:01,500" in render(tr, "srt")
    assert json.loads(render(tr, "json"))["engine"] == "fake"
    with pytest.raises(ValueError):
        render(tr, "doc")


def test_cli_transcribe_with_fake_engine(tmp_path, monkeypatch):
    import soundfile as sf

    from juspeakup import cli

    monkeypatch.setenv("JUSPEAKUP_HOME", str(tmp_path / "home"))
    monkeypatch.setattr("juspeakup.engines.load_engine", lambda *a, **k: FakeEngine())
    wav = tmp_path / "clip.wav"
    sf.write(wav, np.random.default_rng(2).normal(0, 0.1, 3 * SR).astype(np.float32), SR)
    res = CliRunner().invoke(cli.app, ["transcribe", str(wav), "--no-vad", "-f", "srt", "-o", str(tmp_path / "out.srt")])
    assert res.exit_code == 0, res.output
    assert "w2." in (tmp_path / "out.srt").read_text(encoding="utf-8")


def test_cli_doctor(tmp_path, monkeypatch):
    from juspeakup import cli

    monkeypatch.setenv("JUSPEAKUP_HOME", str(tmp_path))
    res = CliRunner().invoke(cli.app, ["doctor"])
    assert res.exit_code == 0, res.output
    assert "parakeet-v2" in res.output


def test_plan_cuts_keeps_all_audio_and_prefers_pauses():
    from juspeakup.audio.chunk import plan_cuts

    rng = np.random.default_rng(3)
    audio = rng.normal(0, 0.1, 60 * SR).astype(np.float32)
    audio[22 * SR : int(22.5 * SR)] = 0.0  # a pause near the first 25 s limit
    chunks = plan_cuts(audio, regions=[], max_len=25)
    assert chunks[0].start == 0 and chunks[-1].end == audio.size
    assert 22 * SR <= chunks[0].end <= int(22.5 * SR)
    assert chunks[1].overlap_before == 0  # cut in a real pause needs no overlap
    for a, b in zip(chunks, chunks[1:], strict=False):
        assert b.start <= a.end  # no gaps: nothing is discarded


def test_quiet_speech_is_not_dropped_by_vad(monkeypatch):
    """Regression: VAD missed quiet laptop-mic speech and the words were lost."""
    import juspeakup.audio.vad as vad

    monkeypatch.setattr(vad, "speech_regions", lambda a: [])  # VAD hears nothing
    audio = np.random.default_rng(4).normal(0, 0.02, 40 * SR).astype(np.float32)  # ~-34 dBFS
    tr = run_pipeline(FakeEngine(), audio, use_vad=True)
    assert tr.extra["chunks"] >= 2
    assert tr.segments[-1].end > 38  # the end of the recording was transcribed


def test_migrate_from_old_name(tmp_path, monkeypatch):
    """Old 'voicevault' folders are merged into 'juspeakup' folders; identity kept, nothing lost."""
    import juspeakup.paths as P

    monkeypatch.delenv("JUSPEAKUP_HOME", raising=False)
    root = tmp_path / "Local"
    monkeypatch.setattr(P, "user_config_dir", lambda app, appauthor=False: str(root / app))
    monkeypatch.setattr(P, "user_cache_dir", lambda app, appauthor=False: str(root / app / "Cache"))
    monkeypatch.setattr(P, "_done", False)
    old = root / "voicevault"
    (old / "Cache" / "models" / "parakeet-v2").mkdir(parents=True)
    (old / "Cache" / "models" / "parakeet-v2" / "m.onnx").write_text("w")
    (old / "certs").mkdir()
    (old / "certs" / "ca.pem").write_text("ca")
    (old / "device_id").write_text("laptop-aaaa")
    (old / "access_key").write_text("secret")
    new = root / "juspeakup"  # already partly created by a newer run
    (new / "Cache" / "models" / "whisper-turbo").mkdir(parents=True)
    (new / "device_id").write_text("laptop-bbbb")
    assert P.config_dir() == new
    assert (new / "device_id").read_text() == "laptop-aaaa"
    assert (new / "access_key").read_text() == "secret"
    assert (new / "certs" / "ca.pem").exists()
    assert (new / "Cache" / "models" / "parakeet-v2" / "m.onnx").exists()
    assert (new / "Cache" / "models" / "whisper-turbo").is_dir()
    assert not old.exists()
    assert P.cache_dir() == new / "Cache"
