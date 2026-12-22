// Talk to Ju: hold the mic to ask out loud, and Ju answers in its own voice
// (Kokoro, running on this computer). Nothing leaves the device.
"use strict";

const talk = {
  on: localStorage.getItem("ju_speaks") === "1",
  voice: localStorage.getItem("ju_voice") || "",
  ready: false,
  run: 0,           // bumps on every new answer / stop, so old audio quits
  audio: null,
  ctx: null,
};

async function voiceStatus() {
  try { const s = await api("/api/voice"); talk.ready = s.ready && !s.busy; return s; } catch { return null; }
}

function stopSpeaking() {
  talk.run++;
  if (talk.audio) { talk.audio.pause(); talk.audio = null; }
  document.querySelectorAll(".ju-speaking").forEach((el) => el.classList.remove("ju-speaking"));
  document.querySelectorAll("[data-ju] svg, svg.ju").forEach((s) => s.style.removeProperty("--lv"));
  document.querySelectorAll(".listen").forEach((b) => { b.textContent = "▶ Listen"; });
}

async function fetchSentence(text) {
  const r = await fetch("/api/speak", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text }) });  // voice and speed come from Settings
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || "Ju couldn't speak");
  return URL.createObjectURL(await r.blob());
}

function moveMouth(audio, juEls) {
  try {
    talk.ctx = talk.ctx || new AudioContext();
    const src = talk.ctx.createMediaElementSource(audio);
    const an = talk.ctx.createAnalyser();
    an.fftSize = 512;
    src.connect(an); an.connect(talk.ctx.destination);
    const buf = new Uint8Array(an.fftSize);
    const tick = () => {
      if (audio.paused || audio.ended) { juEls.forEach((s) => s.style.removeProperty("--lv")); return; }
      an.getByteTimeDomainData(buf);
      let peak = 0;
      for (const v of buf) peak = Math.max(peak, Math.abs(v - 128));
      const lv = Math.min(1, peak / 50).toFixed(2);
      juEls.forEach((s) => s.style.setProperty("--lv", lv));
      requestAnimationFrame(tick);
    };
    tick();
  } catch { /* mouth stays still; the sound still plays */ }
}

// Say a whole answer: fetch sentence 1, start playing it while sentence 2 is made, and so on.
async function sayText(text, bubble, button) {
  stopSpeaking();
  if (!talk.ready) { openVoiceSetup(); return; }
  const run = talk.run;
  const { sentences } = await api("/api/speak/split", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text }) });
  if (!sentences.length) return;
  bubble?.classList.add("ju-speaking");
  if (button) button.textContent = "■ Stop";
  const juEls = [...(bubble?.querySelectorAll("svg") || []), ...document.querySelectorAll(".brand svg")];
  let next = fetchSentence(sentences[0]);
  try {
    for (let i = 0; i < sentences.length; i++) {
      const url = await next;
      if (run !== talk.run) return;
      next = i + 1 < sentences.length ? fetchSentence(sentences[i + 1]) : null;
      next?.catch(() => {});
      const a = new Audio(url);
      talk.audio = a;
      moveMouth(a, juEls);
      await new Promise((res) => { a.onended = res; a.onerror = res; a.play().catch(res); });
      URL.revokeObjectURL(url);
      if (run !== talk.run) return;
    }
  } catch (err) {
    toast?.(err.message);
  } finally {
    if (run === talk.run) stopSpeaking();
  }
}

// ---------- one-time voice download ----------
async function openVoiceSetup() {
  const s = await voiceStatus();
  if (s?.ready) return;
  document.querySelector(".voice-setup")?.remove();
  if (!(await window.askConsent("voice"))) { setSpeaks(false); return; }
  const box = document.createElement("div");
  box.className = "notice voice-setup";
  box.innerHTML = `<button id="getVoice" hidden></button>`;
  document.body.append(box);
  const start = async () => {
    await api("/api/voice/setup", { method: "POST" });
    box.innerHTML = `<span class="vs-text">Downloading Ju's voice…</span><div class="progress"><div></div></div>`;
    const poll = setInterval(async () => {
      const st = await voiceStatus();
      if (!st) return;
      if (st.error) { clearInterval(poll); box.innerHTML = `<span>Couldn't get the voice: ${esc(st.error)}</span><button class="btn" onclick="this.parentNode.remove()">Close</button>`; return; }
      const p = st.progress;
      if (p) box.querySelector(".progress div").style.width = Math.min(99, 100 * p.done_mb / p.total_mb) + "%";
      if (st.ready && !st.busy) {
        clearInterval(poll);
        box.innerHTML = `<span>Ju has a voice now.</span>`;
        setSpeaks(true);
        sayText("Hi, I'm Ju! Ask me anything about your recordings.", document.querySelector(".chat .msg.ju-msg:last-child"));
        setTimeout(() => box.remove(), 2500);
      } else if (st.ready) {
        box.querySelector(".vs-text").textContent = "Almost there: warming up Ju's voice…";
      }
    }, 800);
  };
  start();
}

function setSpeaks(on) {
  talk.on = on;
  localStorage.setItem("ju_speaks", on ? "1" : "0");
  document.querySelectorAll(".speaks-toggle").forEach((b) => {
    b.setAttribute("aria-pressed", on);
    b.innerHTML = on ? ic("speaker-high") + " Ju speaks" : ic("speaker-slash") + " Ju is quiet";
  });
  if (!on) stopSpeaking();
}

// ---------- push-to-talk ----------
let talkRec = null;
async function startListening(btn) {
  stopSpeaking();
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    fetch("/api/speech/wake", { method: "POST" }).catch(() => {});
    const chunks = [];
    talkRec = new MediaRecorder(stream);
    talkRec.ondataavailable = (e) => e.data.size && chunks.push(e.data);
    talkRec.onstop = async () => {
      stream.getTracks().forEach((t) => t.stop());
      btn.classList.remove("listening");
      btn.textContent = "…";
      const fd = new FormData();
      fd.append("file", new Blob(chunks, { type: talkRec.mimeType }), "question.webm");
      fd.append("save", "false");
      fd.append("partial", "true");   // just the words; nothing is saved
      try {
        const r = await api("/api/dictate", { method: "POST", body: fd });
        if (r.text) { talk.fromVoice = true; askJu(r.text); }
        else toast?.("I didn't catch that. Hold the button while you talk.");
      } catch (err) { toast?.(err.message); }
      btn.innerHTML = ic("microphone");
    };
    talkRec.start();
    btn.classList.add("listening");
  } catch {
    toast?.("Microphone not available.");
  }
}
function stopListening() { if (talkRec && talkRec.state === "recording") talkRec.stop(); }

function wireMic(btn) {
  btn.addEventListener("pointerdown", (e) => { e.preventDefault(); btn.setPointerCapture(e.pointerId); startListening(btn); });
  btn.addEventListener("pointerup", stopListening);
  btn.addEventListener("pointercancel", stopListening);
}

// ---------- hooks called by app.js ----------
window.juTalk = {
  decorate(view, turns) {
    if (!talk.warmed && talk.ready) { talk.warmed = true; fetch("/api/voice/warm", { method: "POST" }).catch(() => {}); }
    const head = view.querySelector(".chat-head");
    if (head && !head.querySelector(".speaks-toggle")) {
      const t = document.createElement("button");
      t.className = "btn speaks-toggle";
      t.title = "Ju reads its answers out loud (on this computer)";
      t.onclick = async () => {
        if (!talk.on && !(await voiceStatus())?.ready) { openVoiceSetup(); return; }
        setSpeaks(!talk.on);
      };
      head.insertBefore(t, head.querySelector("#newChat"));
      setSpeaks(talk.on);
    }
    const form = view.querySelector(".chat-form");
    if (form && !form.querySelector(".mic")) {
      const m = document.createElement("button");
      m.type = "button";
      m.className = "btn mic";
      m.innerHTML = ic("microphone");
      m.title = "Hold to ask out loud";
      form.insertBefore(m, form.querySelector("button"));
      wireMic(m);
    }
    const bubbles = view.querySelectorAll(".msg.ju-msg:not(.working)");
    bubbles.forEach((b, i) => {
      const t = turns.filter((x) => x.a)[i];
      if (!t || b.querySelector(".listen")) return;
      const l = document.createElement("button");
      l.className = "listen";
      l.textContent = "▶ Listen";
      l.onclick = () => (l.textContent.startsWith("■") ? stopSpeaking() : sayText(t.a.answer, b, l));
      b.querySelector(".bubble-text")?.append(l);
    });
  },
  answered(turn) {
    const spoken = talk.on || talk.fromVoice;   // asked out loud: answer out loud
    talk.fromVoice = false;
    if (!spoken || !turn.a) return;
    const bubbles = document.querySelectorAll(".chat .msg.ju-msg");
    const b = bubbles[bubbles.length - 1];
    sayText(turn.a.answer, b, b?.querySelector(".listen"));
  },
  stop: stopSpeaking,
};

// Hold the space bar (outside a text box) to ask out loud, while the chat is open.
let spaceDown = false;
document.addEventListener("keydown", (e) => {
  if (e.code !== "Space" || e.repeat || spaceDown || /INPUT|TEXTAREA|SELECT/.test(document.activeElement?.tagName)) return;
  const mic = document.querySelector(".chat .mic");
  if (!mic) return;
  e.preventDefault();
  spaceDown = true;
  startListening(mic);
});
document.addEventListener("keyup", (e) => { if (e.code === "Space" && spaceDown) { spaceDown = false; stopListening(); } });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") stopSpeaking(); });

voiceStatus();

// Ju's bubble opens the page with ?setup=voice when talk mode needs the voice: ask, then download on "yes".
if (new URLSearchParams(location.search).get("setup") === "voice") {
  history.replaceState(null, "", location.pathname);
  setTimeout(() => openVoiceSetup(), 600);
}
