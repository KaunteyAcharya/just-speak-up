// JuSpeakUp web UI. Plain JS, no build step. Talks only to this machine's /api.
"use strict";

const $ = (s, el = document) => el.querySelector(s);
const api = async (path, opts = {}) => {
  const r = await fetch(path, opts);
  if (!r.ok) {
    let msg = r.statusText;
    try { msg = (await r.json()).detail || msg; } catch {}
    throw new Error(msg);
  }
  return r.json();
};
const clock = (t) => {
  t = Math.max(0, Math.floor(t));
  const h = Math.floor(t / 3600), m = Math.floor((t % 3600) / 60), s = t % 60;
  const mm = String(m).padStart(2, "0"), ss = String(s).padStart(2, "0");
  return h ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
};
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const when = (iso) => new Date(iso).toLocaleString(undefined, { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const splitTags = (s) => s.split(",").map((t) => t.trim().replace(/^#/, "")).filter(Boolean);
function toast(msg, ms = 2600, icon = "") {
  const t = document.createElement("div");
  t.className = "toast"; t.innerHTML = icon; t.append(msg); t.setAttribute("role", "status");
  document.body.append(t);
  setTimeout(() => t.remove(), ms);
}

// ---------------- engine status ----------------
async function pollStatus() {
  const el = $("#status");
  try {
    const s = await api("/api/status");
    el.className = "pill " + (s.state === "ready" ? "ready" : s.state === "error" ? "error" : "");
    el.textContent = s.state === "ready" ? "Ready" : s.state === "error" ? "Speech model error" : "Getting ready…";
    el.title = s.state === "error" ? s.error : `Speech model: ${s.engine}\nVault: ${s.vault}`;
    el.onclick = s.state === "error" ? () => window.openProblem?.() : null;
    if (s.state === "loading") setTimeout(pollStatus, 1500);
  } catch { el.textContent = "offline"; setTimeout(pollStatus, 3000); }
}

// ---------------- list & search ----------------
const state = { q: "", tag: null, selected: null };
let searchTimer;

const PIN = "pinned";
const PIN_SVG = '<svg class="ico pin-ico" viewBox="0 0 24 24" aria-hidden="true" fill="currentColor"><path d="M15 3l6 6-3 1-3 3 1 5-2 2-4-4-5 5-1-1 5-5-4-4 2-2 5 1 3-3z"/></svg>';
const pinOrder = () => { try { return JSON.parse(localStorage.getItem("ju_pin_order") || "[]"); } catch { return []; } };
const savePinOrder = (ids) => localStorage.setItem("ju_pin_order", JSON.stringify(ids));
let dragId = null;

async function setTags(id, tags) {
  await api(`/api/entries/${encodeURIComponent(id)}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ tags }) });
}
async function addTag(id, tag, on = true) {
  const e = await api(`/api/entries/${encodeURIComponent(id)}`);
  const tags = new Set(e.tags || []);
  on ? tags.add(tag) : tags.delete(tag);
  await setTags(id, [...tags]);
}

function entryItem(r, i, mode) {
  const li = document.createElement("li");
  li.dataset.id = r.id;
  li.tabIndex = 0;
  li.setAttribute("role", "button");
  li.style.setProperty("--i", Math.min(i, 15));
  const pinned = (r.tags || []).includes(PIN);
  li.className = (r.id === state.selected ? "sel " : "") + (pinned ? "pinned" : "");
  const tags = (r.tags || []).filter((t) => !t.startsWith("topic") && t !== PIN).map(tagBadge).join(" ");
  const body = mode === "search"
    ? esc(r.snippet).replace(/\x02/g, "<mark>").replace(/\x03/g, "</mark>")
    : esc(r.title || r.preview || "(no speech)");
  const right = mode === "search" ? `@${clock(r.start)}` : clock(r.duration);
  li.innerHTML = `<div class="when"><span>${pinned ? PIN_SVG : ""}${!state.q && !pinned ? new Date(r.created).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }) : when(r.created)} ${tags}</span><span>${right}</span></div><div class="prev">${body}</div>`;
  li.onclick = () => openEntry(r.id, mode === "search" ? r.start : null);
  li.onkeydown = (e) => { if (e.key === "Enter") li.click(); };
  // drag: onto "Pinned" to pin, onto a collection chip to file it, within pins to reorder
  li.draggable = true;
  li.ondragstart = (e) => { dragId = r.id; li.classList.add("dragging"); e.dataTransfer.setData("text/plain", r.id); e.dataTransfer.effectAllowed = "move"; };
  li.ondragend = () => { dragId = null; li.classList.remove("dragging"); document.querySelectorAll(".drop-before,.drop-ok").forEach((x) => x.classList.remove("drop-before", "drop-ok")); };
  if (pinned) {
    li.ondragover = (e) => { if (dragId && dragId !== r.id) { e.preventDefault(); li.classList.add("drop-before"); } };
    li.ondragleave = () => li.classList.remove("drop-before");
    li.ondrop = async (e) => {
      e.preventDefault();
      const ids = [...document.querySelectorAll("#list li.pinned")].map((x) => x.dataset.id).filter((x) => x !== dragId);
      ids.splice(ids.indexOf(r.id), 0, dragId);
      if (!(await isPinned(dragId))) await addTag(dragId, PIN);
      savePinOrder(ids);
      loadList();
    };
  }
  return li;
}
async function isPinned(id) {
  return !!document.querySelector(`#list li.pinned[data-id="${CSS.escape(id)}"]`);
}

function juEmpty(html) {
  return `<li class="none"><span data-ju></span>${html}</li>`;
}

async function loadList() {
  const p = new URLSearchParams({ q: state.q, limit: "100" });
  if (state.tag) p.set("tag", state.tag);
  const browsing = !state.q && !state.tag;
  const [data, pins] = await Promise.all([
    api("/api/entries?" + p),
    browsing ? api("/api/entries?tag=" + PIN + "&limit=100") : Promise.resolve(null),
  ]);
  if (data.total != null) state.total = data.total;
  const ul = $("#list");
  ul.innerHTML = "";
  if (!data.results.length) {
    ul.innerHTML = state.q
      ? juEmpty(`<span>Hmm, I didn't hear you say “${esc(state.q)}”.</span><button class="btn" id="tryAsk">Ask me instead</button>`)
      : state.tag ? juEmpty("<span>Nothing with this label yet.</span>")
      : juEmpty("<span>Nothing here yet. Tap me up there and say something!</span>");
    juMount(ul);
    $("#tryAsk")?.addEventListener("click", () => { $("#askQ").value = state.q; $("#askForm").requestSubmit(); });
    return;
  }
  let i = 0;
  if (pins && pins.results.length) {
    const order = pinOrder();
    const rank = (id) => { const k = order.indexOf(id); return k < 0 ? 1e9 : k; };
    const sorted = [...pins.results].sort((a, b) => rank(a.id) - rank(b.id));
    ul.append(listHead("Pinned", true));
    for (const r of sorted) ul.append(entryItem(r, i++, "recent"));
    ul.append(listHead("Recent", false));
  } else if (browsing) {
    ul.append(listHead("Drag a recording here to pin it", true, true));
  }
  if (pins && pins.results.length) ul.lastChild?.remove();  // "Recent" is replaced by the day headings
  const pinnedIds = new Set((pins?.results || []).map((r) => r.id));
  const byDate = !state.q;  // a search is in best-match order; otherwise group by day
  let last = null;
  for (const r of data.results) {
    if (pinnedIds.has(r.id)) continue;
    if (byDate) {
      const b = dayBucket(r.created);
      if (b !== last) { ul.append(listHead(b, false)); last = b; }
    }
    ul.append(entryItem(r, i++, data.mode));
  }
  const c = $("#listCount");
  if (c) c.textContent = state.q || state.tag ? `${data.results.length} found` : (state.total ?? data.results.length) + "";
  juMount(ul);
}

function dayBucket(iso) {
  const d = new Date(iso), now = new Date();
  const day = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate());
  const diff = Math.round((day(now) - day(d)) / 864e5);
  if (diff <= 0) return "Today";
  if (diff === 1) return "Yesterday";
  if (diff < 7) return d.toLocaleDateString(undefined, { weekday: "long" });
  if (d.getFullYear() === now.getFullYear()) return d.toLocaleDateString(undefined, { month: "long", day: "numeric" });
  return d.toLocaleDateString(undefined, { year: "numeric", month: "long", day: "numeric" });
}

function listHead(text, pinTarget, ghost = false) {
  const li = document.createElement("li");
  li.className = "list-head";
  li.innerHTML = (pinTarget ? PIN_SVG : "") + `<span>${esc(text)}</span>`;
  if (ghost) li.style.opacity = ".7";
  if (pinTarget) {
    li.ondragover = (e) => { if (dragId) { e.preventDefault(); li.classList.add("drop-ok"); } };
    li.ondragleave = () => li.classList.remove("drop-ok");
    li.ondrop = async (e) => {
      e.preventDefault();
      li.classList.remove("drop-ok");
      try { await addTag(dragId, PIN); savePinOrder([dragId, ...pinOrder().filter((x) => x !== dragId)]); juSound("pop"); toast("Pinned", 2600, ic("push-pin")); refresh(); }
      catch (err) { toast(err.message); }
    };
  }
  return li;
}

const PROJECT = "project:", TOPIC = "topic:", COLL = "collection:";
function tagLabel(t) {
  if (t.startsWith(PROJECT)) return t.slice(PROJECT.length);
  if (t.startsWith(COLL)) return t.slice(COLL.length);
  if (t.startsWith(TOPIC)) return t.slice(TOPIC.length);
  return "#" + t;
}
function tagBadge(t) {
  const cls = t.startsWith(PROJECT) ? "tag project" : t.startsWith(COLL) ? "tag collection" : "tag";
  return `<span class="${cls}">${esc(tagLabel(t))}</span>`;
}

// The sidebar shows only the active filter (with Clear) and a button to the Topics screen.
async function loadTags() {
  const box = $("#tagFilter");
  box.innerHTML = "";
  if (state.tag || state.q) {  // one click back to everything
    const c = document.createElement("button");
    c.className = "chip clear-filter";
    c.innerHTML = `${ic("x")} Clear ${state.tag ? "<b>" + esc(tagLabel(state.tag)) + "</b>" : "search"}${state.tag && state.q ? " and search" : ""}`;
    c.title = "Show all recordings again";
    c.onclick = () => { state.tag = null; state.q = ""; $("#q").value = ""; loadTags(); loadList(); };
    box.append(c);
  }
  const t = document.createElement("button");
  t.className = "btn topics-btn";
  t.innerHTML = `<span>${ic("folders")} Topics and groups</span>`;
  t.title = "Browse what your recordings are about";
  t.onclick = () => { window.setPage?.("recs"); openTopics(); };
  box.append(t);
}

async function openTopics() {
  const tags = await api("/api/tags");
  const view = $("#detail");
  document.body.classList.add("show-detail");
  view.innerHTML = `<div class="topics-view">
      <div class="chat-head"><button class="back icon-btn" aria-label="Back">${ic("arrow-left")}</button><h3>Topics and groups</h3></div>
      <form class="topic-find"><input type="search" placeholder="Any topic or project, e.g. portfolio website" aria-label="Topic to pull together">
        <button class="btn primary">Pull together</button></form>
      <p class="hint">Pick one to pull every recording about it into one place, then summarize it or save it as one file.</p>
      <div id="topicGroups"></div></div>`;
  $(".topic-find", view).onsubmit = (e) => { e.preventDefault(); openTopicPage($("input", e.target).value); };
  $(".back", view).onclick = () => document.body.classList.remove("show-detail");
  const box = $("#topicGroups", view);
  const groups = [
    ["Projects", tags.filter((x) => x.tag.startsWith(PROJECT)), "project"],
    ["Collections", tags.filter((x) => x.tag.startsWith(COLL)), "collection"],
    ["Topics", tags.filter((x) => x.tag.startsWith(TOPIC)).sort((a, b) => b.count - a.count), "topic"],
    ["Tags", tags.filter((x) => !x.tag.startsWith(PROJECT) && !x.tag.startsWith(COLL) && !x.tag.startsWith("topic") && x.tag !== PIN), ""],
  ];
  for (const [name, items, kind] of groups) {
    if (!items.length && kind !== "topic") continue;
    const row = document.createElement("div");
    row.className = "chip-row";
    row.innerHTML = `<span class="chip-head">${name} <span class="hint">${items.length || ""}</span></span>`;
    for (const { tag, count } of items) {
      const b = document.createElement("button");
      b.className = `chip ${kind}` + (state.tag === tag ? " on" : "");
      b.innerHTML = `${esc(tagLabel(tag))} <small>${count}</small>`;
      b.onclick = () => (kind === "topic" || kind === "project" || kind === "collection")
        ? openTopicPage(tagLabel(tag))
        : (state.tag = state.tag === tag ? null : tag, loadTags(), loadList(), openTopics());
      if (kind === "collection") {
        b.ondragover = (e) => { if (dragId) { e.preventDefault(); b.classList.add("drop-ok"); } };
        b.ondragleave = () => b.classList.remove("drop-ok");
        b.ondrop = async (e) => {
          e.preventDefault(); b.classList.remove("drop-ok");
          try { await addTag(dragId, tag); juSound("pop"); toast(`Added to ${tagLabel(tag)}`); refresh(); } catch (err) { toast(err.message); }
        };
      }
      row.append(b);
    }
    if (kind === "topic") {
      const f = document.createElement("button");
      f.className = "chip ghost";
      f.innerHTML = items.length ? ic("arrows-clockwise") + " Find more topics with AI" : "Find topics with AI";
      f.title = "Let the local AI read recordings that have no topics yet";
      f.onclick = async () => {
        if (window.needAI && !(await window.needAI())) return;
        try {
          const r = await api("/api/topics/backfill", { method: "POST" });
          toast(r.queued ? `Ju is reading ${r.queued} recording${r.queued > 1 ? "s" : ""}… topics appear as they're done` : "Everything already has topics");
        } catch (e) { toast(e.message); }
      };
      row.append(f);
    }
    box.append(row);
  }
}

const refresh = () => Promise.all([loadList(), loadTags()]).catch((e) => toast(e.message));

$("#q").addEventListener("input", (e) => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => { const had = !!state.q; state.q = e.target.value; loadList(); if (had !== !!state.q) loadTags(); }, 180);
});

// ---------------- entry view ----------------
async function openEntry(id, seekTo = null) {
  let e;
  try { e = await api(`/api/entries/${encodeURIComponent(id)}`); } catch (err) { toast(err.message); return; }
  state.selected = id;
  document.querySelectorAll("#list li").forEach((li) => li.classList.toggle("sel", li.dataset.id === id));
  document.body.classList.add("show-detail");

  const view = $("#detail");
  view.innerHTML = "";
  view.append($("#detailTpl").content.cloneNode(true));
  const title = $(".title", view), tagsIn = $(".tags-input", view), player = $(".player", view);
  const saveBtn = $(".save", view), segList = $(".segments", view);

  title.value = e.title || "";
  const special = (t) => t === PIN || t === "topic" || [PROJECT, TOPIC, COLL].some((p) => t.startsWith(p));
  tagsIn.value = (e.tags || []).filter((t) => !special(t)).join(", ");
  $(".meta", view).textContent =
    `${new Date(e.created).toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" })}, ${new Date(e.created).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}, ${clock(e.duration)} long`;
  $(".export", view).href = "data:text/markdown;charset=utf-8," + encodeURIComponent(toMarkdown(e));
  $(".export", view).download = `${e.id}.md`;

  // Safari/iPhone cannot play Ogg Opus: ask the server for AAC instead
  const opusOk = player.canPlayType('audio/ogg; codecs="opus"') !== "";
  if (e.has_audio) player.src = `/api/entries/${encodeURIComponent(e.id)}/audio${opusOk ? "" : "?format=m4a"}`;
  else player.remove();

  const terms = state.q.match(/\w+/g) || [];
  const hl = (text) => {
    let h = esc(text);
    for (const t of terms) h = h.replace(new RegExp(`\\b(${t}\\w*)`, "gi"), "<mark>$1</mark>");
    return h;
  };

  e.segments.forEach((s) => {
    const li = document.createElement("li");
    li.dataset.start = s.start; li.dataset.end = s.end;
    const ts = document.createElement("button");
    ts.className = "ts"; ts.textContent = clock(s.start);
    ts.title = "Play from here"; ts.disabled = !e.has_audio;
    ts.onclick = () => { player.currentTime = s.start; player.play(); };
    const txt = document.createElement("div");
    txt.className = "txt" + (s.confidence != null && s.confidence < 0.6 ? " low" : "");
    if (s.confidence != null && s.confidence < 0.6) txt.title = `Low confidence (${Math.round(s.confidence * 100)}%)`;
    txt.contentEditable = "plaintext-only";
    txt.spellcheck = true;
    txt.innerHTML = hl(s.text);
    txt.oninput = () => { saveBtn.disabled = false; };
    li.append(ts, txt);
    segList.append(li);
  });
  if (!e.segments.length) segList.innerHTML = `<li><span></span><em class="hint">No speech was recognized.</em></li>`;

  player?.addEventListener?.("timeupdate", () => {
    const t = player.currentTime;
    segList.querySelectorAll("li").forEach((li) => li.classList.toggle("playing", t >= +li.dataset.start && t < +li.dataset.end));
  });
  if (seekTo != null && e.has_audio) player.addEventListener("loadedmetadata", () => { player.currentTime = seekTo; }, { once: true });

  title.oninput = tagsIn.oninput = () => { saveBtn.disabled = false; };
  saveBtn.onclick = async () => {
    const segments = [...segList.querySelectorAll(".txt")].map((d) => d.textContent);
    try {
      const saved = await api(`/api/entries/${encodeURIComponent(e.id)}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ title: title.value, tags: [...(e.tags || []).filter(special), ...splitTags(tagsIn.value)], segments: e.segments.length ? segments : null }),
      });
      if (saved.learn?.length) window.offerLearn?.(saved.learn); else toast("Saved");
      await refresh();
      openEntry(e.id);
    } catch (err) { toast(err.message); }
  };
  const sumBox = $(".summary", view), sumBtn = $(".summarize", view);
  if (e.summary) { sumBox.innerHTML = md(e.summary); sumBox.hidden = false; sumBtn.innerHTML = ic("sparkle") + " Re-summarize"; }
  sumBtn.onclick = async () => {
    if (window.needAI && !(await window.needAI())) return;
    sumBtn.disabled = true; sumBtn.textContent = "Summarizing…";
    try {
      const u = await api(`/api/entries/${encodeURIComponent(e.id)}/summarize`, { method: "POST" });
      sumBox.innerHTML = md(u.summary || "(nothing to summarize)"); sumBox.hidden = false;
      sumBtn.innerHTML = ic("sparkle") + " Re-summarize";
    } catch (err) { toast(err.message, 6000); sumBtn.innerHTML = ic("sparkle") + " Summarize"; }
    finally { sumBtn.disabled = false; }
  };
  $(".copy", view).onclick = async () => {
    const text = [...segList.querySelectorAll(".txt")].map((d) => d.textContent).join(" ");
    try { await navigator.clipboard.writeText(text); toast("Copied"); } catch { toast("Copy needs HTTPS or localhost"); }
  };
  const pinBtn = $(".pin", view);
  const paintPin = () => {
    const on = (e.tags || []).includes(PIN);
    pinBtn.classList.toggle("on", on);
    pinBtn.setAttribute("aria-pressed", String(on));
    pinBtn.innerHTML = PIN_SVG + (on ? " Pinned" : " Pin");
  };
  paintPin();
  pinBtn.onclick = async () => {
    const on = !(e.tags || []).includes(PIN);
    try {
      await addTag(e.id, PIN, on);
      e.tags = on ? [...(e.tags || []), PIN] : e.tags.filter((t) => t !== PIN);
      if (on) savePinOrder([e.id, ...pinOrder().filter((x) => x !== e.id)]);
      paintPin(); juSound("pop"); loadList();
    } catch (err) { toast(err.message); }
  };
  const collBox = $(".coll-pop", view);
  $(".collect", view).onclick = async () => {
    const tags = await api("/api/tags");
    const names = tags.filter((x) => x.tag.startsWith(COLL)).map((x) => x.tag.slice(COLL.length));
    collBox.innerHTML = `<input list="collList" placeholder="Collection name" aria-label="Collection name"><datalist id="collList">${names.map((n) => `<option value="${esc(n)}">`).join("")}</datalist><button class="btn">Add</button>`;
    const inp = $("input", collBox);
    inp.focus();
    const go = async () => {
      const name = inp.value.trim();
      if (!name) return;
      try {
        await addTag(e.id, COLL + name);
        e.tags = [...(e.tags || []), COLL + name];
        toast(`Added to ${name}`); juSound("pop"); refresh();
        openEntry(e.id);
      } catch (err) { toast(err.message); }
    };
    $("button", collBox).onclick = go;
    inp.onkeydown = (ev) => { if (ev.key === "Enter") go(); if (ev.key === "Escape") openEntry(e.id); };
  };

  $(".delete", view).onclick = async () => {
    await api(`/api/entries/${encodeURIComponent(e.id)}`, { method: "DELETE" });
    state.selected = null;
    view.innerHTML = `<div class="empty"><p>Deleted.</p></div>`;
    document.body.classList.remove("show-detail");
    refresh();
    window.undoToast?.("Recording deleted", [e.id]);
  };
  $(".back", view).onclick = () => document.body.classList.remove("show-detail");
}

// Tiny, safe Markdown subset for AI output: paragraphs, bullets, [ ] tasks, **bold**, [n] citations.
function md(text, cite) {
  const inline = (s) => esc(s)
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/\[(\d+)\]/g, (m, n) => cite ? `<a href="#" class="cite" data-n="${n}">[${n}]</a>` : m);
  let html = "", inList = false;
  for (const raw of String(text).split("\n")) {
    const line = raw.trim();
    const li = line.match(/^[-*•]\s+(.*)$/) || line.match(/^\d+[.)]\s+(.*)$/);
    if (li) {
      if (!inList) { html += "<ul>"; inList = true; }
      const task = li[1].match(/^\[( |x)\]\s*(.*)$/i);
      html += task ? `<li class="task">${task[1].trim() ? ic("check-square") : ic("square")} ${inline(task[2])}</li>` : `<li>${inline(li[1])}</li>`;
      continue;
    }
    if (inList) { html += "</ul>"; inList = false; }
    if (!line) continue;
    const h = line.match(/^#{1,4}\s+(.*)$/);
    html += h ? `<h4>${inline(h[1])}</h4>` : `<p>${inline(line)}</p>`;
  }
  return html + (inList ? "</ul>" : "");
}

// ---------------- ask your recordings ----------------

const chat = { turns: [] };  // [{q, a}] for follow-up questions

function renderChat() {
  const view = $("#detail");
  document.body.classList.add("show-detail");
  view.innerHTML = `<div class="chat">
      <div class="chat-head"><button class="back icon-btn" aria-label="Back">${ic("arrow-left")}</button><h3>Ask Ju</h3>
        <button class="btn" id="newChat">New chat</button></div>
      <div class="chat-log"></div>
      <form class="chat-form"><input placeholder="Ask a follow-up…" autocomplete="off"><button class="btn primary">Send</button></form>
    </div>`;
  const log = $(".chat-log", view);
  for (const t of chat.turns) {
    const me = document.createElement("div");
    me.className = "msg me";
    me.textContent = t.q;
    log.append(me);
    const ju = document.createElement("div");
    ju.className = "msg ju-msg" + (t.a ? "" : " working");
    if (!t.a) {
      ju.innerHTML = `<span data-ju></span><div class="bubble-text hint">${t.err ? esc(t.err) : "Searching your recordings…"}</div>`;
    } else {
      const shown = t.a.sources.filter((x) => !t.a.cited.length || t.a.cited.includes(x.n));
      ju.innerHTML = `<span data-ju></span><div class="bubble-text"><div class="answer-text">${md(t.a.answer, true)}</div>
        ${shown.length ? `<div class="src-chips">${shown.map((x) => `<a href="#" class="src" data-n="${x.n}" title="${esc(x.text)}">[${x.n}] ${esc(when(x.created))}, at ${clock(x.start)}</a>`).join("")}</div>` : ""}</div>`;
      const open = (n) => { const x = t.a.sources.find((y) => y.n === n); if (x) openEntry(x.id, x.start); };
      ju.querySelectorAll("a.cite, a.src").forEach((el) => el.onclick = (e) => { e.preventDefault(); open(+el.dataset.n); });
    }
    log.append(ju);
  }
  juMount(view);
  window.juTalk?.decorate(view, chat.turns);
  log.scrollTop = log.scrollHeight;
  $(".back", view).onclick = () => document.body.classList.remove("show-detail");
  $("#newChat").onclick = () => { chat.turns = []; $("#askQ").focus(); renderChat(); };
  const form = $(".chat-form", view);
  form.onsubmit = (e) => { e.preventDefault(); askJu($("input", form).value); };
  if (chat.turns.length) $("input", form).focus();
}

async function askJu(question) {
  question = question.trim();
  if (!question || chat.turns.some((t) => !t.a && !t.err)) return;
  if (window.needAI && !(await window.needAI())) return;
  const history = chat.turns.filter((t) => t.a).flatMap((t) => [
    { role: "user", content: t.q }, { role: "assistant", content: t.a.answer }]);
  window.juTalk?.stop();
  const turn = { q: question, a: null };
  chat.turns.push(turn);
  renderChat();
  try {
    turn.a = await api("/api/ask", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question, history }) });
  } catch (err) {
    turn.err = err.message;
  }
  renderChat();
  window.juTalk?.answered(turn);
}

$("#askForm").onsubmit = (ev) => {
  ev.preventDefault();
  const q = $("#askQ").value;
  $("#askQ").value = "";
  chat.turns = [];  // the sidebar box starts a fresh conversation
  askJu(q);
};

function toMarkdown(e) {
  return `# ${e.title || new Date(e.created).toLocaleString()}\n\n` +
    (e.summary ? `## Summary\n\n${e.summary}\n\n## Transcript\n\n` : "") +
    e.segments.map((s) => `**[${clock(s.start)}]** ${s.text}  `).join("\n") + "\n";
}

// ---------------- upload (drag & drop, file picker) ----------------
async function upload(blob, name, extra = {}) {
  const job = document.createElement("div");
  job.className = "job";
  job.innerHTML = `<span>Transcribing ${esc(name)}…</span><span class="spinner"></span>`;
  $("#jobs").append(job);
  const recCard = $(".recorder");
  recCard.classList.add("working");  // Ju thinks while transcribing
  const fd = new FormData();
  fd.append("file", blob, name);
  fd.append("tags", extra.tags || "");
  if (extra.recorded) fd.append("recorded", extra.recorded);
  try {
    const e = await api("/api/transcribe", { method: "POST", body: fd });
    job.remove();
    recCard.classList.remove("working");
    const before = state.total || 0;
    await refresh();
    openEntry(e.id);
    celebrate(before, state.total || 0);
  } catch (err) {
    recCard.classList.remove("working");
    juReact("confused", 2200);
    juSound("error");
    job.className = "job err";
    job.innerHTML = `<span>${esc(name)}: ${esc(err.message)}</span><button class="icon-btn">×</button>`;
    $("button", job).onclick = () => job.remove();
  }
}

const drop = $("#drop"), fileInput = $("#fileInput");
fileInput.onchange = () => { for (const f of fileInput.files) upload(f, f.name, { tags: $("#recTags").value, recorded: new Date(f.lastModified).toISOString() }); fileInput.value = ""; };
drop.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") fileInput.click(); });
["dragenter", "dragover"].forEach((ev) => document.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
["dragleave", "drop"].forEach((ev) => document.addEventListener(ev, (e) => { e.preventDefault(); if (ev === "drop" || e.target === drop) drop.classList.remove("over"); }));
document.addEventListener("drop", (e) => {
  for (const f of e.dataTransfer?.files || []) upload(f, f.name, { tags: $("#recTags").value, recorded: new Date(f.lastModified).toISOString() });
});

// ---------------- browser recording ----------------
const rec = { stream: null, mr: null, chunks: [], t0: 0, timer: null, raf: null, ctx: null };
const recBtn = $("#recBtn");

function pickMime() {
  for (const m of ["audio/webm;codecs=opus", "audio/ogg;codecs=opus", "audio/mp4", "audio/webm"]) {
    if (window.MediaRecorder && MediaRecorder.isTypeSupported(m)) return m;
  }
  return "";
}

async function startRec() {
  if (!navigator.mediaDevices?.getUserMedia) {
    toast("This browser only allows the microphone over HTTPS. Opening setup help…", 4000);
    setTimeout(() => { location.href = "/setup"; }, 1500);
    return;
  }
  try {
    rec.stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: true } });
  } catch (e) {
    toast("Microphone permission was denied: " + e.message, 5000);
    return;
  }
  fetch("/api/speech/wake", { method: "POST" }).catch(() => {});  // the model may be resting
  const mime = pickMime();
  rec.mr = new MediaRecorder(rec.stream, mime ? { mimeType: mime } : undefined);
  rec.chunks = [];
  rec.mr.ondataavailable = (ev) => ev.data.size && rec.chunks.push(ev.data);
  rec.mr.onstop = onRecStop;
  rec.mr.start(1000);
  rec.t0 = Date.now();
  rec.startedAt = new Date().toISOString();

  // live level meter
  rec.ctx = new AudioContext();
  const src = rec.ctx.createMediaStreamSource(rec.stream);
  const an = rec.ctx.createAnalyser();
  an.fftSize = 1024;
  src.connect(an);
  const buf = new Float32Array(an.fftSize);
  const fill = $("#meterFill");
  const bars = [...$("#wave").children];
  let frame = 0;
  const draw = () => {
    an.getFloatTimeDomainData(buf);
    let sum = 0; for (const v of buf) sum += v * v;
    const db = 20 * Math.log10(Math.sqrt(sum / buf.length) + 1e-9);
    const lv = Math.max(0, Math.min(1, (db + 55) / 45));
    fill.style.width = lv * 100 + "%";
    recBtn.style.setProperty("--lv", lv.toFixed(3));  // Ju's mouth follows your voice
    if (++frame % 3 === 0) {  // scrolling waveform
      for (let i = 0; i < bars.length - 1; i++) bars[i].style.height = bars[i + 1].style.height;
      bars[bars.length - 1].style.height = 4 + lv * 26 + "px";
    }
    rec.raf = requestAnimationFrame(draw);
  };
  draw();

  rec.timer = setInterval(() => { $("#recTime").textContent = clock((Date.now() - rec.t0) / 1000); }, 250);
  recBtn.classList.add("on");
  juSound("start");
  $(".recorder").classList.add("listening", "on-air");
  recBtn.setAttribute("aria-pressed", "true");
  recBtn.setAttribute("aria-label", "Stop recording");
  $("#recHint").textContent = "Recording… tap again to stop.";
}

function stopRec() {
  rec.mr?.state === "recording" && rec.mr.stop();
  rec.stream?.getTracks().forEach((t) => t.stop());
  cancelAnimationFrame(rec.raf);
  clearInterval(rec.timer);
  rec.ctx?.close();
  $("#meterFill").style.width = "0";
  recBtn.style.setProperty("--lv", 0);
  $(".recorder").classList.remove("listening", "on-air");
  $("#wave").querySelectorAll("span").forEach((b) => (b.style.height = "4px"));
  recBtn.classList.remove("on");
  juSound("stop");
  recBtn.setAttribute("aria-pressed", "false");
  recBtn.setAttribute("aria-label", "Start recording");
  $("#recHint").textContent = "Tap Ju to record. Everything stays on this device.";
}

function onRecStop() {
  const type = rec.mr.mimeType || "audio/webm";
  const ext = type.includes("mp4") ? "m4a" : type.includes("ogg") ? "ogg" : "webm";
  const blob = new Blob(rec.chunks, { type });
  $("#recTime").textContent = "00:00";
  if (blob.size < 2000) { toast("Recording was empty"); return; }
  upload(blob, `recording.${ext}`, { tags: $("#recTags").value, recorded: rec.startedAt });
}

recBtn.onclick = () => (rec.mr?.state === "recording" ? stopRec() : startRec());

const MILESTONES = [1, 10, 25, 50, 100, 250, 500, 1000, 2500, 5000];
function celebrate(before, after) {
  const hit = MILESTONES.find((m) => before < m && after >= m);
  if (hit) {
    setTimeout(() => { juReact("party", 2600); juSound("done"); }, 300);
    toast(hit === 1 ? "Your very first recording!" : `That's ${hit} recordings! Ju is proud of you`, 4000, emo("party_popper"));
  } else {
    setTimeout(() => juReact("happy"), 300);
    juSound("done");
  }
}

// ---------------- start ----------------
$("#wave").innerHTML = "<span></span>".repeat(32);
pollStatus();
refresh().then(() => {  // deep link: /?open=<entry id>
  const id = new URLSearchParams(location.search).get("open");
  if (id) openEntry(id);
});
