// Two small helpers: "Report a problem" (shown in full, sent by nobody but you) and
// remembering the words you correct.
"use strict";

// ---------- report a problem ----------
async function openProblem() {
  let p;
  try { p = await api("/api/problem"); } catch (e) { toast(e.message, 4000); return; }
  const o = openOverlay(`<div class="panel problem" role="dialog" aria-label="Report a problem">
    <h3><span>Report a problem</span><button class="icon-btn" data-close aria-label="Close">${ic("x")}</button></h3>
    <label for="probWhat">What happened, and what did you expect?</label>
    <textarea id="probWhat" rows="3" placeholder="I held Ctrl+Alt in Word, spoke, and nothing was typed."></textarea>
    <label for="probInfo">Details that help fix it. You can change or delete anything here.</label>
    <textarea id="probInfo" rows="9" spellcheck="false"></textarea>
    <p class="private">${ic("lock-simple")} Nothing is sent from here. These details hold no recordings or transcripts. They are shared only if you paste them somewhere, and GitHub reports are public.</p>
    <p class="hint">Copy the report, open GitHub, and paste it there. GitHub needs a free account.</p>
    <div class="consent-actions">
      <button class="btn" data-copy>Copy report</button>
      <a class="btn primary" data-go href="${esc(p.url)}" target="_blank" rel="noopener">Copy and open GitHub</a>
    </div>
  </div>`, true);
  $("#probInfo", o).value = p.report;
  const text = () => `**What happened**\n${$("#probWhat", o).value.trim() || "(describe it here)"}\n\n**Details**\n\`\`\`\n${$("#probInfo", o).value.trim()}\n\`\`\`\n`;
  const copy = async () => {
    try { await navigator.clipboard.writeText(text()); toast("Report copied"); }
    catch { $("#probInfo", o).select(); toast("Press Ctrl+C to copy the details", 4000); }
  };
  $("[data-copy]", o).onclick = copy;
  $("[data-go]", o).addEventListener("click", copy);
  $("#probWhat", o).focus();
}
window.openProblem = openProblem;
if (new URLSearchParams(location.search).has("report")) {
  history.replaceState(null, "", location.pathname);
  setTimeout(openProblem, 400);
}

// ---------- learn from corrections ----------
const learnNo = () => { try { return JSON.parse(localStorage.getItem("ju_learn_no") || "[]"); } catch { return []; } };

function offerLearn(items) {
  const no = learnNo();
  const queue = items.filter((i) => !no.includes(i.heard + "|" + i.wanted));
  document.querySelector(".notice.learn")?.remove();
  const next = () => {
    const it = queue.shift();
    if (!it) return;
    const bar = document.createElement("div");
    bar.className = "notice learn";
    bar.setAttribute("role", "status");
    bar.innerHTML = `<span>Saved. Always write <b>${esc(it.wanted)}</b> when Ju hears “${esc(it.heard)}”?</span>
      <button class="btn primary" data-yes>Remember</button><button class="btn" data-no>No</button>`;
    document.body.append(bar);
    const post = (forget) => api("/api/learn", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...it, forget }) });
    $("[data-yes]", bar).onclick = async () => {
      try { await post(false); } catch (e) { toast(e.message); return; }
      bar.innerHTML = `<span>Ju will write <b>${esc(it.wanted)}</b> from now on. It's in Settings, My words.</span><button class="btn" data-undo>Undo</button>`;
      const t = setTimeout(() => { bar.remove(); next(); }, 5000);
      $("[data-undo]", bar).onclick = async () => { clearTimeout(t); await post(true).catch(() => {}); bar.remove(); next(); };
    };
    $("[data-no]", bar).onclick = () => {
      localStorage.setItem("ju_learn_no", JSON.stringify([...learnNo(), it.heard + "|" + it.wanted].slice(-200)));
      bar.remove(); next();
    };
  };
  if (queue.length) next(); else toast("Saved");
}
window.offerLearn = offerLearn;
