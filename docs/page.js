// Hold Ju: the words you would say appear; let go: what JuSpeakUp would type. Nothing is recorded.
"use strict";
const $ = (id) => document.getElementById(id);
const EXAMPLES = [  // real output of the app's clean-up
  ["Milk, eggs, bread, and coffee, make it a bullet list", "- Milk\n- Eggs\n- Bread\n- Coffee"],
  ["Is the demo at three question mark", "Is the demo at three?"],
  ["Book the room, send the agenda, and invite Priya, numbered list", "1. Book the room\n2. Send the agenda\n3. Invite Priya"],
  ["Um, tell Priya the draft looks great, we ship on Friday", "Tell Priya the draft looks great, we ship on Friday."],
];
const hold = $("hold"), heard = $("heard"), typed = $("typed");
let i = 0, timer = null, shown = 0;

function down() {
  if (timer) return;
  const words = EXAMPLES[i][0].split(" ");
  shown = 0;
  hold.classList.add("on");
  typed.textContent = "";
  heard.textContent = "Listening…";
  timer = setInterval(() => {
    hold.style.setProperty("--lv", (0.3 + Math.random() * 0.9).toFixed(2));
    if (shown < words.length * 2 && ++shown % 2 === 0) heard.textContent = "“" + words.slice(0, shown / 2).join(" ") + "”";
    else if (shown >= words.length * 2) heard.textContent = "“" + EXAMPLES[i][0] + "” Now let go.";
  }, 110);
}
function up() {
  if (!timer) return;
  clearInterval(timer);
  timer = null;
  hold.classList.remove("on");
  heard.textContent = "“" + EXAMPLES[i][0] + "”";
  const text = EXAMPLES[i][1];
  i = (i + 1) % EXAMPLES.length;
  setTimeout(() => { if (!timer) typed.textContent = text; }, 350);
}
hold.addEventListener("pointerdown", (e) => { if (e.button) return; hold.setPointerCapture(e.pointerId); down(); });
["pointerup", "pointercancel", "lostpointercapture", "blur"].forEach((n) => hold.addEventListener(n, up));
hold.addEventListener("contextmenu", (e) => e.preventDefault());
hold.addEventListener("keydown", (e) => { if (e.key === " " || e.key === "Enter") { e.preventDefault(); down(); } });
hold.addEventListener("keyup", (e) => { if (e.key === " " || e.key === "Enter") { e.preventDefault(); up(); } });
hold.addEventListener("click", (e) => { if (e.detail === 0 && !timer) { down(); setTimeout(up, 1500); } });  // screen readers

document.querySelectorAll("[data-c]").forEach((b) => b.addEventListener("click", () => {
  document.documentElement.dataset.ju = b.dataset.c;
  document.querySelectorAll("[data-c]").forEach((x) => x.setAttribute("aria-pressed", x === b));
  document.querySelector('meta[name="theme-color"]').content = getComputedStyle(document.documentElement).getPropertyValue("--ju").trim();
}));

// Copy buttons: copy the text of the element named in data-copy.
document.querySelectorAll("[data-copy]").forEach((b) => {
  b.addEventListener("click", async () => {
    const text = document.getElementById(b.dataset.copy).textContent.trim();
    try { await navigator.clipboard.writeText(text); b.textContent = "Copied"; }
    catch { getSelection().selectAllChildren(document.getElementById(b.dataset.copy)); b.textContent = "Press Ctrl+C"; }
    setTimeout(() => { b.textContent = "Copy"; }, 2000);
  });
});

// Silent clips: fetched and played only once they are on screen, paused when they leave it.
if ("IntersectionObserver" in window && !matchMedia("(prefers-reduced-motion: reduce)").matches) {
  const seen = new IntersectionObserver((items) => items.forEach(({ target: v, isIntersecting }) => {
    if (!isIntersecting) v.pause();
    else if (!v.ended) v.play().catch(() => {});
  }), { threshold: 0.6 });
  document.querySelectorAll(".clip video").forEach((v) => seen.observe(v));
}
