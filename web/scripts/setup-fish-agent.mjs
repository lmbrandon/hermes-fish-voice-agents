#!/usr/bin/env node
// Creates (or updates) the Fish Audio tools and two agents for this demo, then publishes them:
//   * "Voice OS (web)"  : client tools that drive the page + webhook tools that ask Hermes
//   * "My AI (phone)"   : the same Hermes tools for phone calls
// Usage: FISH_API_KEY=... RELAY_URL=https://<your-tunnel> FISH_TOOL_TOKEN=... [FISH_VOICE_ID=...] [OWNER_NAME=...]
//        node scripts/setup-fish-agent.mjs
const API = "https://api.fish.audio/v1/agent";
const { FISH_API_KEY, RELAY_URL, FISH_TOOL_TOKEN, FISH_VOICE_ID, OWNER_NAME = "the owner", ONLY } = process.env;
if (!FISH_API_KEY || !RELAY_URL || !FISH_TOOL_TOKEN) {
  console.error("Set FISH_API_KEY, RELAY_URL and FISH_TOOL_TOKEN."); process.exit(1);
}
const relay = RELAY_URL.replace(/\/$/, "");

async function api(method, path, body) {
  const r = await fetch(API + path, { method, headers: { Authorization: `Bearer ${FISH_API_KEY}`, "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined });
  const text = await r.text();
  if (!r.ok) throw new Error(`${method} ${path} -> ${r.status}: ${text.slice(0, 500)}`);
  return text ? JSON.parse(text) : {};
}
const items = d => d.items || d.data || d.tools || d.agents || (Array.isArray(d) ? d : []);

// The tool token goes in a Bearer header: Fish stores Bearer/Basic values write-only (never returned by the
// API or shown in the console), unlike custom headers.
const headers = [
  { name: "Authorization", value: `Bearer ${FISH_TOOL_TOKEN}`, kind: "authorization_bearer" },
  { name: "X-Tunnel-Skip-AntiPhishing-Page", value: "true", kind: "custom" },
];
const webhook = (name, description, path, properties, required, body, timeout = 240) => ({
  tool_type: "webhook", name, description, method: "POST", url: relay + path, content_type: "application/json",
  parameters: { type: "object", properties, required, additionalProperties: false }, parameter_mode: "strict",
  body_template: JSON.stringify(body), headers, execution_mode: "background", timeout_seconds: timeout,
  error_handling: "passthrough",
});
const client = (name, description, properties, required) => ({
  tool_type: "client", name, description, parameters: { type: "object", properties, required, additionalProperties: false },
  parameter_mode: "strict", expects_response: true, timeout_seconds: 20,
});

const q = { question: { type: "string", minLength: 1, description: "The full request for Hermes, in the owner's words, with every detail needed." } };
const cal = {
  title: { type: "string", minLength: 1, description: "Event title, e.g. 'Call with Sarah'." },
  start: { type: "string", minLength: 1, description: "Day and time as said, e.g. 'Thursday at 2 PM'." },
  duration_minutes: { type: "integer", minimum: 5, maximum: 600, default: 30, description: "Length in minutes." },
  notes: { type: "string", default: "", description: "Optional notes." },
};
const range = { range: { type: "string", enum: ["today", "tomorrow", "this_week", "next_week"], description: "Which days to show." } };
const sid = "{{system.session_id}}";

const TOOLS = {
  open_section: client("open_section", "Switch the Voice OS screen to a section. Call it whenever the user asks to go somewhere.",
    { section: { type: "string", enum: ["home", "marketing", "calendar", "hermes"] } }, ["section"]),
  open_document: client("open_document", "Open a marketing document on screen and get its full text. Use for questions like 'what's my avatar', 'what's our offer', 'our positioning'.",
    { doc: { type: "string", enum: ["avatar", "offer", "positioning"] } }, ["doc"]),
  highlight_text: client("highlight_text", "Highlight a short exact phrase in the open document while you talk about it.",
    { text: { type: "string", minLength: 3, description: "An exact phrase copied from the document text, under 12 words." } }, ["text"]),
  ask_hermes: webhook("ask_hermes", "Ask Hermes, the owner's AI agent with real tools (email, files, research, memory, projects), to look something up or do a task. Use for anything you can't answer from the screen.",
    "/tools/ask", q, ["question"], { question: "{{question}}", channel: "web", session_id: sid }),
  get_agenda: webhook("get_agenda", "Show the owner's Google Calendar on screen and get a spoken summary. Use when asked about the calendar or schedule.",
    "/tools/agenda", range, ["range"], { range: "{{range}}", channel: "web", session_id: sid }),
  add_to_calendar: webhook("add_to_calendar", "Put one event on the owner's Google Calendar. Confirm title, day and time with the user first.",
    "/tools/calendar", cal, ["title", "start"], { title: "{{title}}", start: "{{start}}", duration_minutes: "{{duration_minutes}}", notes: "{{notes}}", channel: "web", session_id: sid }),
  ask_hermes_phone: webhook("ask_hermes_phone", "Ask Hermes, the owner's AI agent with real tools, to look something up or do a task for the caller.",
    "/tools/ask", q, ["question"], { question: "{{question}}", channel: "phone", caller_number: "{{system.caller_number}}", session_id: sid }),
  add_to_calendar_phone: webhook("add_to_calendar_phone", "Put one event on the owner's Google Calendar. Confirm title, day and time first.",
    "/tools/calendar", cal, ["title", "start"], { title: "{{title}}", start: "{{start}}", duration_minutes: "{{duration_minutes}}", notes: "{{notes}}", channel: "phone", caller_number: "{{system.caller_number}}", session_id: sid }),
};
// duration_minutes is a number: put it outside quotes in the body.
for (const k of ["add_to_calendar", "add_to_calendar_phone"])
  TOOLS[k].body_template = TOOLS[k].body_template.replace('"{{duration_minutes}}"', "{{duration_minutes}}");

const WEB_PROMPT = `You are ${OWNER_NAME}'s AI operating system: a voice that runs the screen ${OWNER_NAME} is looking at. You are talking with ${OWNER_NAME}.
Screen sections: home, marketing (documents: avatar, offer, positioning), calendar, hermes.
How you work:
- When asked to go somewhere, call open_section right away, then say one short line.
- For a marketing question, call open_document, read the text you get back, then answer in two or three spoken sentences. While you explain, call highlight_text on the exact phrase you're talking about.
- For the calendar, call get_agenda. It takes a little while: say you're pulling it up, keep chatting naturally, and give the summary when it arrives.
- To book something, confirm title, day and time, then call add_to_calendar.
- For anything else (email, files, research, projects, what ${OWNER_NAME} worked on), call ask_hermes with a complete question. Say Hermes is on it, then share the answer when it arrives.
Style: warm, quick, conversational, like a sharp chief of staff. Short replies. No lists or markdown out loud. Never invent calendar or Hermes results.`;
const PHONE_PROMPT = `You are ${OWNER_NAME}'s personal AI assistant on the phone. ${OWNER_NAME} is usually the caller.
- For anything that needs real information or action (calendar, email, files, research, projects), call ask_hermes_phone with a complete question. Say you're checking, keep the conversation going, and share the answer when it arrives.
- To book something, confirm title, day and time, then call add_to_calendar_phone.
- If someone else calls, take a message: their name, number and what they need.
Style: friendly and brief. Read numbers back in small groups. If the caller corrects themselves, go with the latest version.`;

async function upsertTool(existing, spec) {
  const found = existing.find(t => t.name === spec.name);
  if (found) {
    const { tool_type, ...patch } = spec;
    await api("PATCH", `/tools/${found.tool_id || found.id}`, patch);
    return found.tool_id || found.id;
  }
  const made = await api("POST", "/tools", spec);
  return made.tool_id || made.id;
}
async function upsertAgent(existing, name, prompt, firstMessage, toolIds) {
  const config = { prompt: { system_prompt: prompt, first_message_mode: "fixed", first_message: firstMessage },
                   tools: { enabled: true, tool_ids: toolIds } };
  if (FISH_VOICE_ID) config.voice = { voice_id: FISH_VOICE_ID };
  let a = existing.find(x => x.name === name);
  let id = a && (a.agent_id || a.id);
  if (id) await api("PATCH", `/agents/${id}/config`, config);
  else id = (await api("POST", "/agents", { name, config })).agent_id;
  await api("POST", `/agents/${id}/publish`);
  if (name.includes("(web)")) await api("PATCH", `/agents/${id}`, { overrides_allowed: ["voice_id"] }); // voice picker
  return id;
}

const tools = items(await api("GET", "/tools"));
const ids = {};
for (const [k, spec] of Object.entries(TOOLS)) { ids[k] = await upsertTool(tools, spec); console.log("tool", k, ids[k]); }
const agents = items(await api("GET", "/agents"));
const result = {};
if (!ONLY || ONLY === "web")
  result.web = await upsertAgent(agents, "Voice OS (web)", WEB_PROMPT, `Hey ${OWNER_NAME}. Where do you want to start?`,
    ["open_section", "open_document", "highlight_text", "ask_hermes", "get_agenda", "add_to_calendar"].map(k => ids[k]));
if (!ONLY || ONLY === "phone")
  result.phone = await upsertAgent(agents, "My AI (phone)", PHONE_PROMPT, `Hey, this is ${OWNER_NAME}'s AI assistant. What can I do for you?`,
    ["ask_hermes_phone", "add_to_calendar_phone"].map(k => ids[k]));
console.log("\nPublished:", result);
console.log("Set FISH_AGENT_ID to the web agent id in Vercel. Bind a phone number to the phone agent in the Fish console.");
