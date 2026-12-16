// Home page: ask first, today at a glance, to-dos and dates Ju heard (AI only), and insights.
// The full list of recordings lives on the Recordings page.
"use strict";

const RECENT_Q = "ju_recent_q";
const H = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

function setPage(p) {
  document.body.classList.toggle("page-home", p === "home");
  document.querySelectorAll(".pages button").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.page === p)));
  localStorage.setItem("ju_page", p);
  if (p === "home") renderHome();
}
window.setPage = setPage;
document.querySelectorAll(".pages button").forEach((b) => (b.onclick = () => setPage(b.dataset.page)));

function rememberQuestion(q) {
  const list = [q, ...JSON.parse(localStorage.getItem(RECENT_Q) || "[]").filter((x) => x !== q)].slice(0, 5);
  localStorage.setItem(RECENT_Q, JSON.stringify(list));
}
function askFromHome(q) {
  q = q.trim();
  if (!q) return;
  rememberQuestion(q);
  setPage("recs");
  $("#askQ").value = q;
  $("#askForm").requestSubmit();
}

// anything that opens a recording, searches or asks moves to the Recordings page
const _openEntry = openEntry;
openEntry = (...a) => { setPage("recs"); return _openEntry(...a); };
$("#q").addEventListener("input", () => { if (document.body.classList.contains("page-home")) setPage("recs"); });
$("#askForm").addEventListener("submit", () => { const q = $("#askQ").value.trim(); if (q) rememberQuestion(q); setPage("recs"); });

function homeGreeting(name) {
  const h = new Date().getHours();
  const part = h < 5 ? "Up late" : h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : "Good evening";
  return name ? `${part}, ${name}` : part;
}
const mins = (m) => (m < 1 ? `${Math.round(m * 60)}s` : m < 60 ? `${Math.round(m)} min` : `${(m / 60).toFixed(1)} h`);
const short = (iso) => new Date(iso).toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" });

async function renderHome() {
  const box = $("#home");
  let d, me = {};
  try {
    [d, me] = await Promise.all([api("/api/home"), api("/api/settings/app").catch(() => ({}))]);
  } catch (e) { box.innerHTML = `<p class="hint">Couldn't load the home page: ${H(e.message)}</p>`; return; }
  const t = d.today;
  const recent = JSON.parse(localStorage.getItem(RECENT_Q) || "[]");
  const ideas = [
    ...d.topics.slice(0, 2).map((x) => `What did I say about ${x}?`),
    ...d.people.slice(0, 1).map((x) => `What did ${x} say?`),
    "What did I promise this week?", "Summarise today",
  ].slice(0, 5);
  const maxMin = Math.max(1, ...d.week.map((w) => w.minutes));
  const link = (x) => `<li><button class="hl-item" data-open="${H(x.id)}"><span>${H(x.text.replace(/\*\*/g, ""))}</span><small>${short(x.created)}</small></button></li>`;

  const stat = (n, label) => `<div class="stat"><b>${n}</b><span>${label}</span></div>`;
  const total = d.week.reduce((a, w) => a + w.minutes, 0);
  box.innerHTML = `
  <div class="home-hero">
    <div class="home-date">${new Date().toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" })}</div>
    <h1>${H(homeGreeting(me.user_name))}.</h1>
    <form class="home-ask" id="homeAsk"><input id="homeQ" placeholder="Ask Ju about anything you said…" autocomplete="off"><button class="btn primary">Ask</button></form>
    <p class="ai-rest" id="aiRest" hidden></p>
    <div class="home-chips">${ideas.map((q) => `<button class="chip-q" data-q="${H(q)}">${H(q)}</button>`).join("")}</div>
    ${recent.length ? `<div class="home-recent"><span>Recent</span>${recent.map((q) => `<button data-q="${H(q)}">${H(q)}</button>`).join("")}</div>` : ""}
  </div>

  <div class="hcard stats">
    ${stat(mins(t.minutes), "spoken today")}${stat(t.words.toLocaleString(), "words")}${stat(t.dictations, "voice typing")}
    ${stat(t.recordings, "recordings")}${stat(t.asks, "asked Ju")}${stat(d.streak, d.streak === 1 ? "day streak" : "day streak")}
  </div>

  ${!d.ai ? "" : d.todos.length || d.upcoming.length ? `<div class="hgrid two">
    <div class="hcard"><h2>To-dos Ju heard</h2>${d.todos.length ? `<ul class="hl">${d.todos.map(link).join("")}</ul>`
      : `<p class="hint">Nothing open.</p>`}</div>
    <div class="hcard"><h2>Coming up</h2>${d.upcoming.length ? `<ul class="hl">${d.upcoming.map(link).join("")}</ul>`
      : `<p class="hint">No dates mentioned.</p>`}</div>
  </div>` : `<p class="home-quiet">${ic("check")} No open to-dos or dates in the last two weeks.</p>`}

  <div class="hgrid three open">
    <div class="hsec"><h2>This week</h2><p class="sec-sub">${mins(total)} spoken in ${d.week.reduce((a, w) => a + w.count, 0)} recordings</p>
      <div class="bars">${d.week.map((w) => `<div class="bar-col" title="${short(w.day)}: ${mins(w.minutes)} in ${w.count} recordings">
        ${w.minutes && w.minutes === maxMin ? `<em>${mins(w.minutes)}</em>` : ""}<i class="${w.count ? "" : "none"}" style="height:${w.count ? Math.max(6, (w.minutes / maxMin) * 100) : 0}%"></i><span>${new Date(w.day).toLocaleDateString(undefined, { weekday: "narrow" })}</span></div>`).join("")}</div>
    </div>
    <div class="hsec"><h2>You talk about</h2>
      ${d.people.length || d.topics.length ? `<div class="home-chips tight">${[...d.topics, ...d.people].slice(0, 10).map((x) =>
        `<button class="chip-q" data-topic="${H(x)}">${H(x)}</button>`).join("")}</div>` : `<p class="hint">Topics and people you mention show up here.</p>`}
    </div>
    <div class="hsec"><h2>About you <small id="aboutSaved"></small></h2>
      <textarea id="aboutMe" rows="4" maxlength="1500" placeholder="Tell Ju about yourself: age, work, likes, dislikes, how you like answers… Stays on this computer.">${H(me.about_me || "")}</textarea>
    </div>
  </div>

  <div class="hcard">
    <h2>Latest <button class="see-all" data-page-go="recs">See all ${d.total}</button></h2>
    ${d.latest.length ? `<ul class="hl">${d.latest.map((x) => `<li><button class="hl-item plain" data-open="${H(x.id)}">${ic(x.dictation ? "microphone" : "waveform", "kind")}<span>${H(x.title.split(/(?<=[.!?])\s/)[0])}</span><time>${new Date(x.created).toDateString() === new Date().toDateString() ? new Date(x.created).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }) : short(x.created)}</time><span class="len">${mins(x.duration / 60)}</span></button></li>`).join("")}</ul>`
      : `<p class="hint">Nothing recorded yet. Tap Ju on the left, or hold Ctrl+Alt anywhere.</p>`}
  </div>`;

  const ab = $("#aboutMe", box);
  ab.onchange = async () => {
    await fetch("/api/settings/app", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ about_me: ab.value }) });
    $("#aboutSaved", box).textContent = "saved";
    setTimeout(() => { const el = $("#aboutSaved", box); if (el) el.textContent = ""; }, 1800);
  };
  $("#homeAsk", box).onsubmit = (e) => { e.preventDefault(); askFromHome($("#homeQ", box).value); };
  showAIRest();
  box.querySelectorAll("[data-q]").forEach((b) => (b.onclick = () => askFromHome(b.dataset.q)));
  box.querySelectorAll("[data-open]").forEach((b) => (b.onclick = () => openEntry(b.dataset.open)));
  box.querySelectorAll("[data-topic]").forEach((b) => (b.onclick = () => openTopicPage(b.dataset.topic)));
  box.querySelectorAll("[data-search]").forEach((b) => (b.onclick = () => {
    setPage("recs"); $("#q").value = b.dataset.search; $("#q").dispatchEvent(new Event("input"));
  }));
  box.querySelector("[data-page-go]").onclick = () => setPage("recs");
}

// start on Home, unless the link opens a recording
setPage(new URLSearchParams(location.search).get("open") ? "recs" : (localStorage.getItem("ju_page") || "home"));


// Ju's AI unloads after 15 idle minutes, to keep the computer cool. Say so, so a slow first answer isn't a surprise.
async function showAIRest() {
  const el = document.getElementById("aiRest");
  if (!el) return;
  try {
    const s = await api("/api/ai/status");
    el.hidden = !s.ok || s.loaded;
    el.innerHTML = `${emo("sleeping_face")}<span>Ju's AI is resting to keep your computer cool (it rests after 15 quiet minutes).
      The first answer takes about 40 seconds while it wakes up; after that, a few seconds.</span>
      <button class="mini" id="aiWake">Wake it now</button>`;
    const b = document.getElementById("aiWake");
    if (b) b.onclick = async () => {
      b.disabled = true; b.textContent = "Waking up… about 40 s";
      await api("/api/ai/warm", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
      const until = Date.now() + 120000;
      while (Date.now() < until) {
        await new Promise((r) => setTimeout(r, 4000));
        if ((await api("/api/ai/status")).loaded) { el.hidden = true; toast("Ju is awake. Answers now take a few seconds."); return; }
      }
      b.disabled = false; b.textContent = "Wake it now";
    };
  } catch { el.hidden = true; }
}
