// First-run welcome (with the model download), update notice and one-click AI setup.
// Uses openOverlay/closeOverlay from fun.js.

const WELCOME_KEY = "ju_welcomed";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const getJSON = async (url, opts) => { const r = await fetch(url, opts); if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText); return r.json(); };
const pct = (a, b) => (b ? Math.max(2, Math.min(100, Math.round((100 * a) / b))) : 0);

// ---------------- welcome ----------------
const TOUR = [
  ["Hold Ctrl + Alt, anywhere", "In any app (Word, WhatsApp, email), hold Ctrl and Alt, talk, then let go. Your words get typed where your cursor is."],
  ["Or tap Ju here", "Tap me on this page to record a note, a meeting or an idea. I'll write it down and keep it safe on this computer."],
  ["Find anything later", "Search what you said, or ask me in plain words: \"what did we decide about the launch?\""],
  ["I stay at the edge of your screen", "Closing this window doesn't close me, so Ctrl+Alt keeps working. Right-click me for options, or Quit to close everything."],
];

async function showWelcome() {
  const o = openOverlay(`<div class="panel welcome" role="dialog" aria-label="Welcome">
    <div class="welcome-ju"><span data-ju></span></div>
    <h3 class="welcome-title">Hi, I'm Ju!</h3>
    <p class="hint" id="wSub">I'm getting ready. This happens only once.</p>
    <div class="progress" id="wBarBox"><div class="bar" id="wBar"></div></div>
    <p class="hint" id="wNote">Downloading my ears (the free speech model, about 650 MB). After this I work offline.</p>
    <ol class="tour" id="wTour" hidden></ol>
    <div class="welcome-actions"><button class="btn primary" id="wGo" disabled>Getting ready…</button></div>
  </div>`, true);
  const bar = $("#wBar", o), note = $("#wNote", o), go = $("#wGo", o), sub = $("#wSub", o);
  go.onclick = () => { localStorage.setItem(WELCOME_KEY, "1"); closeOverlay(); };
  for (;;) {
    let s;
    try { s = await getJSON("/api/status"); } catch { await sleep(2000); continue; }
    if (!document.body.contains(o)) return;
    if (s.state === "loading") {
      if (s.download) {
        bar.style.width = pct(s.download.done_mb, s.download.total_mb) + "%";
        note.textContent = `Downloading my ears: ${s.download.done_mb} of ${s.download.total_mb} MB. After this I work offline.`;
      } else {
        bar.classList.add("busy");
        note.textContent = "Waking up the speech model…";
      }
      await sleep(1200);
      continue;
    }
    if (s.state === "error") {
      bar.parentElement.hidden = true;
      sub.textContent = "Something went wrong getting ready.";
      note.textContent = s.error + " Check your internet connection, then close and reopen JuSpeakUp.";
      go.disabled = false; go.textContent = "Close";
      juReact?.("confused");
      return;
    }
    break;
  }
  bar.style.width = "100%";
  await sleep(400);
  $("#wBarBox", o).hidden = true;
  sub.textContent = "All set! Here's how I work:";
  note.hidden = true;
  const tour = $("#wTour", o);
  tour.innerHTML = TOUR.map(([t, d]) => `<li><b>${t}</b><span class="hint">${d}</span></li>`).join("");
  tour.hidden = false;
  go.disabled = false; go.textContent = "Let's go!";
  juReact?.("party");
  juSound?.("done");
}

// ---------------- update notice ----------------
async function checkUpdate(asked = false) {
  let u;
  try { u = await getJSON("/api/update" + (asked ? "?force=true" : "")); } catch { return; }
  if (!u.available || (!asked && localStorage.getItem("ju_skip_version") === u.latest)) return;
  if (document.querySelector(".notice.update")) return;  // already shown, maybe already updating
  const bar = document.createElement("div");
  bar.className = "notice update";
  bar.innerHTML = `<span>${ic("sparkle")} JuSpeakUp ${u.latest} is out (you have ${u.current}).</span>
    ${u.one_click ? '<button class="btn primary" data-up>Update now</button>' + (u.url ? `<a class="btn" href="${esc(u.url)}" target="_blank" rel="noopener">What's new</a>` : "") : `<a class="btn" href="${u.url}" target="_blank" rel="noopener">See what's new</a>`}
    <button class="icon-btn" data-skip aria-label="Not now">${ic("x")}</button>`;
  document.body.append(bar);
  $("[data-skip]", bar).onclick = () => { localStorage.setItem("ju_skip_version", u.latest); bar.remove(); };
  $("[data-up]", bar)?.addEventListener("click", () => runUpdate(bar));
}

async function runUpdate(bar) {
  const say = (html) => { bar.innerHTML = `<span>${html}</span>`; };
  const failed = (why) => {
    say(`The update didn't go through: ${esc(why)} Nothing was changed.`);
    const again = document.createElement("button");
    again.className = "btn"; again.textContent = "Try again"; again.onclick = () => runUpdate(bar);
    const x = document.createElement("button");
    x.className = "icon-btn"; x.setAttribute("aria-label", "Close"); x.innerHTML = ic("x"); x.onclick = () => bar.remove();
    bar.append(again, x);
  };
  say("Getting the update…");
  try { await getJSON("/api/update", { method: "POST" }); } catch (err) { failed(err.message); return; }
  let gone = 0;
  for (;;) {
    let p;
    try { p = await getJSON("/api/update/progress"); gone = 0; } catch { if (++gone > 3) { say("Installing. JuSpeakUp opens again by itself."); return; } }
    if (p?.state === "error") { failed(p.error); return; }
    if (p?.state === "downloading") say(`Downloading the update: ${p.done_mb} of ${p.total_mb || "?"} MB`);
    if (p?.state === "installing") say("Checked and installing. JuSpeakUp closes and opens again by itself. Your recordings stay as they are.");
    await sleep(700);
  }
}

// ---------------- ask before any download ----------------
// Nothing optional is downloaded until the person has seen what it is and said yes.
const FIT = { good: [ic("check"), "fit-good"], slow: [ic("warning"), "fit-slow"], too_heavy: [ic("x"), "fit-bad"], no_space: [ic("x"), "fit-bad"] };
const gb = (mb) => (mb >= 1000 ? (mb / 1024).toFixed(1) + " GB" : mb + " MB");

function askConsent(feature) {
  return new Promise(async (resolve) => {
    let info;
    try { info = await getJSON("/api/optional"); } catch { resolve(false); return; }
    const f = info.features[feature];
    const [mark, cls] = FIT[f.fit.verdict] || FIT.good;
    const blocked = f.fit.verdict === "no_space";
    const o = openOverlay(`<div class="panel consent" role="dialog" aria-label="${esc(f.title)}">
      <h3><span>Turn on ${esc(f.title)}?</span><button class="icon-btn" data-close aria-label="Close">${ic("x")}</button></h3>
      <p>${esc(f.what)} This needs a one-time download.</p>
      <dl class="facts">
        <dt>Model${f.models.length > 1 ? "s" : ""}</dt><dd>${f.models.map((m) => `${esc(m.name)} <span class="hint">(${esc(m.license)}, ${esc(m.by)})</span>`).join("<br>")}</dd>
        <dt>Download</dt><dd>${gb(f.download_mb)}, once, from ${esc(f.from)}</dd>
        <dt>Memory while in use</dt><dd>about ${f.ram_gb} GB${f.gpu ? "; uses a graphics card if there is one" : ""}</dd>
        <dt>Your computer</dt><dd class="${cls}"><b>${mark}</b> ${esc(f.fit.why)}</dd>
      </dl>
      <p class="private">${ic("lock-simple")} It runs only on this computer. Nothing you say or record ever leaves it.</p>
      ${f.needs_app ? `<p class="hint">This uses ${esc(f.needs_app)}, a free app. You'll get a link to install it if it's not there yet.</p>` : ""}
      <div class="consent-actions">
        <button class="btn" data-no>Not now</button>
        <button class="btn primary" data-yes ${blocked ? "disabled" : ""}>${f.fit.verdict === "too_heavy" ? "Download anyway" : "Download " + gb(f.download_mb)}</button>
      </div>
    </div>`, true);
    let answered = false;
    const done = (v) => { if (answered) return; answered = true; closeOverlay(); resolve(v); };
    $("[data-yes]", o).onclick = () => done(true);
    $("[data-no]", o).onclick = () => done(false);
    $("[data-close]", o).addEventListener("click", () => done(false));
    new MutationObserver((_, obs) => { if (!document.body.contains(o)) { obs.disconnect(); done(false); } }).observe(document.body, { childList: true });
  });
}
window.askConsent = askConsent;

// AI features call this first: true if the AI is ready, otherwise it offers to set it up.
async function needAI() {
  try { if ((await getJSON("/api/ai/setup")).ok) return true; } catch { /* treat as not ready */ }
  openAISetup();
  return false;
}
window.needAI = needAI;

// ---------------- one-click AI setup ----------------
async function checkAI() {
  let s;
  try { s = await getJSON("/api/ai/setup"); } catch { return; }
  if (s.ok) return;
  const form = $("#askForm");
  if (!form || $("#aiSetupBtn")) return;
  const b = document.createElement("button");
  b.type = "button"; b.id = "aiSetupBtn"; b.className = "ai-setup";
  b.innerHTML = ic("sparkle") + " Turn on AI answers and summaries";
  b.onclick = openAISetup;
  form.after(b);
}

async function openAISetup() {
  let first;
  try { first = await getJSON("/api/ai/setup"); } catch { first = { ok: false, missing: ["x"] }; }
  if (!first.ok && !Object.keys(first.pulls || {}).length && !(await askConsent("ai"))) return;
  const o = openOverlay(`<div class="panel" role="dialog" aria-label="Turn on AI">
    <h3><span style="display:flex;gap:10px;align-items:center"><span data-ju></span>Give Ju a brain</span><button class="icon-btn" data-close aria-label="Close">${ic("x")}</button></h3>
    <p class="hint">Summaries, topics and "ask your recordings" use a free AI that runs on this computer (Ollama). Nothing is sent anywhere.</p>
    <div id="aiBody"></div>
  </div>`, true);
  const body = $("#aiBody", o);
  for (;;) {
    if (!document.body.contains(o)) return;
    let s;
    try { s = await getJSON("/api/ai/setup"); } catch { await sleep(2000); continue; }
    if (s.ok) {
      body.innerHTML = `<p><b>Done!</b> Ask me anything about your recordings, or open one and press Summarize.</p>`;
      $("#aiSetupBtn")?.remove();
      juReact?.("party");
      return;
    }
    if (!s.ollama) {
      body.innerHTML = `<ol class="steps">
        <li>Download and install <b>Ollama</b> (free): <a class="btn primary" href="${s.download}" target="_blank" rel="noopener">Download Ollama</a></li>
        <li>Open it once (it sits by the clock), then come back here. I'll notice by myself.</li></ol>
        <p class="hint">Works best with 8 GB of memory or more. A graphics card makes it faster but isn't needed.</p>`;
      await sleep(3000);
      continue;
    }
    const pulling = Object.keys(s.pulls).some((m) => !["success", "error"].includes(s.pulls[m].status));
    if (!pulling && !body.dataset.started) {
      body.innerHTML = `<p>Ollama is running. Now get the two small AI models (about 3 GB, once):</p>
        <p class="hint">${s.missing.join(" and ")}</p>
        <button class="btn primary" id="aiPull">Get the AI models</button>`;
      $("#aiPull", body).onclick = async () => {
        body.dataset.started = "1";
        try { await getJSON("/api/ai/setup", { method: "POST" }); } catch (e) { body.innerHTML = `<p class="hint">${e.message}</p>`; }
      };
      if (!body.dataset.autostarted) { body.dataset.autostarted = "1"; $("#aiPull", body).click(); }  // they already said yes
      await sleep(1500);
      continue;
    }
    body.innerHTML = s.models.map((m) => {
      const p = s.pulls[m] || { status: s.missing.includes(m) ? "waiting" : "success" };
      const w = p.status === "success" ? 100 : pct(p.done, p.total);
      return `<div class="pull"><span>${m}</span><span class="hint">${p.status === "error" ? "Failed: " + p.error : p.status === "success" ? "Ready" : p.total ? Math.round(p.done / 2 ** 20) + " / " + Math.round(p.total / 2 ** 20) + " MB" : p.status}</span>
        <div class="progress"><div class="bar" style="width:${w}%"></div></div></div>`;
    }).join("");
    if (Object.values(s.pulls).some((p) => p.status === "error")) { delete body.dataset.started; body.insertAdjacentHTML("beforeend", '<p class="hint">Check your internet connection and try again.</p>'); await sleep(4000); continue; }
    await sleep(1000);
  }
}

if (!localStorage.getItem(WELCOME_KEY)) showWelcome();
setTimeout(checkUpdate, 4000);
setTimeout(checkAI, 2500);

// "Check now" in Settings found a newer version: show the notice even if it was skipped before.
if (new URLSearchParams(location.search).has("update")) {
  history.replaceState(null, "", location.pathname);
  checkUpdate(true);
}
