import { clearAuthCookie } from "./_lib.js";
export default function handler(req, res) {
  clearAuthCookie(res);
  res.json({ ok: true });
}
