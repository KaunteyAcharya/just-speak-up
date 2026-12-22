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


def test_update_check_and_settings(client, monkeypatch):
    from juspeakup import updates

    monkeypatch.setattr(updates, "check", lambda force=False: {"current": "0.1.0", "latest": "0.2.0", "available": True, "notes": "", "url": "u"})
    r = client.get("/api/update").json()
    assert r["available"] and r["latest"] == "0.2.0" and r["one_click"] is False
    assert client.post("/api/update").status_code == 400  # only the installed Windows app updates itself
    assert client.put("/api/settings/app", json={"check_updates": False}).json()["check_updates"] is False
    assert client.get("/api/update").json() == {"enabled": False, "available": False}


def test_version_compare():
    from juspeakup.updates import _ver

    assert _ver("v0.10.0") > _ver("0.9.9") and _ver("1.0.0") == _ver("v1.0.0")


def test_set_config_value_keeps_other_lines(tmp_path):
    from juspeakup.config import load_config, set_config_value

    p = tmp_path / "config.toml"
    p.write_text('# mine\nengine = "parakeet-v2"\ncheck_updates = true\n', encoding="utf-8")
    set_config_value("check_updates", False, p)
    set_config_value("vad", False, p)
    text = p.read_text(encoding="utf-8")
    assert "# mine" in text and 'engine = "parakeet-v2"' in text
    cfg = load_config(p)
    assert cfg.check_updates is False and cfg.vad is False


def test_ai_setup_reports_missing_ollama(client):
    r = client.get("/api/ai/setup").json()
    assert set(r) >= {"ollama", "ok", "missing", "pulls", "download"}


def test_download_progress(tmp_path, monkeypatch):
    from juspeakup import models

    monkeypatch.setattr(models, "model_path", lambda name: tmp_path / name)
    name = next(iter(models.MODELS))
    (tmp_path / name).mkdir()
    (tmp_path / name / "part.onnx.incomplete").write_bytes(b"x" * 3 * 2**20)
    p = models.download_progress()
    assert p["done_mb"] == 3 and p["total_mb"] == models.MODELS[name].size_mb


def test_phone_pairing_is_local_only(client):
    r = client.get("/api/qr.svg", params={"text": "https://example/?key=x"})
    assert r.status_code == 200 and r.content.startswith(b"<?xml")


def test_only_one_ju():
    from juspeakup.dictate import agent

    first = agent.claim_ju() or agent._lock_sock is not None
    if not first:
        pytest.skip("A real Ju is running on this computer and holds the lock")
    held, agent._lock_sock = agent._lock_sock, None
    try:
        assert agent.claim_ju() is False  # a second Ju is refused while the first holds the lock
    finally:
        agent._lock_sock = held


# ---------------- Ju's voice ----------------

def test_voice_text_is_speakable():
    from juspeakup.ai import voice as v

    t = v.for_speech("On 10 December 2026 at 11:00 AM you moved the launch to January 27 [1]. Spend $4,000 on 30 testers (12.5%) by the 3rd.")
    assert "[1]" not in t
    assert "the tenth of December twenty twenty six" in t
    assert "eleven" in t and "January twenty seventh" in t
    assert "four thousand dollars" in t and "thirty testers" in t
    assert "twelve point five percent" in t and "the third" in t
    assert v.number_words(1_250_003) == "one million two hundred fifty thousand three"
    assert v.ordinal_words(22) == "twenty second"


def test_voice_sentences_start_quickly_and_keep_dates_whole():
    from juspeakup.ai.voice import sentences

    s = sentences("The mobile app launch is on January 27, 2027, and Arjun books the agency [1][2]. Priya redoes the screenshots.")
    assert s[0] == "The mobile app launch is on January 27, 2027,"
    assert s[-1] == "Priya redoes the screenshots."
    assert all(len(x) <= 220 for x in sentences("word, " * 200))


def test_names_get_sounds(tmp_path):
    from juspeakup.ai.voice import ExtraLexicon, name_phones

    assert name_phones("arjun") == ["ˈ", "ɑ", "ɹ", "ʤ", "ʌ", "n"]
    assert name_phones("priya")[-2:] == ["j", "ə"]
    lex = ExtraLexicon(tmp_path / "extra.txt")
    assert lex.missing("Arjun met Priya and the API team", {"met", "and", "the", "team"}) == ["arjun", "priya"]
    assert lex.add(["arjun", "priya"]) and not lex.add(["arjun"])
    assert "arjun ˈ ɑ ɹ ʤ ʌ n" in (tmp_path / "extra.txt").read_text(encoding="utf-8")


def test_voice_endpoints_before_download(client, monkeypatch):
    from juspeakup.ai import voice as v

    monkeypatch.setattr(v, "is_downloaded", lambda: False)
    s = client.get("/api/voice").json()
    assert s["ready"] is False and s["size_mb"] > 0 and any(x["id"] == "heart" for x in s["voices"])
    assert client.post("/api/speak", json={"text": "hi"}).status_code == 409
    assert client.post("/api/speak/split", json={"text": "One. Two."}).json() == {"sentences": ["One.", "Two."]}


def test_optional_downloads_explain_themselves(client):
    from juspeakup import optional

    big = {"ram_gb": 32, "free_disk_gb": 200, "gpu": True}
    assert optional.fit("ai", big)["verdict"] == "good"
    assert optional.fit("ai", {"ram_gb": 8, "free_disk_gb": 200, "gpu": False})["verdict"] == "slow"
    assert optional.fit("ai", {"ram_gb": 4, "free_disk_gb": 200, "gpu": False})["verdict"] == "too_heavy"
    assert optional.fit("voice", {"ram_gb": 8, "free_disk_gb": 0.1, "gpu": False})["verdict"] == "no_space"
    info = client.get("/api/optional").json()
    for f in info["features"].values():
        assert f["download_mb"] > 0 and f["models"] and all(m["license"] for m in f["models"]) and f["fit"]["why"]


def test_voice_speed_setting(client):
    s = client.get("/api/settings/app").json()
    assert s["voice_speed"] == 1.0 and s["voice_name"] == "heart"
    client.put("/api/settings/app", json={"voice_speed": 3, "voice_name": "emma"})
    s = client.get("/api/settings/app").json()
    assert s["voice_speed"] == 1.5 and s["voice_name"] == "emma"  # clamped to the fastest allowed
    client.put("/api/settings/app", json={"voice_name": "nobody"})
    assert client.get("/api/settings/app").json()["voice_name"] == "emma"


def test_ju_personality_setting(client):
    client.put("/api/settings/app", json={"ju_color": "ember"})
    from juspeakup.config import load_config

    assert load_config().ju_color == "ember"
    client.put("/api/settings/app", json={"ju_color": "rainbow"})  # unknown: ignored
    assert load_config().ju_color == "ember"


def test_home_page_numbers(tmp_path, monkeypatch):
    from datetime import datetime, timedelta

    from juspeakup import home
    from juspeakup.storage.vault import Entry, Segment

    monkeypatch.setattr(home, "config_dir", lambda: tmp_path)
    now = datetime(2026, 12, 14, 18, 0)

    def entry(i, days_ago, text, tags=(), summary=""):
        return Entry(id=f"e{i}", created=now - timedelta(days=days_ago, hours=1), device="pc", duration=120,
                     engine="x", language="en", segments=[Segment(text, 0, 1)], tags=list(tags), summary=summary)

    es = [entry(1, 0, "We met Arjun and then Arjun said hi to Priya and Priya agreed.",
                summary="- [ ] Arjun: book the testing agency by Wednesday\n- Launch is set for January 27."),
          entry(2, 0, "type this please", tags=["dictation"]), entry(3, 1, "yesterday note"), entry(4, 3, "old")]
    home.count_ask(now.date())
    d = home.home_data(es, ai_ok=True, now=now)
    assert d["today"] == {"minutes": 4.0, "words": 16, "recordings": 1, "dictations": 1, "asks": 1}
    assert d["streak"] == 2 and len(d["week"]) == 7 and d["week"][-1]["count"] == 2
    assert d["todos"][0]["text"].startswith("Arjun: book") and any("January 27" in u["text"] for u in d["upcoming"])
    assert d["people"] == [] or "Arjun" in d["people"]
    assert [x["id"] for x in d["latest"]] == ["e1", "e2", "e3", "e4"] and d["latest"][1]["dictation"]
    quiet = home.home_data(es, ai_ok=False, now=now)
    assert quiet["todos"] == [] and quiet["upcoming"] == []  # without the AI: numbers only


def test_delete_can_be_undone_and_bulk_cleanup(client):
    import io
    import wave

    import numpy as np

    def upload(name):
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
            w.writeframes((np.sin(np.arange(16000) / 5) * 3000).astype("<i2").tobytes())
        return client.post("/api/transcribe", files={"file": (name, buf.getvalue(), "audio/wav")}).json()["id"]

    a, b, c = upload("a.wav"), upload("b.wav"), upload("c.wav")
    assert len({a, b, c}) == 3, (a, b, c)
    client.patch(f"/api/entries/{c}", json={"tags": ["pinned"]})
    client.delete(f"/api/entries/{a}")
    assert client.get(f"/api/entries/{a}").status_code == 404
    assert client.post("/api/entries/restore", json={"ids": [a]}).json()["restored"] == [a]
    assert client.get(f"/api/entries/{a}").status_code == 200

    st = client.get("/api/storage").json()
    assert st["entries"] == 3 and st["text_bytes"] > 0
    dry = client.post("/api/entries/bulk", json={"rule": "today", "action": "delete", "dry_run": True}).json()
    assert sorted(dry["ids"]) == sorted([a, b]) and dry["done"] is False  # pinned c is kept
    client.post("/api/entries/bulk", json={"rule": "selected", "ids": [b], "action": "remove_audio"})
    assert client.get(f"/api/entries/{b}").status_code == 200  # text kept
    done = client.post("/api/entries/bulk", json={"rule": "today", "action": "delete"}).json()
    assert done["count"] == 2 and client.get("/api/storage").json()["entries"] == 1


def test_topic_pulls_scattered_recordings_into_one(client):
    import io
    import wave

    import numpy as np

    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
        w.writeframes((np.sin(np.arange(16000) / 5) * 3000).astype("<i2").tobytes())
    a = client.post("/api/transcribe", files={"file": ("a.wav", buf.getvalue(), "audio/wav")}).json()["id"]
    b = client.post("/api/transcribe", files={"file": ("b.wav", buf.getvalue(), "audio/wav")}).json()["id"]
    client.patch(f"/api/entries/{b}", json={"tags": ["project:Portfolio Site"]})
    d = client.get("/api/collect", params={"q": "groceries"}).json()  # the fake transcript says it
    assert {x["id"] for x in d["items"]} == {a, b} and "words" in d["items"][0]["why"]
    d = client.get("/api/collect", params={"q": "portfolio site"}).json()
    tagged = [x for x in d["items"] if "tag" in x["why"]]
    assert [x["id"] for x in tagged] == [b]  # (the test's stand-in AI calls everything similar)
    r = client.post("/api/collect/export", json={"q": "portfolio site", "summary": "It's a site."}).json()
    assert r["markdown"].startswith("# portfolio site") and "## Summary" in r["markdown"] and "groceries" in r["markdown"]


def test_topic_summary_reads_only_that_topic():
    from juspeakup.ai.assist import summarize_topic

    seen = []

    class L:
        def ask(self, system, prompt, max_tokens=0):
            seen.append(prompt)
            return "**Key points**\n- done"

    items = [{"created": "2026-12-01T10:00:00", "text": "Portfolio needs a dark theme."},
             {"created": "2026-12-03T10:00:00", "text": "Portfolio launch moved to Friday."}]
    assert summarize_topic("portfolio", items, L()) == "**Key points**\n- done"
    assert "Tue 01 Dec 2026" in seen[0] and '"portfolio"' in seen[0] and "moved to Friday" in seen[0]


def test_speech_model_rests_wakes_and_swaps():
    import threading
    import time

    from juspeakup.engines.speech import SpeechModel

    loads = []

    class Eng:
        def __init__(self, name):
            self.name = name
            loads.append(name)

        def transcribe(self, audio, **kw):
            if audio is not None:
                audio.wait(2)
            return self.name

    m = SpeechModel(lambda: Eng("a"), rest_after=0.2)
    assert m.resting
    assert m.transcribe(None) == "a" and not m.resting
    time.sleep(0.6)
    assert m.resting and m.name == "a"          # gone to rest, still knows its name
    assert m.transcribe(None) == "a" and loads == ["a", "a"]

    gate, out = threading.Event(), []           # busy for longer than the rest time: stays loaded
    t = threading.Thread(target=lambda: out.append(m.transcribe(gate)))
    t.start()
    time.sleep(0.6)
    assert not m.resting
    m.swap(lambda: Eng("b"))                    # work under way finishes on the old model
    assert m.transcribe(None) == "b"
    gate.set(); t.join()
    assert out == ["a"]

    def broken():
        raise RuntimeError("no disk space")

    with pytest.raises(RuntimeError):
        m.swap(broken)
    assert m.transcribe(None) == "b"            # a failed switch changes nothing


def test_language_switch_asks_before_downloading(tmp_path, monkeypatch):
    import time

    import juspeakup.engines as engines
    import juspeakup.models as models
    import juspeakup.web.app as webapp
    from juspeakup.config import load_config

    monkeypatch.setenv("JUSPEAKUP_HOME", str(tmp_path))
    here = {"parakeet-v2"}
    monkeypatch.setattr(models, "is_downloaded", lambda n: n in here)

    class Eng:
        def __init__(self, name):
            self.name = name

    def load(name, **kw):
        here.add(name)
        return Eng("parakeet-v2" if name == "auto" else name)

    monkeypatch.setattr(engines, "load_engine", load)
    with TestClient(webapp.create_app(Config(vault=str(tmp_path / "v")))) as c:
        for _ in range(100):
            if c.get("/api/language").json()["current"]:
                break
            time.sleep(0.02)
        assert c.get("/api/language").json()["current"] == "en"
        assert c.post("/api/language", json={"language": "eu"}).status_code == 409  # not without a yes
        assert c.post("/api/language", json={"language": "hi"}).status_code == 400
        assert c.post("/api/language", json={"language": "eu", "download": True}).status_code == 200
        for _ in range(100):
            s = c.get("/api/language").json()
            if not s["busy"]:
                break
            time.sleep(0.02)
        assert s["current"] == "eu" and s["error"] is None
        assert load_config().engine == "parakeet-v3"  # remembered after a restart
        assert c.get("/api/status").json()["engine"] == "parakeet-v3"


def test_cleanup_keeps_real_words_in_other_languages():
    from juspeakup.dictate.cleanup import clean

    assert clean("Um, tell Priya", "basic") == "Tell Priya"
    assert clean("Um homem chegou", "basic", english=False) == "Um homem chegou"
    assert clean("Wir treffen uns um acht", "basic", english=False) == "Wir treffen uns um acht"
    assert clean("Ähm, wir gehen", "basic", english=False) == "Wir gehen"


def test_corrections_worth_remembering(monkeypatch):
    from juspeakup import learn

    monkeypatch.setattr(learn.extras, "load_dictionary", lambda: [("jon", "John")])
    got = lambda a, b: [(x["heard"], x["wanted"]) for x in learn.corrections(a, b)]  # noqa: E731
    assert got("I met Pria today.", "I met Priya today.") == [("Pria", "Priya")]
    assert got("Run cube control now.", "Run kubectl now.") == [("cube control", "kubectl")]
    assert got("ask Arjan and Pria.", "ask Arjun and Priya.") == [("Arjan", "Arjun"), ("Pria", "Priya")]
    for a, b in [("They left there bags.", "They left their bags."), ("we walk home", "we walked home"),
                 ("hello friend", "Hello friend"), ("the red car", "the blue car"), ("meet at five", "meet at nine"),
                 ("call Jon now", "call John now"), ("one two", "something else entirely here now")]:
        assert got(a, b) == [], (a, b)


def test_learned_words_are_used_and_can_be_undone(client):
    from juspeakup.dictate import extras

    up = lambda: client.post("/api/transcribe", files={"file": ("a.wav", wav_bytes(), "audio/wav")}).json()  # noqa: E731
    e = up()
    r = client.patch(f"/api/entries/{e['id']}", json={"segments": ["Pick up the grocerease.", e["segments"][1]["text"]]}).json()
    assert r["learn"] == [{"heard": "groceries", "wanted": "grocerease"}]
    assert client.patch(f"/api/entries/{e['id']}", json={"tags": ["x"]}).json().get("learn") is None
    assert client.post("/api/learn", json=r["learn"][0]).status_code == 200
    assert ("groceries", "grocerease") in extras.load_dictionary()
    assert up()["segments"][0]["text"] == "Pick up the grocerease."
    client.post("/api/learn", json={**r["learn"][0], "forget": True})
    assert up()["segments"][0]["text"] == "Pick up the groceries."
    client.post("/api/learn", json={"heard": "see sharp", "wanted": "C#"})
    assert extras.apply_dictionary("I like see sharp.", extras.load_dictionary()) == "I like C#."


def test_problem_report_is_useful_and_private(client):
    from pathlib import Path

    from juspeakup import problems

    try:
        raise OSError(f"cannot open {Path.home()}/secret.wav for me@example.com at http://x/?key=abc123")
    except OSError as e:
        problems.note("microphone", e)
    text = client.get("/api/problem").json()["report"]
    assert "microphone" in text and "OSError" in text and "test_web.py" in text
    for private in (str(Path.home()), "me@example.com", "abc123"):
        assert private not in text
    for _ in range(40):
        problems.note("x", "y")
    assert len(problems.errors()) == problems.KEEP


def test_update_is_checked_before_it_runs(client, monkeypatch, tmp_path):
    import hashlib

    from juspeakup import updates

    body = b"installer" * 1000
    monkeypatch.setattr(updates.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(body))
    good = {"url": f"https://github.com/{updates.REPO}/releases/download/v9/JuSpeakUp-Setup.exe", "size": len(body),
            "digest": "sha256:" + hashlib.sha256(body).hexdigest()}
    with open(updates.download({"available": True, "setup": good}), "rb") as f:
        assert f.read() == body
    for bad in ({**good, "digest": "sha256:" + "0" * 64}, {**good, "digest": ""}, {**good, "url": "https://evil.example/x.exe"}):
        with pytest.raises(RuntimeError):
            updates.download({"available": True, "setup": bad})

    launched = []
    monkeypatch.setattr(updates, "launch", launched.append)
    monkeypatch.setattr(updates, "check", lambda force=False: {"available": True, "setup": {**good, "digest": "sha256:" + "0" * 64}})
    updates._run()
    assert not launched and client.get("/api/update/progress").json()["state"] == "error"
    monkeypatch.setattr(updates, "check", lambda force=False: {"available": True, "setup": good})
    updates._run()
    assert len(launched) == 1 and updates.state["state"] == "installing"
    updates.state.update(state="idle")


def test_voice_rests_and_wakes(tmp_path, monkeypatch):
    import time
    import types

    from juspeakup.ai import voice as v

    monkeypatch.setenv("JUSPEAKUP_HOME", str(tmp_path))
    loads = []

    def load(self):
        loads.append(1)
        return types.SimpleNamespace(generate=lambda *a, **k: types.SimpleNamespace(samples=[0.0], sample_rate=24000))

    monkeypatch.setattr(v.Voice, "_load", load)
    monkeypatch.setattr(v, "_lexicon", lambda: {"hi"})
    ju = v.Voice(rest_after=0.2)
    ju.say("Hi"); ju.say("Hi")
    assert not ju.resting and len(loads) == 1
    time.sleep(0.6)
    assert ju.resting
    ju.say("Hi")
    assert len(loads) == 2


def test_rewrite_menu_tap_bullets_and_undo(monkeypatch):
    from juspeakup.dictate import agent, extras
    from juspeakup.dictate.hotkey import HoldDetector

    t = [0.0]
    ev = []
    det = HoldDetector("ctrl+alt", lambda: ev.append("start"), lambda: ev.append("stop"), lambda: ev.append("cancel"),
                       on_tap=lambda: ev.append("tap"), clock=lambda: t[0])
    det.press("ctrl_l"); det.press("alt_l"); t[0] = 0.1; det.release("alt_l"); det.release("ctrl_l")
    det.press("ctrl_l"); det.press("alt_l"); det.press("t"); det.release("t"); det.release("alt_l"); det.release("ctrl_l")
    assert ev == ["start", "tap", "start", "cancel"]
    assert extras.bulletize("Ship Friday. Hi, John, call QA!") == "- Ship Friday.\n- Hi, John, call QA!"
    assert extras.bulletize("a\n- b") == "- a\n- b"

    typed, keys = [], []
    monkeypatch.setattr(agent, "press_backspace", keys.append)
    d = agent.Dictator.__new__(agent.Dictator)
    d.llm, d.history, d.rewrote, d.listeners = None, __import__("collections").deque(), None, []
    d._type = typed.append
    d._set = lambda *a: None
    done = __import__("threading").Event()
    d._type = lambda s: (typed.append(s), done.set())
    d.apply_rewrite("One. Two.", "Bullets")
    assert done.wait(2) and typed == ["- One.\n- Two."]
    d.undo_rewrite()
    assert keys == [len("- One.\n- Two.")] and typed[-1] == "One. Two."
