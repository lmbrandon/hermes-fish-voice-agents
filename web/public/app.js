// Voice OS: a Fish Audio voice agent that drives this page (client tools) and asks Hermes Agent for
// real work (webhook tools that run on your Hermes box). The page renders both from the SDK's events.
const SDK_URL = "https://esm.sh/@fishaudio/agent-client@1.2.1";
const $ = s => document.querySelector(s);
const state = { docs: [], openDoc: null, session: null, owner: "you" };

/* ---------- login ---------- */
async function boot() {
  const me = await fetch("/api/me").then(r => r.json()).catch(() => ({}));
  if (!me.authed) return show("login");
  state.docs = me.docs || [];
  state.voices = me.voices || [];
  renderVoices();
  listDevices();
  state.owner = me.owner || "you";
  document.querySelectorAll(".owner").forEach(n => (n.textContent = state.owner));
  renderDocGrid();
  show("desktop");
}
function show(which) {
  $("#login").classList.toggle("hidden", which !== "login");
  $("#desktop").classList.toggle("hidden", which !== "desktop");
}
$("#login-form").addEventListener("submit", async e => {
  e.preventDefault();
  $("#login-error").textContent = "";
  const r = await fetch("/api/login", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ password: $("#password").value }) });
  if (r.ok) boot(); else $("#login-error").textContent = "Wrong password.";
});
$("#logout").onclick = async () => { await state.session?.end(); await fetch("/api/logout"); location.reload(); };
setInterval(() => ($("#clock").textContent = new Date().toLocaleString([], { weekday: "short", hour: "numeric", minute: "2-digit" })), 1000);

/* ---------- voice + audio devices ---------- */
const pref = (k, v) => (v === undefined ? localStorage.getItem("hvos_" + k) || "" : localStorage.setItem("hvos_" + k, v));
function renderVoices() {
  const sel = $("#voice-select");
  sel.innerHTML = state.voices.map(v => `<option value="${esc(v.id)}" title="${esc(v.note || "")}">${esc(v.name)}</option>`).join("");
  sel.value = state.voices.some(v => v.id === pref("voice")) ? pref("voice") : (state.voices[0]?.id || "default");
  sel.onchange = () => { pref("voice", sel.value); if (state.session) toast("New voice applies on the next call."); };
}
async function listDevices() {
  if (!navigator.mediaDevices?.enumerateDevices) return;
  const devs = await navigator.mediaDevices.enumerateDevices();
  const fill = (sel, kind, key) => {
    const list = devs.filter(d => d.kind === kind);
    sel.innerHTML = `<option value="">System default</option>` + list.map((d, i) =>
      `<option value="${esc(d.deviceId)}">${esc(d.label || `${kind === "audioinput" ? "Microphone" : "Speaker"} ${i + 1}`)}</option>`).join("");
    sel.value = list.some(d => d.deviceId === pref(key)) ? pref(key) : "";
    sel.onchange = async () => {
      pref(key, sel.value);
      try {
        if (state.session) await (key === "mic" ? state.session.setInputDevice(sel.value) : state.session.setOutputDevice(sel.value));
      } catch (e) { toast("Couldn't switch device: " + (e.code || e.message)); }
    };
  };
  fill($("#mic-select"), "audioinput", "mic");
  fill($("#spk-select"), "audiooutput", "spk");
  if (!devs.some(d => d.kind === "audiooutput")) $("#spk-select").closest("label").classList.add("hidden");
}
navigator.mediaDevices?.addEventListener?.("devicechange", listDevices);

/* ---------- apps ---------- */
const APPS = ["home", "marketing", "calendar", "hermes"];
function openApp(name) {
  if (!APPS.includes(name)) return false;
  APPS.forEach(a => $(`#app-${a}`).classList.toggle("hidden", a !== name));
  document.querySelectorAll(".dock button").forEach(b => {
    b.classList.toggle("active", b.dataset.app === name);
    if (b.dataset.app === name) { b.classList.remove("pulse"); void b.offsetWidth; b.classList.add("pulse"); }
  });
  return true;
}
document.querySelectorAll(".dock button").forEach(b => (b.onclick = () => openApp(b.dataset.app)));

function renderDocGrid() {
  $("#doc-grid").innerHTML = state.docs.map(d =>
    `<div class="doc-card" data-id="${d.id}"><h3>${esc(d.title)}</h3><p>${esc(d.blurb)}</p></div>`).join("");
  document.querySelectorAll(".doc-card").forEach(c => (c.onclick = () => openDocument(c.dataset.id)));
}
async function openDocument(id) {
  const doc = state.docs.find(d => d.id === id) ||
    state.docs.find(d => (d.title + " " + d.id).toLowerCase().includes(String(id).toLowerCase()));
  if (!doc) return null;
  openApp("marketing");
  document.querySelectorAll(".doc-card").forEach(c => c.classList.toggle("active", c.dataset.id === doc.id));
  const { text } = await fetch(`/api/doc?id=${doc.id}`).then(r => r.json());
  $("#doc-title").textContent = doc.title;
  $("#doc-body").innerHTML = md(text);
  $("#doc-view").classList.remove("hidden");
  $("#doc-view").scrollIntoView({ behavior: "smooth", block: "start" });
  state.openDoc = { ...doc, text };
  return state.openDoc;
}
$("#doc-close").onclick = () => { $("#doc-view").classList.add("hidden"); state.openDoc = null; };

function highlight(phrase) {
  const body = $("#doc-body");
  if (!phrase || !body) return false;
  body.querySelectorAll("mark").forEach(m => m.replaceWith(...m.childNodes));
  const needle = phrase.toLowerCase().slice(0, 120);
  const walker = document.createTreeWalker(body, NodeFilter.SHOW_TEXT);
  for (let n; (n = walker.nextNode());) {
    const i = n.nodeValue.toLowerCase().indexOf(needle);
    if (i < 0) continue;
    const range = document.createRange();
    range.setStart(n, i); range.setEnd(n, Math.min(n.nodeValue.length, i + needle.length));
    const mark = document.createElement("mark");
    range.surroundContents(mark);
    mark.scrollIntoView({ behavior: "smooth", block: "center" });
    return true;
  }
  return false;
}

/* ---------- calendar ---------- */
function calendarLoading(range) {
  openApp("calendar");
  $("#cal-range").textContent = range ? "· " + range.replace(/_/g, " ") : "";
  $("#cal-status").className = "status loading muted";
  $("#cal-status").textContent = "Hermes is reading your Google Calendar…";
}
function renderCalendar(events, highlightTitle) {
  $("#cal-status").className = "status muted";
  $("#cal-status").textContent = events.length ? `${events.length} events` : "Nothing scheduled.";
  const byDay = new Map();
  const first = events.length ? new Date(events[0].start) : new Date();
  const monday = new Date(first); monday.setHours(0, 0, 0, 0); monday.setDate(monday.getDate() - ((monday.getDay() + 6) % 7));
  for (let i = 0; i < 7; i++) { const d = new Date(monday); d.setDate(d.getDate() + i); byDay.set(d.toDateString(), []); }
  for (const ev of events) {
    const key = new Date(ev.start).toDateString();
    if (!byDay.has(key)) byDay.set(key, []);
    byDay.get(key).push(ev);
  }
  $("#cal-week").innerHTML = [...byDay.entries()].slice(0, 7).map(([day, evs]) => `
    <div class="day"><h4>${new Date(day).toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" })}</h4>
    ${evs.map(e => `<div class="ev ${highlightTitle && e.title === highlightTitle ? "new" : ""}">
       <div>${esc(e.title || "")}</div><div class="t">${e.all_day ? "All day" : fmtTime(e.start) + (e.end ? " – " + fmtTime(e.end) : "")}</div></div>`).join("")}
    </div>`).join("");
}
const fmtTime = s => { const d = new Date(s); return isNaN(d) ? "" : d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }); };

// Tool outputs arrive as (possibly truncated) JSON strings. Pull events out even from a cut-off string.
function extractEvents(output) {
  const parsed = deepParse(output);
  const found = findKey(parsed, "events");
  if (Array.isArray(found)) return found;
  const text = typeof output === "string" ? output : JSON.stringify(output || "");
  const out = [];
  for (const m of text.replace(/\\"/g, '"').matchAll(/\{[^{}]*"title"\s*:\s*"([^"]*)"[^{}]*"start"\s*:\s*"([^"]*)"(?:[^{}]*"end"\s*:\s*"([^"]*)")?[^{}]*\}/g))
    out.push({ title: m[1], start: m[2], end: m[3] || "" });
  return out;
}
function deepParse(v) {
  for (let i = 0; i < 3 && typeof v === "string"; i++) { try { v = JSON.parse(v); } catch { break; } }
  return v;
}
function findKey(obj, key) {
  if (!obj || typeof obj !== "object") return undefined;
  if (key in obj) return obj[key];
  for (const v of Object.values(obj)) {
    const r = findKey(typeof v === "string" ? deepParse(v) : v, key);
    if (r !== undefined) return r;
  }
}
const answerOf = output => { const p = deepParse(output); return findKey(p, "answer") || (typeof p === "string" ? p : ""); };

/* ---------- Hermes feed ---------- */
const feedItems = new Map();
function hermesStart(callId, label, question) {
  openApp("hermes");
  const el = document.createElement("div");
  el.className = "item";
  el.innerHTML = `<div class="q">${esc(label)}: ${esc(question || "")}</div><div class="a loading">Hermes is working on it…</div>`;
  $("#hermes-feed").prepend(el);
  feedItems.set(callId, el);
}
function hermesDone(callId, answer, failed) {
  const el = feedItems.get(callId);
  if (!el) return;
  const a = el.querySelector(".a");
  a.classList.remove("loading");
  a.textContent = failed ? "Hermes couldn't finish: " + answer : answer;
}

/* ---------- client tools (the agent drives the page) ---------- */
const clientTools = {
  open_section: ({ section }) => {
    const ok = openApp(String(section || "").toLowerCase());
    const extra = section === "marketing" ? { documents: state.docs.map(d => ({ id: d.id, title: d.title })) } : {};
    return { opened: ok, section, ...extra };
  },
  open_document: async ({ doc }) => {
    const d = await openDocument(String(doc || ""));
    if (!d) return { opened: false, available: state.docs.map(x => x.id) };
    return { opened: true, title: d.title, text: d.text.slice(0, 6000) };
  },
  highlight_text: ({ text }) => ({ highlighted: highlight(String(text || "")) }),
};

/* ---------- voice session ---------- */
let AgentSession;
$("#talk").onclick = async () => {
  if (state.session) { await state.session.end(); return; }
  $("#talk").disabled = true; $("#talk").textContent = "Connecting…";
  try {
    AgentSession ||= (await import(SDK_URL)).AgentSession;
    const r = await fetch("/api/session", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ voice: $("#voice-select").value }) });
    if (!r.ok) throw new Error((await r.json()).error || r.status);
    const sessionToken = await r.json();
    const audio = {};
    if (pref("mic")) audio.inputDeviceId = pref("mic");
    if (pref("spk")) audio.outputDeviceId = pref("spk");
    const s = await AgentSession.start({ sessionToken, clientTools, clientToolTimeoutMs: 20000, audio });
    state.session = s;
    wire(s);
    $("#voice-select").disabled = true;
    listDevices(); // device names only show after the mic permission is granted
    $("#talk").classList.add("live"); $("#talk").textContent = "Hang up";
  } catch (err) {
    toast("Couldn't start: " + (err.code || err.message || err));
    $("#talk").textContent = "Start talking";
  } finally { $("#talk").disabled = false; }
};

function wire(s) {
  s.on("modeChange", m => ($("#mode").textContent = m));
  s.on("userTranscript", ({ segmentId, text, final }) => upsertMsg("user", segmentId, text, final));
  s.on("agentResponseDelta", ({ segmentId, text }) => upsertMsg("agent", segmentId, text, false));
  s.on("agentResponse", ({ segmentId, text }) => upsertMsg("agent", segmentId, text, true));
  s.on("toolCallStarted", e => onToolStart(e));
  s.on("toolCallCompleted", e => onToolEnd(e, false));
  s.on("toolCallFailed", e => onToolEnd(e, true));
  s.on("disconnect", () => {
    state.session = null; $("#mode").textContent = "offline"; $("#voice-select").disabled = false;
    $("#talk").classList.remove("live"); $("#talk").textContent = "Start talking";
  });
  s.on("error", err => console.warn("session error", err.code, err));
  orbLoop(s);
}

function onToolStart({ callId, toolName, input, source }) {
  const args = deepParse(input) || {};
  logTool(callId, `▶ ${toolName}(${short(input)})  [${source || "tool"}]`, "running");
  if (toolName === "get_agenda") calendarLoading(args.range);
  if (toolName === "ask_hermes") hermesStart(callId, "Ask Hermes", args.question);
  if (toolName === "add_to_calendar") { hermesStart(callId, "Book", `${args.title} · ${args.start}`); }
}
function onToolEnd({ callId, toolName, output, error }, failed) {
  logTool(callId, `${failed ? "✖" : "✔"} ${toolName} → ${short(failed ? error : output)}`, failed ? "fail" : "ok");
  if (toolName === "get_agenda") {
    if (failed) { $("#cal-status").className = "status muted"; $("#cal-status").textContent = "Hermes couldn't read the calendar."; }
    else renderCalendar(extractEvents(output));
  }
  if (toolName === "ask_hermes" || toolName === "add_to_calendar") hermesDone(callId, failed ? String(error) : answerOf(output), failed);
  if (toolName === "add_to_calendar" && !failed) toast("📅 " + answerOf(output));
}

/* ---------- UI bits ---------- */
const msgEls = new Map();
function upsertMsg(role, id, text, final) {
  let el = msgEls.get(role + id);
  if (!el) { el = document.createElement("div"); el.className = `msg ${role}`; $("#transcript").append(el); msgEls.set(role + id, el); }
  el.textContent = text; el.classList.toggle("interim", !final);
  $("#transcript").scrollTop = 1e9;
}
const toolEls = new Map();
function logTool(id, text, cls) {
  let el = toolEls.get(id);
  if (!el) { el = document.createElement("div"); $("#tools").append(el); toolEls.set(id, el); }
  el.className = `tool ${cls}`; el.textContent = el.textContent ? el.textContent + "\n" + text : text;
  $("#tools").scrollTop = 1e9;
}
function toast(text) { const t = $("#toast"); t.textContent = text; t.classList.remove("hidden"); clearTimeout(t._h); t._h = setTimeout(() => t.classList.add("hidden"), 4500); }
const short = v => { const s = typeof v === "string" ? v : JSON.stringify(v ?? ""); return s.length > 160 ? s.slice(0, 160) + "…" : s; };
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
function md(src) {
  const inline = t => esc(t).replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>").replace(/\*(.+?)\*/g, "<em>$1</em>");
  const out = []; let list = null;
  for (const line of src.split("\n")) {
    let m;
    if ((m = line.match(/^(#{1,3})\s+(.*)/))) { list && out.push(`</${list}>`); list = null; out.push(`<h${m[1].length}>${inline(m[2])}</h${m[1].length}>`); }
    else if ((m = line.match(/^\s*(?:[-*]|\d+\.)\s+(.*)/))) { const t = /^\s*\d/.test(line) ? "ol" : "ul"; if (list !== t) { list && out.push(`</${list}>`); out.push(`<${t}>`); list = t; } out.push(`<li>${inline(m[1])}</li>`); }
    else if ((m = line.match(/^>\s?(.*)/))) out.push(`<blockquote>${inline(m[1])}</blockquote>`);
    else if (line.trim()) { list && out.push(`</${list}>`); list = null; out.push(`<p>${inline(line)}</p>`); }
  }
  list && out.push(`</${list}>`);
  return out.join("");
}

/* ---------- orb ---------- */
function orbLoop(s) {
  const c = $("#orb"), g = c.getContext("2d");
  const draw = () => {
    if (!state.session) { g.clearRect(0, 0, c.width, c.height); idleOrb(g, c); return; }
    const out = s.getOutputVolume?.() || 0, inp = s.getInputVolume?.() || 0;
    const r = 58 + out * 60 + inp * 25;
    g.clearRect(0, 0, c.width, c.height);
    const grad = g.createRadialGradient(120, 120, 10, 120, 120, r);
    grad.addColorStop(0, "#9b6bff"); grad.addColorStop(.6, "#5b8cff"); grad.addColorStop(1, "rgba(91,140,255,0)");
    g.fillStyle = grad; g.beginPath(); g.arc(120, 120, r, 0, Math.PI * 2); g.fill();
    requestAnimationFrame(draw);
  };
  draw();
}
function idleOrb(g, c) {
  const grad = g.createRadialGradient(120, 120, 10, 120, 120, 60);
  grad.addColorStop(0, "#3a3f55"); grad.addColorStop(1, "rgba(58,63,85,0)");
  g.fillStyle = grad; g.beginPath(); g.arc(120, 120, 60, 0, Math.PI * 2); g.fill();
}
idleOrb($("#orb").getContext("2d"), $("#orb"));
boot();
