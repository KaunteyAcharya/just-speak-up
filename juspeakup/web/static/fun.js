// Appearance panel, keyboard shortcuts and Ju's tips. Loaded after app.js.
"use strict";

// ---------- appearance ----------
// Ju's personalities: each one colours Ju, the floating Ju and the whole interface.
const COLORS = [["volt", "#c6f432", "Volt", "quick, energetic"], ["ember", "#ffb03a", "Ember", "warm, cosy"],
  ["tide", "#3ee6d4", "Tide", "calm, focused"], ["bloom", "#ff6fae", "Bloom", "cheerful, playful"],
  ["nova", "#a98bff", "Nova", "dreamy, curious"], ["flare", "#ff6b4a", "Flare", "bold, loud"]];
const FONTS = [["grotesk", "Clean", "DM Sans, Segoe UI, system-ui"], ["mono", "Code", "Cascadia Code, Consolas, monospace"],
  ["tech", "Tech", "Bahnschrift, DIN Alternate, sans-serif"], ["serif", "Editorial", "Georgia, Cambria, serif"],
  ["rounded", "Friendly", "Fredoka, Nunito, sans-serif"]];

function openOverlay(html, center = false) {
  closeOverlay();
  const o = document.createElement("div");
  o.className = "overlay" + (center ? " center" : "");
  o.innerHTML = html;
  o.onclick = (e) => { if (e.target === o) closeOverlay(); };
  document.body.append(o);
  juMount(o);
  $("[data-close]", o)?.addEventListener("click", closeOverlay);
  ($("button", o) || o).focus?.();
  return o;
}
function closeOverlay() { document.querySelector(".overlay")?.remove(); }

function openAppearance() {
  const p = juPrefs();
  const sw = (on, label) => `<button class="switch" role="switch" aria-checked="${on}" aria-label="${label}"></button>`;
  const o = openOverlay(`<div class="panel" role="dialog" aria-label="Appearance">
    <h3><span style="display:flex;gap:10px;align-items:center"><span data-ju></span>Make Ju yours</span><button class="icon-btn" data-close aria-label="Close">${ic("x")}</button></h3>
    <div class="row col"><span>Ju's personality</span><div class="personas">${COLORS.map(([n, c, name, vibe]) =>
      `<button class="persona swatch${document.documentElement.dataset.juColor === n ? " on" : ""}" data-color="${n}"><i style="background:${c}"></i><span><b>${name}</b><small>${vibe}</small></span></button>`).join("")}</div></div>
    <div class="row col"><span>Font</span><div class="fonts">${FONTS.map(([n, name, fam]) =>
      `<button data-font="${n}" class="${(p.font || "grotesk") === n ? "on" : ""}" style="font-family:${fam}">${name}</button>`).join("")}</div></div>
    <div class="row"><span>Theme</span><div class="seg">${["auto", "light", "dark"].map((t) =>
      `<button data-theme="${t}" class="${p.theme === t ? "on" : ""}">${t[0].toUpperCase() + t.slice(1)}</button>`).join("")}</div></div>
    <div class="row"><span>Bigger text</span>${sw(p.big, "Bigger text")}</div>
    <div class="row"><span>High contrast</span>${sw(p.contrast, "High contrast")}</div>
    <div class="row"><span>Sounds</span>${sw(p.sound, "Sounds")}</div>
  </div>`);
  o.querySelectorAll(".swatch").forEach((b) => b.onclick = () => {
    juSetPref("color", b.dataset.color);
    o.querySelectorAll(".swatch").forEach((x) => x.classList.toggle("on", x === b));
    juReact("happy");
    // the floating Ju takes the same personality
    fetch("/api/settings/app", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ju_color: b.dataset.color }) }).catch(() => {});
  });
  o.querySelectorAll(".fonts button").forEach((b) => b.onclick = () => {
    juSetPref("font", b.dataset.font);
    o.querySelectorAll(".fonts button").forEach((x) => x.classList.toggle("on", x === b));
  });
  o.querySelectorAll(".seg button").forEach((b) => b.onclick = () => {
    juSetPref("theme", b.dataset.theme);
    o.querySelectorAll(".seg button").forEach((x) => x.classList.toggle("on", x === b));
  });
  const keys = ["big", "contrast", "sound"];
  o.querySelectorAll(".switch").forEach((b, i) => b.onclick = () => {
    const on = b.getAttribute("aria-checked") !== "true";
    b.setAttribute("aria-checked", String(on));
    juSetPref(keys[i], on);
    if (keys[i] === "sound" && on) juSound("pop");
  });
}

// ---------- keyboard shortcuts ----------
const SHORTCUTS = [
  ["/", "Search"], ["A", "Ask Ju a question"],
  ["J / K", "Next / previous recording"], ["P", "Pin or unpin the open recording"],
  ["Esc", "Back / close"], ["T", "Appearance (Ju's personality, font, theme)"], ["?", "This help"],
];
function openHelp() {
  openOverlay(`<div class="panel help" role="dialog" aria-label="Keyboard shortcuts">
    <h3><span style="display:flex;gap:10px;align-items:center"><span data-ju></span>Keyboard shortcuts</span><button class="icon-btn" data-close aria-label="Close">${ic("x")}</button></h3>
    <p><button class="btn" id="replayTour">Show the tour again</button></p>
    <p class="hint">These work only on this page, and never while you are typing in a box. To dictate anywhere on the computer, hold <kbd>Ctrl</kbd>+<kbd>Alt</kbd>.</p>
    <dl>${SHORTCUTS.map(([k, v]) => `<dt>${k.split(" / ").map((x) => `<kbd>${x}</kbd>`).join(" / ")}</dt><dd>${v}</dd>`).join("")}</dl>
  </div>`, true);
  $("#replayTour")?.addEventListener("click", () => { closeOverlay(); window.startTour?.(0); });
}

function moveSelection(step) {
  const items = [...document.querySelectorAll("#list li[data-id]")];
  if (!items.length) return;
  const cur = items.findIndex((li) => li.classList.contains("sel"));
  const next = items[Math.max(0, Math.min(items.length - 1, cur < 0 ? 0 : cur + step))];
  next.focus();
  next.click();
  next.scrollIntoView({ block: "nearest" });
}

document.addEventListener("keydown", (e) => {
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  const typing = e.target.closest?.("input, textarea, [contenteditable], select");
  if (e.key === "Escape") {
    if (document.querySelector(".overlay")) { closeOverlay(); return; }
    if (typing) { e.target.blur(); return; }
    if (document.body.classList.contains("selecting")) { $("#selDone")?.click(); return; }
    if (document.body.classList.contains("show-detail") && innerWidth <= 800) { document.body.classList.remove("show-detail"); return; }
    document.body.classList.remove("show-detail");
    if (!document.body.classList.contains("page-home")) window.setPage?.("home");
    return;
  }
  if (typing) return;
  const k = e.key.toLowerCase();
  if (e.key === "?") { e.preventDefault(); openHelp(); }
  else if (k === "/") { e.preventDefault(); $("#q").focus(); }
  else if (k === "a") { e.preventDefault(); $("#askQ").focus(); }
  else if (k === "j") { e.preventDefault(); moveSelection(1); }
  else if (k === "k") { e.preventDefault(); moveSelection(-1); }
  else if (k === "p") { $("#detail .pin")?.click(); }
  else if (k === "t") { openAppearance(); }
});

// ---------- Ju's greeting and tips ----------
const TIPS = [
  "Try asking me: <b>what did I promise last week?</b>",
  "Start a recording with <b>“this is for the FFP project”</b> and I'll file it for you.",
  "Hold <kbd>Ctrl</kbd>+<kbd>Alt</kbd> anywhere on this computer to dictate into any app.",
  "Say <b>“comma”</b>, <b>“new line”</b> or <b>“make it a bullet list”</b> while dictating.",
  "Select text, hold the keys and say <b>“make this shorter”</b>. I'll rewrite it.",
  "Drag a recording onto <b>Pinned</b> to keep it at the top.",
  "Press <kbd>?</kbd> to see all keyboard shortcuts.",
  "Press <kbd>T</kbd> to give me a new colour. " + emo("artist_palette"),
  "Open <b>Phone</b> to use me from your phone on the same Wi-Fi.",
  "Long meeting? Open it and press <b>Summarize</b> for key points and to-dos.",
  "Nothing you say leaves this computer. Not even to me in the cloud. There is no cloud. " + emo("relieved_face"),
];
function greeting() {
  const h = new Date().getHours();
  if (juNight()) return "It's late… I'm a bit sleepy, but I'm still listening. " + emo("sleeping_face");
  return h < 12 ? "Good morning! " + emo("sun") : h < 17 ? "Good afternoon!" : "Good evening! " + emo("crescent_moon");
}
let tipIdx = Math.floor(Math.random() * TIPS.length);
function showTip() {
  const empty = document.querySelector("#detail .empty");
  if (!empty) return;
  let box = $(".ju-says", empty);
  if (!box) { box = document.createElement("div"); box.className = "ju-says"; empty.append(box); }
  box.innerHTML = TIPS[tipIdx++ % TIPS.length];
  box.style.animation = "none"; void box.offsetWidth; box.style.animation = "";
}
function setupEmpty() {
  const empty = document.querySelector("#detail .empty");
  if (!empty) return;
  $("h3", empty).textContent = "Hi, I'm Ju!";
  $("p", empty).innerHTML = greeting() + " Tap me to record, drop a file, or pick something from your history.";
  showTip();
  const ju = $(".ju", empty) || $("[data-ju]", empty);
  if (ju) { ju.style.cursor = "pointer"; ju.title = "Poke Ju"; ju.onclick = () => { juReact("happy"); juSound("pop"); showTip(); }; }
}
setInterval(showTip, 9000);

// ---------- header buttons ----------
document.addEventListener("DOMContentLoaded", () => {
  setupEmpty();
  $("#lookBtn")?.addEventListener("click", openAppearance);
  $("#helpBtn")?.addEventListener("click", openHelp);
});
