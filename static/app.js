const $ = (id) => document.getElementById(id);
const PX = 44; // timeline pixels per second
let projects = [], current = null, editing = false, busy = false;

const STAT_LABELS = {
  views: "Views", avg_watch_time: "Avg watch", full_watch_pct: "Watched full", likes: "Likes",
  comments: "Comments", shares: "Shares", saves: "Saves", new_followers: "New followers",
};

// ------------------------------------------------------------ helpers
const esc = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
const fmtTime = (t) => `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, "0")}`;
async function api(url, opts) {
  const r = await fetch(url, opts);
  if (!r.ok) {
    let msg = r.statusText;
    try { msg = (await r.json()).detail || msg; } catch {}
    throw new Error(msg);
  }
  return r.json();
}

// Tiny markdown renderer (headings, bold/italic/code, lists, tables, paragraphs).
function inline(s) {
  s = esc(s)
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>");
  // make timestamps clickable (only in text, not inside tags)
  return s.split(/(<[^>]+>)/).map((seg) => {
    if (seg.startsWith("<")) return seg;
    return seg
      .replace(/\b(\d{1,2}):(\d{2})(\.\d+)?\b/g, (m, a, b, c) => `<a class="ts" data-t="${+a * 60 + +b + (c ? +c : 0)}">${m}</a>`)
      .replace(/\b(\d+(?:\.\d+)?)\s?s\b/g, (m, a) => `<a class="ts" data-t="${a}">${m}</a>`);
  }).join("");
}
function md(text) {
  const lines = text.replace(/\r/g, "").split("\n");
  let html = "", i = 0;
  const flushList = { type: null };
  const close = () => { if (flushList.type) { html += `</${flushList.type}>`; flushList.type = null; } };
  while (i < lines.length) {
    const ln = lines[i];
    let m;
    if (/^\s*\|.*\|\s*$/.test(ln) && /^\s*\|[\s:|-]+\|\s*$/.test(lines[i + 1] || "")) {
      close();
      const cells = (l) => l.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
      html += "<table><thead><tr>" + cells(ln).map((c) => `<th>${inline(c)}</th>`).join("") + "</tr></thead><tbody>";
      i += 2;
      while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) {
        html += "<tr>" + cells(lines[i]).map((c) => `<td>${inline(c)}</td>`).join("") + "</tr>";
        i++;
      }
      html += "</tbody></table>";
      continue;
    }
    if ((m = ln.match(/^(#{1,4})\s+(.*)/))) { close(); const n = Math.min(m[1].length, 3); html += `<h${n}>${inline(m[2])}</h${n}>`; }
    else if ((m = ln.match(/^\s*[-*]\s+(.*)/))) { if (flushList.type !== "ul") { close(); html += "<ul>"; flushList.type = "ul"; } html += `<li>${inline(m[1])}</li>`; }
    else if ((m = ln.match(/^\s*\d+[.)]\s+(.*)/))) { if (flushList.type !== "ol") { close(); html += "<ol>"; flushList.type = "ol"; } html += `<li>${inline(m[1])}</li>`; }
    else if (!ln.trim()) close();
    else { close(); html += `<p>${inline(ln)}</p>`; }
    i++;
  }
  close();
  return html;
}

function seek(t) {
  const v = $("player");
  v.currentTime = Math.max(0, Math.min(+t, v.duration || +t));
  v.pause();
}
document.addEventListener("click", (e) => {
  const a = e.target.closest("a.ts");
  if (a) seek(a.dataset.t);
});

// ------------------------------------------------------------ sidebar
async function refreshList(selectId) {
  projects = await api("/api/projects");
  const el = $("projectList");
  el.innerHTML = "";
  for (const p of projects) {
    const d = document.createElement("div");
    d.className = "proj-item" + (current && current.id === p.id ? " active" : "");
    d.innerHTML = `<div class="t">${esc(p.title)}</div><div class="muted small">${new Date(p.created * 1000).toLocaleString()} · ${p.duration}s</div>`;
    d.onclick = () => openProject(p.id);
    el.appendChild(d);
  }
  if (selectId) openProject(selectId);
}

// ------------------------------------------------------------ project view
async function openProject(id) {
  current = await api(`/api/projects/${id}`);
  $("empty").hidden = true;
  $("project").hidden = false;
  $("pTitle").textContent = current.title;
  const v = current.video;
  $("pMeta").textContent = `${v.duration}s · ${v.width}×${v.height} · ${current.frames.length} frames sampled`;
  const player = $("player");
  player.src = `/media/${current.id}/${current.video_file}`;
  renderChips();
  renderTimeline();
  renderTranscript();
  const msgs = await api(`/api/projects/${id}/chat`);
  $("messages").innerHTML = "";
  msgs.forEach(renderMsg);
  scrollMsgs();
  document.querySelectorAll(".proj-item").forEach((el, i) => el.classList.toggle("active", projects[i]?.id === id));
  if (!msgs.length) {
    const hasData = (current.retention_points || []).length >= 2 || current.retention_image || current.raw_stats ||
      Object.values(current.stats).some(Boolean);
    send(hasData
      ? "Analyze this video and explain how the watch time behaved: where viewers dropped off and why, based on what's on screen. Then rank what I should change."
      : "I haven't posted this yet, so there are no stats. Review it before I post: would a cold viewer keep watching? Judge the hook (first frame and first 3 seconds), pacing, framing, what's said, and the ending. Predict where people are most likely to drop off and why, give it a score out of 10, and rank what I should fix before posting.");
  }
}

function renderTranscript() {
  const tr = current.transcript;
  const box = $("transcript");
  if (tr && tr.status === "ok") {
    $("transcriptSummary").textContent = `Transcript (${tr.segments.length} lines)`;
    box.innerHTML = tr.segments.map((s) =>
      `<div class="seg"><a class="ts" data-t="${s.start}">${fmtTime(s.start)}</a>${esc(s.text)}</div>`).join("");
  } else {
    $("transcriptSummary").textContent = "Transcript (none)";
    box.innerHTML = `<div class="muted">${esc(tr ? tr.message || tr.status : "Not transcribed yet.")}</div>`;
  }
}
$("retranscribe").onclick = async () => {
  const b = $("retranscribe");
  b.disabled = true; b.textContent = "Transcribing...";
  try { current = await api(`/api/projects/${current.id}/transcribe`, { method: "POST" }); renderTranscript(); }
  catch (e) { $("transcript").innerHTML = `<div class="muted">${esc(e.message)}</div>`; }
  b.disabled = false; b.textContent = "Re-run transcription";
};

function renderChips() {
  $("statChips").innerHTML = Object.entries(current.stats)
    .filter(([, v]) => v)
    .map(([k, v]) => `<span class="chip">${STAT_LABELS[k]}: <b>${esc(v)}</b></span>`).join("") || `<span class="muted small">No stats yet. Click "Edit stats".</span>`;
}

function renderTimeline() {
  const dur = current.video.duration;
  const W = Math.max(Math.ceil(dur * PX), 300);
  const H = 110;
  const pts = current.retention_points || [];
  let top = "";
  if (pts.length >= 2) {
    const x = (t) => (t / dur) * dur * PX;
    const y = (p) => H - 18 - (p / 100) * (H - 28);
    const drops = (current.retention_drops || []).map((d) =>
      `<rect x="${x(d.t0)}" y="4" width="${Math.max(x(d.t1) - x(d.t0), 2)}" height="${H - 22}" fill="rgba(255,77,77,.22)"/>`).join("");
    const grid = [0, 25, 50, 75, 100].map((p) =>
      `<line x1="0" x2="${W}" y1="${y(p)}" y2="${y(p)}" stroke="#2b2f40"/><text x="3" y="${y(p) - 2}" fill="#8b90a5" font-size="9">${p}%</text>`).join("");
    const ticks = Array.from({ length: Math.floor(dur / 5) + 1 }, (_, k) => k * 5)
      .map((t) => `<text x="${x(t) + 2}" y="${H - 4}" fill="#8b90a5" font-size="9">${fmtTime(t)}</text>`).join("");
    const line = pts.map(([t, p]) => `${x(t)},${y(p)}`).join(" ");
    const dots = pts.map(([t, p]) => `<circle cx="${x(t)}" cy="${y(p)}" r="2.5" fill="#6c8cff"><title>${t}s: ${p}%</title></circle>`).join("");
    top = `<svg width="${W}" height="${H}">${grid}${drops}<polyline points="${line}" fill="none" stroke="#6c8cff" stroke-width="2"/>${dots}${ticks}</svg>`;
  } else {
    top = `<div class="no-curve">No retention numbers typed in. ${current.retention_image ? `The screenshot you uploaded is sent to the AI directly:<img src="/media/${current.id}/${current.retention_image}">` : `Use "Edit stats" to add them or upload a screenshot of the graph.`}</div>`;
  }
  const film = current.frames.filter((f) => f.kind === "base")
    .map((f) => `<img loading="lazy" style="left:${f.t * PX}px;width:${PX}px" src="/media/${current.id}/frames/${f.file}" title="${f.t}s">`).join("");
  $("timeline").style.width = W + "px";
  $("timeline").innerHTML = `${top}<div class="film">${film}</div><div class="playhead" id="playhead" style="left:0"></div>`;
}
$("timeline").addEventListener("click", (e) => {
  const r = $("timeline").getBoundingClientRect();
  seek((e.clientX - r.left) / PX);
});
$("player").addEventListener("timeupdate", () => {
  const ph = $("playhead");
  if (ph) ph.style.left = $("player").currentTime * PX + "px";
});

// ------------------------------------------------------------ chat
function scrollMsgs() { const m = $("messages"); m.scrollTop = m.scrollHeight; }
function zoomHtml(z) {
  const imgs = z.frames.map((f) => `<img src="${f.url}" title="${f.t}s" data-t="${f.t}" onclick="seek(${f.t})">`).join("");
  return `<div class="zoom"><div class="cap">Looked closer: ${(+z.start).toFixed(1)}s – ${(+z.end).toFixed(1)}s (${z.frames.length} frames)</div><div class="strip">${imgs}</div></div>`;
}
function renderMsg(m) {
  const d = document.createElement("div");
  d.className = "msg " + m.role;
  if (m.role === "assistant") d.innerHTML = (m.zooms || []).map(zoomHtml).join("") + md(m.text);
  else d.textContent = m.text;
  $("messages").appendChild(d);
  return d;
}
function addEl(cls, html, text) {
  const d = document.createElement("div");
  d.className = "msg " + cls;
  if (text != null) d.textContent = text; else d.innerHTML = html;
  $("messages").appendChild(d);
  scrollMsgs();
  return d;
}

async function send(text) {
  if (busy || !current) return;
  busy = true;
  $("sendBtn").disabled = true;
  renderMsg({ role: "user", text });
  const status = addEl("status", "", "Thinking...");
  const zooms = [];
  try {
    const r = await fetch(`/api/projects/${current.id}/chat`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ message: text }),
    });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
    const reader = r.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let idx;
      while ((idx = buf.indexOf("\n\n")) >= 0) {
        const line = buf.slice(0, idx).replace(/^data: /, "");
        buf = buf.slice(idx + 2);
        if (!line.trim()) continue;
        const ev = JSON.parse(line);
        if (ev.type === "status") status.textContent = ev.text;
        else if (ev.type === "zoom") {
          zooms.push(ev);
          status.textContent = `Looking closer at ${ev.start.toFixed(1)}s – ${ev.end.toFixed(1)}s...`;
        } else if (ev.type === "final") {
          status.remove();
          renderMsg({ role: "assistant", text: ev.text, zooms });
        } else if (ev.type === "error") {
          status.remove();
          addEl("error", "", ev.message);
        }
        scrollMsgs();
      }
    }
  } catch (e) {
    status.remove();
    addEl("error", "", String(e.message || e));
  }
  busy = false;
  $("sendBtn").disabled = false;
}
$("chatForm").addEventListener("submit", (e) => {
  e.preventDefault();
  const t = $("chatInput").value.trim();
  if (!t) return;
  $("chatInput").value = "";
  send(t);
});
$("chatInput").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("chatForm").requestSubmit(); }
});

// ------------------------------------------------------------ form
function openForm(edit) {
  editing = !!edit;
  const f = $("projForm");
  f.reset();
  $("formDialog").classList.toggle("editing", editing);
  $("formTitle").textContent = editing ? "Edit stats" : "New video";
  $("formError").hidden = true;
  $("pasteInfo").hidden = true;
  const sel = $("compareSel");
  sel.innerHTML = `<option value="">None</option>` + projects.filter((p) => !editing || p.id !== current.id)
    .map((p) => `<option value="${p.id}">${esc(p.title)}</option>`).join("");
  if (editing) {
    const el = f.elements;
    el.title.value = current.title;
    for (const k of Object.keys(STAT_LABELS)) el[k].value = current.stats[k] || "";
    el.retention_text.value = current.retention_text || "";
    el.notes.value = current.notes || "";
    el.raw_stats.value = current.raw_stats || "";
  } else if (current) {
    sel.value = current.id; // most common: new version of what you were just looking at
  }
  $("formDialog").showModal();
}
// Auto-fill the fields below whenever TikTok analytics are pasted/edited.
function applyPaste() {
  const f = $("projForm").elements;
  const r = parseTikTokPaste($("rawStats").value);
  let n = 0;
  for (const [k, v] of Object.entries(r.stats)) { f[k].value = v; n++; }
  if (r.retention.length) { f.retention_text.value = r.retention.join("\n"); }
  if (r.title && !f.title.value.trim()) f.title.value = r.title;
  const info = $("pasteInfo");
  info.hidden = !$("rawStats").value.trim();
  info.textContent = `Filled ${n} stat field${n === 1 ? "" : "s"} and ${r.retention.length} retention point${r.retention.length === 1 ? "" : "s"}. ` +
    `Everything you pasted (engagement rates, traffic sources, biggest drop-off, etc.) is also sent to the AI.`;
}
$("rawStats").addEventListener("input", applyPaste);
$("newBtn").onclick = () => openForm(false);
$("editBtn").onclick = () => openForm(true);
$("cancelForm").onclick = () => $("formDialog").close();
$("delBtn").onclick = async () => {
  if (!confirm(`Delete "${current.title}" and its chat?`)) return;
  await api(`/api/projects/${current.id}`, { method: "DELETE" });
  current = null;
  $("project").hidden = true;
  $("empty").hidden = false;
  $("player").removeAttribute("src");
  refreshList();
};
$("projForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const fd = new FormData($("projForm"));
  const btn = $("saveForm");
  btn.disabled = true;
  btn.textContent = editing ? "Saving..." : "Extracting frames & transcribing...";
  $("formError").hidden = true;
  try {
    const p = editing
      ? await api(`/api/projects/${current.id}/stats`, { method: "PUT", body: fd })
      : await api("/api/projects", { method: "POST", body: fd });
    $("formDialog").close();
    await refreshList(p.id);
  } catch (err) {
    $("formError").textContent = err.message;
    $("formError").hidden = false;
  }
  btn.disabled = false;
  btn.textContent = "Save";
});

// ------------------------------------------------------------ init
(async () => {
  const cfg = await api("/api/config");
  const b = $("providerBadge");
  if (cfg.provider) b.textContent = `AI: ${cfg.provider} · ${cfg.model}`;
  else { b.textContent = "No API key found. Add one to .env and restart."; b.classList.add("bad"); }
  await refreshList();
})();
