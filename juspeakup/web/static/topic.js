// Topic pages: everything said about one topic or project, pulled from scattered recordings,
// as one list, one summary and one file.
"use strict";

const WHY = { tag: "tagged", words: "mentions it", meaning: "similar meaning" };

async function openTopicPage(query) {
  query = (query || "").trim();
  if (!query) return;
  window.setPage?.("recs");
  const view = $("#detail");
  document.body.classList.add("show-detail");
  view.innerHTML = `<div class="topic-page"><div class="chat-head"><button class="back icon-btn" aria-label="Back">${ic("arrow-left")}</button>
    <h3>${esc(query)}</h3></div><p class="hint">Pulling everything about it from your recordings…</p></div>`;
  $(".back", view).onclick = () => openTopics();
  let d;
  try { d = await api(`/api/collect?q=${encodeURIComponent(query)}`); } catch (e) { toast(e.message); return; }
  const items = d.items;
  const picked = new Set(items.map((x) => x.id));
  const span = items.length ? `${short(items[0].created)} to ${short(items[items.length - 1].created)}` : "";
  view.innerHTML = `<div class="topic-page">
    <div class="chat-head"><button class="back icon-btn" aria-label="Back">${ic("arrow-left")}</button><h3>${esc(query)}</h3></div>
    <p class="topic-meta">${items.length ? `<b>${items.length}</b> recording${items.length === 1 ? "" : "s"}, ${d.minutes} min in all, from ${span}` : "Nothing found yet."}
      ${d.by_meaning ? "" : `<br><span class="hint">AI is off, so this matched by tags and exact words only. Turn on AI to also find recordings that say it differently.</span>`}</p>
    ${items.length ? `<div class="topic-actions">
      <button class="btn primary" id="tSum">${ic("sparkle")} Summarize everything</button>
      <button class="btn" id="tFile">${ic("copy")} Save as one file</button>
      <span class="hint" id="tPicked"></span></div>
    <div class="summary topic-sum" id="tSumBox" hidden></div>
    <p class="hint">Untick anything that isn't really about it.</p>
    <ul class="topic-items">${items.map((x) => `<li data-id="${esc(x.id)}">
      <label class="tick"><input type="checkbox" checked></label>
      <div><div class="ti-head"><b>${esc(new Date(x.created).toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" }))}</b>
        <span>${new Date(x.created).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}</span>
        ${x.why.map((w) => `<span class="why ${w}">${WHY[w]}</span>`).join("")}
        <button class="mini open">Open</button></div>
      <p class="ti-text">${esc(x.text)}</p></div></li>`).join("")}</ul>` : `<p class="hint">Try another word, or pick a topic from Topics and groups.</p>`}
  </div>`;
  $(".back", view).onclick = () => openTopics();
  if (!items.length) return;
  const showPicked = () => { $("#tPicked").textContent = picked.size === items.length ? "" : `${picked.size} of ${items.length} included`; };
  view.querySelectorAll(".topic-items li").forEach((li) => {
    const id = li.dataset.id;
    $("input", li).onchange = (e) => { e.target.checked ? picked.add(id) : picked.delete(id); li.classList.toggle("off", !e.target.checked); showPicked(); };
    $(".open", li).onclick = () => openEntry(id);
    $(".ti-text", li).onclick = (e) => e.currentTarget.classList.toggle("full");
  });
  let summary = "";
  $("#tSum").onclick = async () => {
    if (window.needAI && !(await window.needAI())) return;
    if (!picked.size) return toast("Tick at least one recording");
    const b = $("#tSum"); b.disabled = true; b.innerHTML = `${ic("sparkle")} Reading ${picked.size} recording${picked.size === 1 ? "" : "s"}… about ${Math.max(1, Math.round(picked.size / 4))} min`;
    try {
      const r = await api("/api/collect/summarize", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ q: query, ids: [...picked] }) });
      summary = r.summary;
      const box = $("#tSumBox"); box.innerHTML = md(summary); box.hidden = false;
      b.innerHTML = `${ic("sparkle")} Summarize again`;
    } catch (e) { toast(e.message); b.innerHTML = `${ic("sparkle")} Summarize everything`; }
    b.disabled = false;
  };
  $("#tFile").onclick = async () => {
    const r = await api("/api/collect/export", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ q: query, ids: [...picked], summary }) });
    const a = document.createElement("a");
    a.href = "data:text/markdown;charset=utf-8," + encodeURIComponent(r.markdown);
    a.download = `${query.replace(/[^\w\- ]+/g, "").trim() || "topic"}.md`;
    a.click();
    toast(`Saved. Also kept in your vault's Topics folder${summary ? "" : " (summarize first to include a summary)"}`, 6000);
  };
}
window.openTopicPage = openTopicPage;
