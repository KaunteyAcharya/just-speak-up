"""Phase 3 tests: the web API with a fake engine."""

from __future__ import annotations

import io

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from voicevault.config import Config
from voicevault.engines.base import Segment, Transcript


class Fake:
    name = "fake"

    def transcribe(self, audio, **kw):
        return Transcript(
            [Segment("Pick up the groceries.", 0.0, 2.0, 0.95, "en"), Segment("Call mom tonight.", 2.5, 4.0, 0.4, "en")],
            "fake", audio.size / 16000, "en",
        )


@pytest.fixture
def client(tmp_path, monkeypatch):
    from voicevault.web.app import create_app

    monkeypatch.setenv("VOICEVAULT_HOME", str(tmp_path / "home"))
    cfg = Config(vault=str(tmp_path / "vault"))
    with TestClient(create_app(cfg, engine_loader=Fake)) as c:
        yield c


def wav_bytes(seconds=1.0):
    buf = io.BytesIO()
    sf.write(buf, np.random.default_rng(0).normal(0, 0.05, int(16000 * seconds)).astype(np.float32), 16000, format="WAV")
    return buf.getvalue()


def upload(client, tags="errand"):
    r = client.post("/api/transcribe", files={"file": ("memo.wav", wav_bytes(), "audio/wav")},
                    data={"tags": tags, "recorded": "2026-12-12T09:30:00"})
    assert r.status_code == 200, r.text
    return r.json()


def test_home_and_static(client):
    assert "VoiceVault" in client.get("/").text
    assert client.get("/static/app.js").status_code == 200


def test_status_ready(client):
    import time

    for _ in range(50):
        s = client.get("/api/status").json()
        if s["state"] != "loading":
            break
        time.sleep(0.05)
    assert s["state"] == "ready" and s["engine"] == "fake"


def test_upload_list_search_audio(client):
    e = upload(client)
    assert e["id"].startswith("2026-12-12T09-30-00_")
    assert e["tags"] == ["errand"] and e["has_audio"]

    recent = client.get("/api/entries").json()
    assert recent["mode"] == "recent" and recent["results"][0]["id"] == e["id"]

    hits = client.get("/api/entries", params={"q": "grocer"}).json()
    assert hits["mode"] == "search" and "\x02" in hits["results"][0]["snippet"]
    assert client.get("/api/entries", params={"q": "grocer", "tag": "work"}).json()["results"] == []
    assert client.get("/api/tags").json() == [{"tag": "errand", "count": 1}]

    a = client.get(f"/api/entries/{e['id']}/audio")
    assert a.status_code == 200 and a.content[:4] == b"OggS"
    assert client.get(f"/api/entries/{e['id']}/audio", headers={"Range": "bytes=0-9"}).status_code == 206


def test_edit_keeps_timestamps_then_delete(client):
    e = upload(client)
    r = client.patch(f"/api/entries/{e['id']}", json={"segments": ["Pick up the vegetables.", ""], "tags": ["home"], "title": "List"})
    d = r.json()
    assert [s["text"] for s in d["segments"]] == ["Pick up the vegetables."]
    assert d["segments"][0]["end"] == 2.0 and d["title"] == "List" and d["tags"] == ["home"]
    assert client.get("/api/entries", params={"q": "vegetables"}).json()["results"]
    assert client.patch(f"/api/entries/{e['id']}", json={"segments": ["a", "b", "c"]}).status_code == 400

    assert client.delete(f"/api/entries/{e['id']}").status_code == 200
    assert client.get(f"/api/entries/{e['id']}").status_code == 404


def test_bad_upload(client):
    r = client.post("/api/transcribe", files={"file": ("x.wav", b"not audio", "audio/wav")})
    assert r.status_code == 400
