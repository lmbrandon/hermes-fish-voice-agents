import { checkPassword, setAuthCookie } from "./_lib.js";

export default async function handler(req, res) {
  if (req.method !== "POST") return res.status(405).json({ error: "POST only" });
  const password = (req.body && req.body.password) || "";
  if (!checkPassword(password)) {
    await new Promise(r => setTimeout(r, 600)); // slow down guessing
    return res.status(401).json({ error: "Wrong password" });
  }
  setAuthCookie(res);
  res.json({ ok: true });
}
