// Deleting with Undo, selecting many recordings, and the Clean up panel.
// Deletes go to a trash for a day (Undo restores them); pinned recordings are never touched by clean-ups.
"use strict";

const kb = (b) => (b < 1024 * 1024 ? `${Math.max(1, Math.round(b / 1024))} KB` : `${(b / 1024 / 1024).toFixed(1)} MB`);
const post = (url, body) => api(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

function undoToast(text, ids) {
  document.querySelector(".toast.undo")?.remove();
  const t = document.createElement("div");
  t.className = "toast undo";
  t.setAttribute("role", "status");
  t.innerHTML = `<span>${text}</span><button class="mini">Undo</button>`;
  document.body.append(t);
  const timer = setTimeout(() => t.remove(), 7000);
  t.querySelector("button").onclick = async () => {
    clearTimeout(timer);
    t.remove();
    await post("/api/entries/restore", { ids });
    toast(ids.length === 1 ? "Restored" : `Restored ${ids.length} recordings`);
    refresh();
  };
}
window.undoToast = undoToast;

// ---------- select many ----------
const picked = new Set();
function setSelecting(on) {
  document.body.classList.toggle("selecting", on);
  $("#selBar").hidden = !on;
  $("#selectBtn").textContent = on ? "Cancel" : "Select";
  if (!on) { picked.clear(); document.querySelectorAll("#list li.picked").forEach((li) => li.classList.remove("picked")); }
  updateSel();
}
function updateSel() {
  $("#selN").textContent = `${picked.size} selected`;
  $("#selDel").disabled = $("#selAudio").disabled = !picked.size;
}
$("#selectBtn").onclick = () => setSelecting(!document.body.classList.contains("selecting"));
$("#selDone").onclick = () => setSelecting(false);
$("#selAll").onclick = () => {
  document.querySelectorAll("#list li[data-id]").forEach((li) => { picked.add(li.dataset.id); li.classList.add("picked"); });
  updateSel();
};
$("#list").addEventListener("click", (e) => {
  if (!document.body.classList.contains("selecting")) return;
  const li = e.target.closest("li[data-id]");
  if (!li) return;
  e.stopPropagation(); e.preventDefault();
  if (picked.has(li.dataset.id)) { picked.delete(li.dataset.id); li.classList.remove("picked"); }
  else { picked.add(li.dataset.id); li.classList.add("picked"); }
  updateSel();
}, true);
$("#selDel").onclick = async () => {
  const r = await post("/api/entries/bulk", { rule: "selected", ids: [...picked], action: "delete" });
  setSelecting(false); refresh();
  undoToast(`Deleted ${r.count} recording${r.count === 1 ? "" : "s"} (${kb(r.bytes)} freed)` + (r.count < picked.size ? " · pinned ones kept" : ""), r.ids);
};
$("#selAudio").onclick = async () => {
  const dry = await post("/api/entries/bulk", { rule: "selected", ids: [...picked], action: "remove_audio", dry_run: true });
  if (!confirm(`Remove the audio from ${dry.count} recording${dry.count === 1 ? "" : "s"}? The text stays and stays searchable. Frees ${kb(dry.bytes)}. This can't be undone.`)) return;
  const r = await post("/api/entries/bulk", { rule: "selected", ids: [...picked], action: "remove_audio" });
  setSelecting(false); refresh();
  toast(`Audio removed from ${r.count} · ${kb(r.bytes)} freed`);
};

// ---------- clean up ----------
const RULES = [
  ["today", "delete", "Delete today's recordings", "Everything from today, voice typing included."],
  ["dictation_week", "delete", "Delete voice typing older than a week", "What you dictated into other apps is already there."],
  ["audio_month", "remove_audio", "Remove audio older than a month", "Keeps the text, so it stays searchable. Frees the most space."],
  ["all", "delete", "Delete everything", "Every recording in the vault."],
];
async function openCleanup() {
  const st = await api("/api/storage");
  const o = openOverlay(`<div class="panel cleanup" role="dialog" aria-label="Clean up">
    <h3><span>Clean up</span><button class="icon-btn" data-close aria-label="Close">${ic("x")}</button></h3>
    <p class="hint">${st.entries} recordings use <b>${kb(st.audio_bytes + st.text_bytes)}</b>: audio ${kb(st.audio_bytes)}, text ${kb(st.text_bytes)}.
      Audio is about 180 KB per minute; text is about 2 KB per recording. <b>Pinned recordings are always kept.</b></p>
    <div class="rules">${RULES.map(([rule, action, title, sub]) => `<div class="rule" data-rule="${rule}" data-action="${action}">
      <div><b>${title}</b><small>${sub}</small><small class="count">…</small></div>
      <button class="mini ${action === "delete" ? "danger" : ""}">${action === "delete" ? "Delete" : "Remove audio"}</button></div>`).join("")}</div>
    <p class="hint">Deleted recordings can be brought back with Undo, or from the vault's .trash folder for a day.</p>
  </div>`, true);
  for (const row of o.querySelectorAll(".rule")) {
    const { rule, action } = row.dataset;
    const dry = await post("/api/entries/bulk", { rule, action, dry_run: true });
    row.querySelector(".count").textContent = dry.count ? `${dry.count} recording${dry.count === 1 ? "" : "s"} · frees ${kb(dry.bytes)}` : "Nothing to clean";
    const btn = row.querySelector("button");
    btn.disabled = !dry.count;
    btn.onclick = async () => {
      if (rule === "all" && !confirm(`Delete all ${dry.count} recordings (pinned ones are kept)?`)) return;
      if (action === "remove_audio" && !confirm(`Remove the audio from ${dry.count} recordings? The text stays. This can't be undone.`)) return;
      const r = await post("/api/entries/bulk", { rule, action });
      closeOverlay(); refresh();
      if (action === "delete") undoToast(`Deleted ${r.count} recording${r.count === 1 ? "" : "s"} · ${kb(r.bytes)} freed`, r.ids);
      else toast(`Audio removed from ${r.count} · ${kb(r.bytes)} freed`);
    };
  }
}
$("#cleanBtn").onclick = openCleanup;
