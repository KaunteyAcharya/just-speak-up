"""Phase 3 tests: the web API with a fake engine."""

from __future__ import annotations

import io

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from juspeakup.config import Config
from juspeakup.engines.base import Segment, Transcript


class Fake:
    name = "fake"

    def transcribe(self, audio, **kw):
        return Transcript(
            [Segment("Pick up the groceries.", 0.0, 2.0, 0.95, "en"), Segment("Call mom tonight.", 2.5, 4.0, 0.4, "en")],
            "fake", audio.size / 16000, "en",
        )


@pytest.fixture
def client(tmp_path, monkeypatch):
    from juspeakup.web.app import create_app

    monkeypatch.setenv("JUSPEAKUP_HOME", str(tmp_path / "home"))
    cfg = Config(vault=str(tmp_path / "vault"), auto_topics=False)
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
    assert "JuSpeakUp" in client.get("/").text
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


# ---------- Phase 4: access key, certificates, phone setup ----------

@pytest.fixture
def remote(tmp_path, monkeypatch):
    """A client that looks like a phone on the network (not loopback)."""
    import juspeakup.web.app as webapp

    monkeypatch.setenv("JUSPEAKUP_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(webapp, "LOOPBACK", set())
    cfg = Config(vault=str(tmp_path / "vault"), auto_topics=False)
    with TestClient(webapp.create_app(cfg, engine_loader=Fake, key="s3cret")) as c:
        yield c


def test_network_clients_need_the_key(remote):
    assert remote.get("/api/entries").status_code == 401
    assert "private" in remote.get("/").text
    assert remote.get("/api/entries", params={"key": "wrong"}).status_code == 401
    assert remote.get("/setup").status_code == 200  # help page stays open
    assert remote.get("/ca.crt").headers["content-type"] == "application/x-x509-ca-cert"

    r = remote.get("/?key=s3cret", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"
    assert "vv_key" in r.headers["set-cookie"] and "HttpOnly" in r.headers["set-cookie"]
    assert remote.get("/api/entries").status_code == 200  # cookie now set


def test_certificates_cover_all_names(tmp_path, monkeypatch):
    import ipaddress

    from cryptography import x509

    from juspeakup.web import net

    monkeypatch.setenv("JUSPEAKUP_HOME", str(tmp_path))
    crt, key = net.ensure_server_cert(["localhost", "127.0.0.1", "192.168.1.20", "box.local"])
    cert = x509.load_pem_x509_certificate(crt.read_bytes())
    san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert "box.local" in san.get_values_for_type(x509.DNSName)
    assert ipaddress.ip_address("192.168.1.20") in san.get_values_for_type(x509.IPAddress)
    ca = x509.load_pem_x509_certificate(net.ensure_ca()[0].read_bytes())
    assert cert.issuer == ca.subject
    cert.verify_directly_issued_by(ca)
    # same names again: certificate is reused, not re-issued
    assert net.ensure_server_cert(["localhost"])[0].read_bytes() == crt.read_bytes()
    assert net.access_key() == net.access_key() and len(net.access_key()) >= 20


def test_m4a_audio_for_iphone(client):
    e = upload(client)
    r = client.get(f"/api/entries/{e['id']}/audio", params={"format": "m4a"})
    assert r.status_code == 200 and r.headers["content-type"] == "audio/mp4"
    assert r.content[4:8] == b"ftyp"


def test_long_computer_names_still_get_certificates(tmp_path, monkeypatch):
    """Macs often have long host names; certificate name fields allow at most 64 characters."""
    from juspeakup.web import net

    monkeypatch.setenv("JUSPEAKUP_HOME", str(tmp_path))
    monkeypatch.setattr(net.socket, "gethostname", lambda: "Kaunteys-MacBook-Pro-with-a-really-long-name-1234567890.local")
    crt, key = net.ensure_server_cert(["a-very-long-name-" * 5 + ".local", "localhost"])
    assert crt and key
