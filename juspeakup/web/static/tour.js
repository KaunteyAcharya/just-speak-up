// First-run tour: five short tips, each pointing at the part of the page it is about.
// Shown once, after the welcome screen; replay any time from the ? panel.
"use strict";

const TOUR_KEY = "ju_tour_done";
const TOUR_STEPS = [
  { el: null, title: "Ju lives at the edge of your screen",
    text: "Hold <kbd>Ctrl</kbd>+<kbd>Alt</kbd> in any app and speak. Let go, and Ju types what you said where your cursor is. Nothing leaves this computer." },
  { el: null, title: "Two modes: Typing and Talk",
    text: "<b style='color:#1f9d55'>Typing</b> types what you say. <b style='color:#7c5cff'>Talk</b> answers your questions out loud. <b>Double-click</b> the floating Ju to switch; hover over it to see which mode it's in." },
  { el: "#recBtn", title: "Record longer things here",
    text: "Tap Ju to record a meeting, a voice note or an idea. Or drop audio files in the box below." },
  { el: "#askQ", title: "Ask about anything you said",
    text: "“What did I decide about the launch?” Ju finds it in your recordings and answers with the sources." },
  { el: "#q", title: "Or search word for word",
    text: "Search finds the exact moment. Click a result to jump straight to that spot in the recording." },
  { el: "#lookBtn", title: "Make Ju yours",
    text: "Pick Ju's personality (it recolours the whole app), the font, and light or dark." },
];

function startTour(i = 0) {
  document.querySelector(".ju-tour")?.remove();
  document.querySelector(".tour-hole")?.remove();
  if (i >= TOUR_STEPS.length) { localStorage.setItem(TOUR_KEY, "1"); return; }
  const step = TOUR_STEPS[i];
  const target = step.el && document.querySelector(step.el);
  const hole = document.createElement("div");
  hole.className = "tour-hole" + (target ? "" : " none");
  const card = document.createElement("div");
  card.className = "ju-tour";
  card.setAttribute("role", "dialog");
  card.innerHTML = `<div class="tour-step">${i + 1} / ${TOUR_STEPS.length}</div>
    <h3>${step.title}</h3><p>${step.text}</p>
    <div class="tour-actions"><button class="btn" data-skip>Skip tour</button>
      <span>${i ? '<button class="btn" data-back>Back</button>' : ""}
      <button class="btn primary" data-next>${i + 1 === TOUR_STEPS.length ? "Done" : "Next"}</button></span></div>`;
  document.body.append(hole, card);
  if (target) {
    target.scrollIntoView({ block: "nearest" });
    const r = target.getBoundingClientRect(), pad = 8;
    Object.assign(hole.style, { left: r.left - pad + "px", top: r.top - pad + "px", width: r.width + pad * 2 + "px", height: r.height + pad * 2 + "px" });
    const below = r.bottom + 220 < innerHeight;
    const left = Math.min(Math.max(12, r.left), innerWidth - 372);
    Object.assign(card.style, { left: left + "px", top: (below ? r.bottom + 16 : Math.max(12, r.top - card.offsetHeight - 16)) + "px" });
  } else {
    card.classList.add("center");
  }
  card.querySelector("[data-next]").onclick = () => startTour(i + 1);
  card.querySelector("[data-back]")?.addEventListener("click", () => startTour(i - 1));
  card.querySelector("[data-skip]").onclick = () => startTour(TOUR_STEPS.length);
  card.querySelector("[data-next]").focus();
}
window.startTour = startTour;

document.addEventListener("keydown", (e) => {
  if (!document.querySelector(".ju-tour")) return;
  if (e.key === "Escape") startTour(TOUR_STEPS.length);
  if (e.key === "ArrowRight") document.querySelector(".ju-tour [data-next]")?.click();
  if (e.key === "ArrowLeft") document.querySelector(".ju-tour [data-back]")?.click();
});

// after the welcome screen (or straight away if it was already seen)
function maybeTour() {
  if (localStorage.getItem(TOUR_KEY)) return;
  if (!localStorage.getItem("ju_welcomed") || document.querySelector(".overlay")) { setTimeout(maybeTour, 800); return; }
  setTimeout(() => startTour(0), 400);
}
maybeTour();
