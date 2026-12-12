import { requireAuth, readDoc } from "./_lib.js";
export default async function handler(req, res) {
  if (!requireAuth(req, res)) return;
  const text = await readDoc(String(req.query.id || ""));
  if (text == null) return res.status(404).json({ error: "not found" });
  res.json({ id: req.query.id, text });
}
