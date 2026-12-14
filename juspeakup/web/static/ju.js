// Ju, the JuSpeakUp mascot: a soft blob that blinks, bobs, and talks with your voice.
// Usage: <span data-ju></span> gets an <svg class="ju">; set CSS var --lv (0..1) to open its mouth.
// Also shared by every page: saved look preferences, Ju's reactions and soft sound cues.
"use strict";

// ---------- preferences (colour, theme, text size, contrast, sounds) ----------
const JU_PREFS_KEY = "ju_prefs";
const JU_DEFAULTS = { color: "volt", font: "grotesk", theme: "dark", big: false, contrast: false, sound: true };
function juPrefs() {
  try { return { ...JU_DEFAULTS, ...JSON.parse(localStorage.getItem(JU_PREFS_KEY) || "{}") }; }
  catch { return { ...JU_DEFAULTS }; }
}
function juApplyPrefs(p = juPrefs()) {
  const h = document.documentElement;
  const OLD = { coral: "flare", mint: "tide", lavender: "nova", sunny: "ember", sky: "tide" };
  h.dataset.juColor = OLD[p.color] || p.color;
  h.dataset.font = p.font || "grotesk";
  if (p.theme === "auto") delete h.dataset.theme; else h.dataset.theme = p.theme;
  h.classList.toggle("big-text", !!p.big);
  h.classList.toggle("high-contrast", !!p.contrast);
}
function juSetPref(k, v) {
  const p = { ...juPrefs(), [k]: v };
  localStorage.setItem(JU_PREFS_KEY, JSON.stringify(p));
  juApplyPrefs(p);
  return p;
}
juApplyPrefs();  // runs before the page paints, so there is no flash of the wrong colours

// ---------- the mascot ----------
function juSVG() {
  return `<svg class="ju" viewBox="0 0 120 120" aria-hidden="true">
  <g class="ju-party"><circle cx="12" cy="20" r="4" fill="#ffc145"/><circle cx="108" cy="16" r="4" fill="#7c5cff"/>
    <rect x="100" y="44" width="7" height="7" rx="1.5" fill="#4fd1a5" transform="rotate(20 103 47)"/>
    <rect x="6" y="50" width="7" height="7" rx="1.5" fill="#ff6a88" transform="rotate(-15 9 53)"/>
    <circle cx="28" cy="6" r="3" fill="#4fd1a5"/><circle cx="92" cy="4" r="3" fill="#ff6a88"/></g>
  <g class="ju-bob">
    <path class="leaf-stem" d="M62 14c4-9 13-11 17-7-6 1-10 4-12 10" fill="none" stroke="#5bc58a" stroke-width="5" stroke-linecap="round"/>
    <ellipse class="leaf" cx="74" cy="9" rx="7" ry="4" fill="#5bc58a" transform="rotate(-25 74 9)"/>
    <path class="ju-body" d="M60 14C93 14 112 36 112 66 112 96 90 114 60 114 30 114 8 96 8 66 8 36 27 14 60 14Z"/>
    <ellipse cx="40" cy="36" rx="14" ry="8" fill="#fff" opacity=".35" transform="rotate(-28 40 36)"/>
    <ellipse class="cheek" cx="30" cy="80" rx="8" ry="5" fill="#ff8fb1"/>
    <ellipse class="cheek" cx="90" cy="80" rx="8" ry="5" fill="#ff8fb1"/>
    <g class="pupils">
      <g class="eye l"><ellipse cx="43" cy="64" rx="7.5" ry="9.5" fill="#2a1638"/><circle cx="45.5" cy="60" r="2.8" fill="#fff"/></g>
      <g class="eye r"><ellipse cx="77" cy="64" rx="7.5" ry="9.5" fill="#2a1638"/><circle cx="79.5" cy="60" r="2.8" fill="#fff"/></g>
    </g>
    <g class="eyes-happy" fill="none" stroke="#2a1638" stroke-width="4" stroke-linecap="round">
      <path d="M36 66q7-9 14 0"/><path d="M70 66q7-9 14 0"/></g>
    <g class="eyes-sleep" fill="none" stroke="#2a1638" stroke-width="4" stroke-linecap="round">
      <path d="M36 63q7 7 14 0"/><path d="M70 63q7 7 14 0"/></g>
    <g class="eyes-confused" fill="none" stroke="#2a1638" stroke-width="4" stroke-linecap="round">
      <path d="M37 58l12 10M49 58l-12 10"/><ellipse cx="77" cy="64" rx="6" ry="8" fill="#2a1638" stroke="none"/></g>
    <path class="ju-smile" d="M51 81q9 9 18 0" fill="none" stroke="#6b1838" stroke-width="4" stroke-linecap="round"/>
    <path class="ju-wobble" d="M48 86q4-4 8 0t8 0t8 0" fill="none" stroke="#6b1838" stroke-width="3.5" stroke-linecap="round"/>
    <ellipse class="ju-mouth" cx="60" cy="84" rx="8" ry="4.5" fill="#6b1838"/>
    <path class="ju-drop" d="M100 40q5 8 0 11-5-3 0-11Z" fill="#7cc8ff"/>
  </g>
  <g class="ju-zzz" fill="currentColor" font-family="Fredoka, sans-serif" font-weight="700">
    <text x="94" y="34" font-size="14">z</text><text x="104" y="20" font-size="11">z</text></g>
  <text class="ju-q" x="98" y="30" font-size="26" font-family="Fredoka, sans-serif" font-weight="700" fill="currentColor">?</text>
</svg>`;
}
function juMount(root = document) {
  root.querySelectorAll("[data-ju]:not([data-ju-done])").forEach((el) => {
    el.innerHTML = juSVG();
    el.dataset.juDone = "1";
  });
}

// ---------- reactions: happy hop, confused, party, sleepy ----------
function juReact(kind, ms = 1600, root = document) {
  root.querySelectorAll(".ju").forEach((svg) => {
    svg.classList.remove("react-happy", "react-confused", "react-party");
    void svg.getBoundingClientRect();  // restart the animation
    svg.classList.add("react-" + kind);
    clearTimeout(svg._juT);
    svg._juT = setTimeout(() => svg.classList.remove("react-" + kind), ms);
  });
}
function juNight(d = new Date()) {
  const h = d.getHours();
  return h >= 23 || h < 6;
}
function juUpdateSleep() {
  document.documentElement.classList.toggle("ju-night", juNight());
}

// ---------- sound cues (made on the fly, no audio files) ----------
let juAudio = null;
function juSound(kind) {
  if (!juPrefs().sound) return;
  try {
    juAudio = juAudio || new (window.AudioContext || window.webkitAudioContext)();
    const notes = { start: [520, 780], stop: [700, 460], done: [660, 880, 1100], error: [300, 220], pop: [900] }[kind] || [600];
    const t0 = juAudio.currentTime + 0.01;
    notes.forEach((f, i) => {
      const o = juAudio.createOscillator(), g = juAudio.createGain();
      o.type = "sine";
      o.frequency.setValueAtTime(f, t0 + i * 0.08);
      g.gain.setValueAtTime(0.0001, t0 + i * 0.08);
      g.gain.exponentialRampToValueAtTime(0.12, t0 + i * 0.08 + 0.015);
      g.gain.exponentialRampToValueAtTime(0.0001, t0 + i * 0.08 + 0.16);
      o.connect(g).connect(juAudio.destination);
      o.start(t0 + i * 0.08);
      o.stop(t0 + i * 0.08 + 0.18);
    });
  } catch { /* sound is optional */ }
}

document.addEventListener("DOMContentLoaded", () => {
  juMount();
  juUpdateSleep();
  setInterval(juUpdateSleep, 60000);
});
