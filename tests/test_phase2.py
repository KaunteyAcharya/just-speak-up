"""Phase 2 tests: vault files, search index and CLI (fake engine, no models)."""

from __future__ import annotations

import json
import os
from datetime import datetime

import numpy as np
import pytest
from typer.testing import CliRunner

from voicevault.engines.base import Segment, Transcript
from voicevault.search.index import Index, fts_query
from voicevault.storage.vault import Vault, device_id


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("VOICEVAULT_HOME", str(tmp_path / "home"))
    return tmp_path


def tr(*texts: str) -> Transcript:
    segs = [Segment(t, i * 5.0, i * 5.0 + 4, 0.9, "en") for i, t in enumerate(texts)]
    return Transcript(segs, "fake", len(texts) * 5.0, "en")


def test_device_id_is_stable():
    a = device_id()
    assert a == device_id() and "-" in a


def test_save_writes_three_files_in_date_folders(tmp_path):
    v = Vault(tmp_path / "vault")
    audio = np.random.default_rng(0).normal(0, 0.1, 16000).astype(np.float32)
    e = v.save(tr("Hello world."), audio=audio, created=datetime(2026, 12, 11, 9, 5, 7), tags=["work"])
    assert e.id.startswith("2026-12-11T09-05-07_")
    folder = tmp_path / "vault" / "2026" / "12" / "11"
    assert {p.suffix for p in folder.iterdir()} == {".json", ".md", ".opus"}
    md = v.paths(e.id)["md"].read_text(encoding="utf-8")
    assert md.startswith("---\nid: ") and 'tags: ["work"]' in md and "**[00:00]** Hello world." in md
    assert (folder / f"{e.id}.opus").read_bytes()[:4] == b"OggS"
    assert not list(folder.glob(".*tmp"))  # atomic writes leave no temp files


def test_same_second_gets_unique_ids(tmp_path):
    v = Vault(tmp_path)
    when = datetime(2026, 1, 1, 0, 0, 0)
    assert v.save(tr("a"), created=when).id != v.save(tr("b"), created=when).id


def test_load_update_delete_roundtrip(tmp_path):
    v = Vault(tmp_path)
    e = v.save(tr("first", "second"), created=datetime(2026, 5, 1, 12, 0, 0))
    got = v.load(v.resolve("2026-05"))
    assert got.text == "first second" and got.segments[1].start == 5.0
    v.update(e.id, text="edited text", tags=["b", "a", "a"])
    got = v.load(e.id)
    assert got.text == "edited text" and got.tags == ["a", "b"]
    assert v.resolve("last") == e.id
    v.delete(e.id)
    with pytest.raises(KeyError):
        v.load(e.id)


def test_fts_query_is_safe():
    assert fts_query('meet "budget review" OR plan') == '"meet"* "budget review" OR "plan"*'
    assert fts_query("o'neil (x) AND*") == '"o"* "neil"* "x"* "AND"*'
    assert fts_query("   ") == ""


def test_index_sync_search_filters(tmp_path):
    v = Vault(tmp_path / "vault")
    a = v.save(tr("We discussed the budget review.", "Then lunch."), created=datetime(2026, 12, 1, 10), tags=["work"])
    b = v.save(tr("Budget for the holiday trip."), created=datetime(2026, 12, 10, 10), tags=["home"])
    idx = Index(v, tmp_path / "idx.sqlite")
    assert idx.sync() == (2, 0)
    assert idx.sync() == (0, 0)  # nothing changed

    hits = idx.search("budget")
    assert {h.id for h in hits} == {a.id, b.id}
    assert "\x02" in hits[0].snippet
    assert [h.id for h in idx.search("budget", tags=["work"])] == [a.id]
    assert [h.id for h in idx.search("budget", since=datetime(2026, 12, 5))] == [b.id]
    assert idx.search("lunch")[0].start == 5.0
    assert idx.search('"review budget"') == []  # phrase order matters
    assert [h.id for h in idx.search("discuss")] == [a.id]  # porter stemming + prefix

    # edits and deletes (e.g. arriving through sync) are picked up
    v.update(a.id, text="Nothing about money")
    st = v.paths(a.id)["json"].stat()
    os.utime(v.paths(a.id)["json"], (st.st_atime, st.st_mtime + 5))
    v.delete(b.id)
    assert idx.sync() == (1, 1)
    assert idx.search("budget") == []
    assert idx.recent()[0]["id"] == a.id


def test_index_ignores_broken_json(tmp_path):
    v = Vault(tmp_path)
    v.save(tr("good"), created=datetime(2026, 1, 1))
    bad = tmp_path / "2026" / "01" / "01" / "2026-01-01T00-00-01_x.json"
    bad.write_text("{half", encoding="utf-8")
    idx = Index(v, tmp_path / "i.sqlite")
    assert idx.sync()[0] == 1
    assert idx.search("good")


# ---------- CLI ----------

class Fake:
    name = "fake"

    def transcribe(self, audio, **kw):
        return tr("Remember to call the dentist.", "Budget meeting on Friday.")


@pytest.fixture
def cli_env(tmp_path, monkeypatch):
    import soundfile as sf

    (tmp_path / "home" / "config").mkdir(parents=True)
    (tmp_path / "home" / "config" / "config.toml").write_text(
        f'vault = "{(tmp_path / "vault").as_posix()}"\n', encoding="utf-8"
    )
    monkeypatch.setattr("voicevault.engines.load_engine", lambda *a, **k: Fake())
    wav = tmp_path / "memo.wav"
    sf.write(wav, np.zeros(16000, np.float32), 16000)
    return tmp_path, wav


def test_cli_save_search_show_export_tag_delete(cli_env):
    from voicevault.cli import app

    tmp_path, wav = cli_env
    run = CliRunner().invoke
    r = run(app, ["transcribe", str(wav), "--save", "-t", "personal"])
    assert r.exit_code == 0, r.output
    assert "saved" in r.output

    r = run(app, ["search", "dentist"])
    assert r.exit_code == 0 and "dentist" in r.output and "#personal" in r.output
    assert run(app, ["search", "zebra"]).exit_code == 1

    r = run(app, ["show", "last"])
    assert "Budget meeting on Friday." in r.output

    r = run(app, ["tag", "last", "todo", "--remove", "personal"])
    assert "#todo" in r.output and "personal" not in r.output
    assert run(app, ["search", "dentist", "-t", "todo"]).exit_code == 0

    out = tmp_path / "x.srt"
    assert run(app, ["export", "last", "-f", "srt", "-o", str(out)]).exit_code == 0
    assert "00:00:05,000 --> 00:00:09,000" in out.read_text(encoding="utf-8")

    r = run(app, ["export", "--all", "-f", "json", "-o", str(tmp_path / "exp")])
    assert r.exit_code == 0
    exported = list((tmp_path / "exp").glob("*.json"))
    assert len(exported) == 1 and json.loads(exported[0].read_text(encoding="utf-8"))["engine"] == "fake"

    assert "1 entries" in run(app, ["reindex"]).output.replace("Indexed 1 entries", "1 entries")
    assert run(app, ["list"]).exit_code == 0

    assert run(app, ["delete", "last", "-y"]).exit_code == 0
    assert run(app, ["search", "dentist"]).exit_code == 1


def test_cli_record_with_fake_mic(cli_env, monkeypatch):
    from voicevault.cli import app

    monkeypatch.setattr(
        "voicevault.audio.record.record", lambda **kw: np.full(16000 * 2, 0.01, dtype=np.float32)
    )
    r = CliRunner().invoke(app, ["record", "-t", "idea"])
    assert r.exit_code == 0, r.output
    assert "dentist" in r.output and "saved" in r.output
