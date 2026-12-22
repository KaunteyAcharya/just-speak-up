// The language button at the top: pick what you speak, English or one of 25 European languages.
// Each is a speech model on this computer; the European one is downloaded only after "yes".
"use strict";

const LANG_SHORT = { en: "English", eu: "European", other: "Custom" };
const langBtn = $("#langBtn");

function showLanguage(s) {
  if (!langBtn) return;
  const p = s.progress;
  langBtn.querySelector("span").textContent = s.busy
    ? (p ? `Getting ${Math.min(99, Math.round(100 * p.done_mb / p.total_mb))}%` : "Switching…")
    : LANG_SHORT[s.current] || "Language";
  langBtn.title = "Language you speak: " + (s.options.find((o) => o.id === s.current)?.name || "set in config.toml");
}

let langPolling = false;
async function watchLanguage(announce = true) {
  if (langPolling) return;
  langPolling = true;
  for (;;) {
    let s;
    try { s = await api("/api/language"); } catch { await new Promise((r) => setTimeout(r, 3000)); continue; }
    showLanguage(s);
    if (!s.busy && s.current) {
      langPolling = false;
      if (s.error) toast("Couldn't switch language: " + s.error, 6000);
      else if (announce) toast(s.current === "eu" ? "Ready. Speak any of the 25 languages; Ju works out which." : "Ready for English.");
      pollStatus();
      return;
    }
    if (!s.busy && s.current === null && (await api("/api/status").catch(() => ({}))).state === "error") { langPolling = false; return; }
    await new Promise((r) => setTimeout(r, 1000));
  }
}

async function chooseLanguage(o) {
  closeOverlay();
  if (!o.ready && !(await window.askConsent("european"))) return;
  try {
    showLanguage(await api("/api/language", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ language: o.id, download: !o.ready }) }));
    watchLanguage();
  } catch (e) { toast(e.message, 4000); }
}

async function openLanguage() {
  let s;
  try { s = await api("/api/language"); } catch (e) { toast(e.message); return; }
  if (s.busy) { toast("Still getting the new language ready. You can keep using the current one."); watchLanguage(); return; }
  const o = openOverlay(`<div class="panel lang" role="dialog" aria-label="Language you speak">
    <h3><span>What language do you speak?</span><button class="icon-btn" data-close aria-label="Close">${ic("x")}</button></h3>
    <div class="lang-list">${s.options.map((x) => `<button class="lang-opt" data-lang="${x.id}" aria-pressed="${x.id === s.current}">
      <b>${esc(x.name)}</b>${x.id === s.current ? `<i class="lang-on">${ic("check")} In use</i>` : x.ready ? "" : `<i>${x.size_mb} MB download</i>`}
      <span>${esc(x.detail)}</span></button>`).join("")}</div>
    <p class="hint">With European languages you don't choose which one: Ju works it out as you speak. Voice commands like "new line" and Ju's own voice stay in English.</p>
  </div>`, true);
  o.querySelectorAll("[data-lang]").forEach((b) => {
    b.onclick = () => (b.dataset.lang === s.current ? closeOverlay() : chooseLanguage(s.options.find((x) => x.id === b.dataset.lang)));
  });
}

langBtn?.addEventListener("click", openLanguage);
watchLanguage(false);
