// Exchanges the server-side Fish API key for a one-call session token. The key never reaches the browser.
import { requireAuth } from "./_lib.js";
import { voices } from "./_voices.js";

export default async function handler(req, res) {
  if (req.method !== "POST") return res.status(405).json({ error: "POST only" });
  if (!requireAuth(req, res)) return;
  const key = process.env.FISH_API_KEY, agent = process.env.FISH_AGENT_ID;
  if (!key || !agent) return res.status(500).json({ error: "Set FISH_API_KEY and FISH_AGENT_ID" });
  // Only voices from the picker list can be requested (needs "voice_id" in the agent's overrides_allowed).
  const wanted = String((req.body && req.body.voice) || "default");
  const voice = voices().find(v => v.id === wanted && v.id !== "default");
  const upstream = await fetch("https://api.fish.audio/v1/agent/sessions", {
    method: "POST",
    headers: { Authorization: `Bearer ${key}`, "Content-Type": "application/json" },
    body: JSON.stringify({
      agent_id: agent,
      end_user_id: "owner",
      name: "Voice OS (web)",
      timezone: process.env.TIMEZONE || "UTC",
      tool_events: true,
      dynamic_variables: { owner: process.env.OWNER_NAME || "the owner" },
      ...(voice ? { overrides: { voice_id: voice.id } } : {}),
    }),
  });
  const body = await upstream.text();
  if (!upstream.ok) {
    console.error("fish session failed", upstream.status, body.slice(0, 300));
    return res.status(502).json({ error: "session_unavailable", status: upstream.status });
  }
  res.setHeader("Content-Type", "application/json");
  res.send(body);
}
