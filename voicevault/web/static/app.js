// VoiceVault web UI. Plain JS, no build step. Talks only to this machine's /api.
"use strict";

const $ = (s, el = document) => el.querySelector(s);
const api = async (path, opts = {}) => {
  const r = await fetch(path, opts);
  if (!r.ok) {
    let msg = r.statusText;
    try { msg = (await r.json()).detail || msg; } catch {}
    throw new Error(msg);
  }
  return r.json();
};
const clock = (t) => {
  t = Math.max(0, Math.floor(t));
  const h = Math.floor(t / 3600), m = Math.floor((t % 3600) / 60), s = t % 60;
  const mm = String(m).padStart(2, "0"), ss = String(s).padStart(2, "0");
  return h ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
};
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const when = (iso) => new Date(iso).toLocaleString(undefined, { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const splitTags = (s) => s.split(",").map((t) => t.trim().replace(/^#/, "")).filter(Boolean);
function toast(msg, ms = 2600) {
  const t = document.createElement("div");
  t.className = "toast"; t.textContent = msg;
  document.body.append(t);
  setTimeout(() => t.remove(), ms);
}

// ---------------- engine status ----------------
async function pollStatus() {
  const el = $("#status");
  try {
    const s = await api("/api/status");
    el.className = "pill " + (s.state === "ready" ? "ready" : s.state === "error" ? "error" : "");
    el.textContent = s.state === "ready" ? `● ${s.engine}` : s.state === "error" ? "engine error" : "loading engine…";
    el.title = s.state === "error" ? s.error : `Vault: ${s.vault}`;
    if (s.state === "loading") setTimeout(pollStatus, 1500);
  } catch { el.textContent = "offline"; setTimeout(pollStatus, 3000); }
}

// ---------------- list & search ----------------
const state = { q: "", tag: null, selected: null };
let searchTimer;

async function loadList() {
  const p = new URLSearchParams({ q: state.q, limit: "100" });
  if (state.tag) p.set("tag", state.tag);
  const data = await api("/api/entries?" + p);
  const ul = $("#list");
  ul.innerHTML = "";
  if (!data.results.length) {
    ul.innerHTML = `<li class="none">${state.q ? "No matches." : "Nothing here yet. Press the red button and say something."}</li>`;
    return;
  }
  for (const r of data.results) {
    const li = document.createElement("li");
    li.dataset.id = r.id;
    if (r.id === state.selected) li.className = "sel";
    const tags = (r.tags || []).map((t) => `<span class="tag">#${esc(t)}</span>`).join(" ");
    const body = data.mode === "search"
      ? esc(r.snippet).replace(/\x02/g, "<mark>").replace(/\x03/g, "</mark>")
      : esc(r.title || r.preview || "(no speech)");
    const right = data.mode === "search" ? `@${clock(r.start)}` : clock(r.duration);
    li.innerHTML = `<div class="when"><span>${when(r.created)} ${tags}</span><span>${right}</span></div><div class="prev">${body}</div>`;
    li.onclick = () => openEntry(r.id, data.mode === "search" ? r.start : null);
    ul.append(li);
  }
}

async function loadTags() {
  const tags = await api("/api/tags");
  const box = $("#tagFilter");
  box.innerHTML = "";
  for (const { tag, count } of tags) {
    const b = document.createElement("button");
    b.className = "chip" + (state.tag === tag ? " on" : "");
    b.textContent = `#${tag} ${count}`;
    b.onclick = () => { state.tag = state.tag === tag ? null : tag; loadTags(); loadList(); };
    box.append(b);
  }
}

const refresh = () => Promise.all([loadList(), loadTags()]).catch((e) => toast(e.message));

$("#q").addEventListener("input", (e) => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => { state.q = e.target.value; loadList(); }, 180);
});

// ---------------- entry view ----------------
async function openEntry(id, seekTo = null) {
  let e;
  try { e = await api(`/api/entries/${encodeURIComponent(id)}`); } catch (err) { toast(err.message); return; }
  state.selected = id;
  document.querySelectorAll("#list li").forEach((li) => li.classList.toggle("sel", li.dataset.id === id));
  document.body.classList.add("show-detail");

  const view = $("#detail");
  view.innerHTML = "";
  view.append($("#detailTpl").content.cloneNode(true));
  const title = $(".title", view), tagsIn = $(".tags-input", view), player = $(".player", view);
  const saveBtn = $(".save", view), segList = $(".segments", view);

  title.value = e.title || "";
  tagsIn.value = (e.tags || []).join(", ");
  $(".meta", view).textContent =
    `${new Date(e.created).toLocaleString()} · ${clock(e.duration)} · ${e.engine}${e.language ? " · " + e.language : ""} · ${e.device}`;
  $(".export", view).href = "data:text/markdown;charset=utf-8," + encodeURIComponent(toMarkdown(e));
  $(".export", view).download = `${e.id}.md`;

  // Safari/iPhone cannot play Ogg Opus: ask the server for AAC instead
  const opusOk = player.canPlayType('audio/ogg; codecs="opus"') !== "";
  if (e.has_audio) player.src = `/api/entries/${encodeURIComponent(e.id)}/audio${opusOk ? "" : "?format=m4a"}`;
  else player.remove();

  const terms = state.q.match(/\w+/g) || [];
  const hl = (text) => {
    let h = esc(text);
    for (const t of terms) h = h.replace(new RegExp(`\\b(${t}\\w*)`, "gi"), "<mark>$1</mark>");
    return h;
  };

  e.segments.forEach((s) => {
    const li = document.createElement("li");
    li.dataset.start = s.start; li.dataset.end = s.end;
    const ts = document.createElement("button");
    ts.className = "ts"; ts.textContent = clock(s.start);
    ts.title = "Play from here"; ts.disabled = !e.has_audio;
    ts.onclick = () => { player.currentTime = s.start; player.play(); };
    const txt = document.createElement("div");
    txt.className = "txt" + (s.confidence != null && s.confidence < 0.6 ? " low" : "");
    if (s.confidence != null && s.confidence < 0.6) txt.title = `Low confidence (${Math.round(s.confidence * 100)}%)`;
    txt.contentEditable = "plaintext-only";
    txt.spellcheck = true;
    txt.innerHTML = hl(s.text);
    txt.oninput = () => { saveBtn.disabled = false; };
    li.append(ts, txt);
    segList.append(li);
  });
  if (!e.segments.length) segList.innerHTML = `<li><span></span><em class="hint">No speech was recognized.</em></li>`;

  player?.addEventListener?.("timeupdate", () => {
    const t = player.currentTime;
    segList.querySelectorAll("li").forEach((li) => li.classList.toggle("playing", t >= +li.dataset.start && t < +li.dataset.end));
  });
  if (seekTo != null && e.has_audio) player.addEventListener("loadedmetadata", () => { player.currentTime = seekTo; }, { once: true });

  title.oninput = tagsIn.oninput = () => { saveBtn.disabled = false; };
  saveBtn.onclick = async () => {
    const segments = [...segList.querySelectorAll(".txt")].map((d) => d.textContent);
    try {
      await api(`/api/entries/${encodeURIComponent(e.id)}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ title: title.value, tags: splitTags(tagsIn.value), segments: e.segments.length ? segments : null }),
      });
      toast("Saved");
      await refresh();
      openEntry(e.id);
    } catch (err) { toast(err.message); }
  };
  const sumBox = $(".summary", view), sumBtn = $(".summarize", view);
  if (e.summary) { sumBox.innerHTML = md(e.summary); sumBox.hidden = false; sumBtn.textContent = "✨ Re-summarize"; }
  sumBtn.onclick = async () => {
    sumBtn.disabled = true; sumBtn.textContent = "Summarizing…";
    try {
      const u = await api(`/api/entries/${encodeURIComponent(e.id)}/summarize`, { method: "POST" });
      sumBox.innerHTML = md(u.summary || "(nothing to summarize)"); sumBox.hidden = false;
      sumBtn.textContent = "✨ Re-summarize";
    } catch (err) { toast(err.message, 6000); sumBtn.textContent = "✨ Summarize"; }
    finally { sumBtn.disabled = false; }
  };
  $(".copy", view).onclick = async () => {
    const text = [...segList.querySelectorAll(".txt")].map((d) => d.textContent).join(" ");
    try { await navigator.clipboard.writeText(text); toast("Copied"); } catch { toast("Copy needs HTTPS or localhost"); }
  };
  $(".delete", view).onclick = async () => {
    if (!confirm("Delete this recording and its transcript? This removes the files from your vault.")) return;
    await api(`/api/entries/${encodeURIComponent(e.id)}`, { method: "DELETE" });
    state.selected = null;
    view.innerHTML = `<div class="empty"><p>Deleted.</p></div>`;
    document.body.classList.remove("show-detail");
    refresh();
  };
  $(".back", view).onclick = () => document.body.classList.remove("show-detail");
}

// Tiny, safe Markdown subset for AI output: paragraphs, bullets, [ ] tasks, **bold**, [n] citations.
function md(text, cite) {
  const inline = (s) => esc(s)
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/\[(\d+)\]/g, (m, n) => cite ? `<a href="#" class="cite" data-n="${n}">[${n}]</a>` : m);
  let html = "", inList = false;
  for (const raw of String(text).split("\n")) {
    const line = raw.trim();
    const li = line.match(/^[-*•]\s+(.*)$/) || line.match(/^\d+[.)]\s+(.*)$/);
    if (li) {
      if (!inList) { html += "<ul>"; inList = true; }
      const task = li[1].match(/^\[( |x)\]\s*(.*)$/i);
      html += task ? `<li class="task">${task[1].trim() ? "☑" : "☐"} ${inline(task[2])}</li>` : `<li>${inline(li[1])}</li>`;
      continue;
    }
    if (inList) { html += "</ul>"; inList = false; }
    if (!line) continue;
    const h = line.match(/^#{1,4}\s+(.*)$/);
    html += h ? `<h4>${inline(h[1])}</h4>` : `<p>${inline(line)}</p>`;
  }
  return html + (inList ? "</ul>" : "");
}

// ---------------- ask your recordings ----------------

$("#askForm").onsubmit = async (ev) => {
  ev.preventDefault();
  const question = $("#askQ").value.trim();
  if (!question) return;
  const view = $("#detail");
  document.body.classList.add("show-detail");
  view.innerHTML = `<div class="answer"><button class="back icon-btn" aria-label="Back">←</button><h3>${esc(question)}</h3><p class="hint">Searching your recordings and thinking… (the first question can take a minute while the local AI loads)</p></div>`;
  $(".back", view).onclick = () => document.body.classList.remove("show-detail");
  try {
    const a = await api("/api/ask", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ question }) });
    const box = $(".answer", view);
    const shown = a.sources.filter((s) => !a.cited.length || a.cited.includes(s.n));
    box.innerHTML = `<button class="back icon-btn" aria-label="Back">←</button><h3>${esc(question)}</h3>
      <div class="answer-text">${md(a.answer, true)}</div>
      ${shown.length ? "<h4>Sources</h4>" : ""}
      <ol class="sources">${shown.map((s) => `<li data-n="${s.n}"><a href="#" data-id="${esc(s.id)}" data-start="${s.start}">[${s.n}] ${esc(when(s.created))} · ${clock(s.start)}${s.title ? " · " + esc(s.title) : ""}</a><div class="hint">${esc(s.text)}</div></li>`).join("")}</ol>`;
    $(".back", box).onclick = () => document.body.classList.remove("show-detail");
    const open = (s) => openEntry(s.id, s.start);
    box.querySelectorAll(".sources a").forEach((el) => el.onclick = (e) => { e.preventDefault(); open({ id: el.dataset.id, start: +el.dataset.start }); });
    box.querySelectorAll("a.cite").forEach((el) => el.onclick = (e) => {
      e.preventDefault();
      const s = a.sources.find((x) => x.n === +el.dataset.n);
      if (s) open(s);
    });
  } catch (err) {
    $(".answer", view).innerHTML = `<h3>${esc(question)}</h3><p>${esc(err.message)}</p>`;
  }
};

function toMarkdown(e) {
  return `# ${e.title || new Date(e.created).toLocaleString()}\n\n` +
    (e.summary ? `## Summary\n\n${e.summary}\n\n## Transcript\n\n` : "") +
    e.segments.map((s) => `**[${clock(s.start)}]** ${s.text}  `).join("\n") + "\n";
}

// ---------------- upload (drag & drop, file picker) ----------------
async function upload(blob, name, extra = {}) {
  const job = document.createElement("div");
  job.className = "job";
  job.innerHTML = `<span>Transcribing ${esc(name)}…</span><span class="spinner"></span>`;
  $("#jobs").append(job);
  const fd = new FormData();
  fd.append("file", blob, name);
  fd.append("tags", extra.tags || "");
  if (extra.recorded) fd.append("recorded", extra.recorded);
  try {
    const e = await api("/api/transcribe", { method: "POST", body: fd });
    job.remove();
    await refresh();
    openEntry(e.id);
  } catch (err) {
    job.className = "job err";
    job.innerHTML = `<span>${esc(name)}: ${esc(err.message)}</span><button class="icon-btn">×</button>`;
    $("button", job).onclick = () => job.remove();
  }
}

const drop = $("#drop"), fileInput = $("#fileInput");
fileInput.onchange = () => { for (const f of fileInput.files) upload(f, f.name, { tags: $("#recTags").value, recorded: new Date(f.lastModified).toISOString() }); fileInput.value = ""; };
drop.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") fileInput.click(); });
["dragenter", "dragover"].forEach((ev) => document.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
["dragleave", "drop"].forEach((ev) => document.addEventListener(ev, (e) => { e.preventDefault(); if (ev === "drop" || e.target === drop) drop.classList.remove("over"); }));
document.addEventListener("drop", (e) => {
  for (const f of e.dataTransfer?.files || []) upload(f, f.name, { tags: $("#recTags").value, recorded: new Date(f.lastModified).toISOString() });
});

// ---------------- browser recording ----------------
const rec = { stream: null, mr: null, chunks: [], t0: 0, timer: null, raf: null, ctx: null };
const recBtn = $("#recBtn");

function pickMime() {
  for (const m of ["audio/webm;codecs=opus", "audio/ogg;codecs=opus", "audio/mp4", "audio/webm"]) {
    if (window.MediaRecorder && MediaRecorder.isTypeSupported(m)) return m;
  }
  return "";
}

async function startRec() {
  if (!navigator.mediaDevices?.getUserMedia) {
    toast("This browser only allows the microphone over HTTPS. Opening setup help…", 4000);
    setTimeout(() => { location.href = "/setup"; }, 1500);
    return;
  }
  try {
    rec.stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: true } });
  } catch (e) {
    toast("Microphone permission was denied: " + e.message, 5000);
    return;
  }
  const mime = pickMime();
  rec.mr = new MediaRecorder(rec.stream, mime ? { mimeType: mime } : undefined);
  rec.chunks = [];
  rec.mr.ondataavailable = (ev) => ev.data.size && rec.chunks.push(ev.data);
  rec.mr.onstop = onRecStop;
  rec.mr.start(1000);
  rec.t0 = Date.now();
  rec.startedAt = new Date().toISOString();

  // live level meter
  rec.ctx = new AudioContext();
  const src = rec.ctx.createMediaStreamSource(rec.stream);
  const an = rec.ctx.createAnalyser();
  an.fftSize = 1024;
  src.connect(an);
  const buf = new Float32Array(an.fftSize);
  const fill = $("#meterFill");
  const draw = () => {
    an.getFloatTimeDomainData(buf);
    let sum = 0; for (const v of buf) sum += v * v;
    const db = 20 * Math.log10(Math.sqrt(sum / buf.length) + 1e-9);
    fill.style.width = Math.max(0, Math.min(100, ((db + 60) / 60) * 100)) + "%";
    rec.raf = requestAnimationFrame(draw);
  };
  draw();

  rec.timer = setInterval(() => { $("#recTime").textContent = clock((Date.now() - rec.t0) / 1000); }, 250);
  recBtn.classList.add("on");
  recBtn.setAttribute("aria-pressed", "true");
  recBtn.setAttribute("aria-label", "Stop recording");
  $("#recHint").textContent = "Recording… tap again to stop.";
}

function stopRec() {
  rec.mr?.state === "recording" && rec.mr.stop();
  rec.stream?.getTracks().forEach((t) => t.stop());
  cancelAnimationFrame(rec.raf);
  clearInterval(rec.timer);
  rec.ctx?.close();
  $("#meterFill").style.width = "0";
  recBtn.classList.remove("on");
  recBtn.setAttribute("aria-pressed", "false");
  recBtn.setAttribute("aria-label", "Start recording");
  $("#recHint").textContent = "Tap to record. Everything stays on this device.";
}

function onRecStop() {
  const type = rec.mr.mimeType || "audio/webm";
  const ext = type.includes("mp4") ? "m4a" : type.includes("ogg") ? "ogg" : "webm";
  const blob = new Blob(rec.chunks, { type });
  $("#recTime").textContent = "00:00";
  if (blob.size < 2000) { toast("Recording was empty"); return; }
  upload(blob, `recording.${ext}`, { tags: $("#recTags").value, recorded: rec.startedAt });
}

recBtn.onclick = () => (rec.mr?.state === "recording" ? stopRec() : startRec());
document.addEventListener("keydown", (e) => {
  // Space toggles recording when not typing
  if (e.code === "Space" && !e.target.closest("input, [contenteditable], textarea, button")) { e.preventDefault(); recBtn.click(); }
});

// ---------------- start ----------------
pollStatus();
refresh();
