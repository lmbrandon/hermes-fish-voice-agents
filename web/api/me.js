import { isAuthed, listDocs } from "./_lib.js";
import { voices } from "./_voices.js";
export default async function handler(req, res) {
  if (!isAuthed(req)) return res.status(401).json({ authed: false });
  res.json({ authed: true, owner: process.env.OWNER_NAME || "you", docs: await listDocs(), voices: voices(),
             agentConfigured: Boolean(process.env.FISH_API_KEY && process.env.FISH_AGENT_ID) });
}
