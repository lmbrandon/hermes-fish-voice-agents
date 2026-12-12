// Shared helpers for the serverless functions: password cookie + content files.
import crypto from "node:crypto";
import fs from "node:fs/promises";
import path from "node:path";

const COOKIE = "hvos_auth";

function expected() {
  const pw = process.env.SITE_PASSWORD || "";
  if (!pw) return "";
  return crypto.createHmac("sha256", pw).update("hermes-voice-os:v1").digest("hex");
}

export function isAuthed(req) {
  const want = expected();
  if (!want) return false; // no password configured = locked
  const raw = req.headers.cookie || "";
  const got = raw.split(/;\s*/).map(c => c.split("=")).find(([k]) => k === COOKIE)?.[1] || "";
  if (got.length !== want.length) return false;
  return crypto.timingSafeEqual(Buffer.from(got), Buffer.from(want));
}

export function setAuthCookie(res) {
  res.setHeader("Set-Cookie",
    `${COOKIE}=${expected()}; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=${60 * 60 * 24 * 7}`);
}

export function clearAuthCookie(res) {
  res.setHeader("Set-Cookie", `${COOKIE}=; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=0`);
}

export function checkPassword(given) {
  const pw = process.env.SITE_PASSWORD || "";
  if (!pw || typeof given !== "string") return false;
  const a = crypto.createHash("sha256").update(given).digest();
  const b = crypto.createHash("sha256").update(pw).digest();
  return crypto.timingSafeEqual(a, b);
}

export function requireAuth(req, res) {
  if (isAuthed(req)) return true;
  res.status(401).json({ error: "locked" });
  return false;
}

const CONTENT = path.join(process.cwd(), "content");

export async function listDocs() {
  const files = (await fs.readdir(CONTENT)).filter(f => f.endsWith(".md"));
  const docs = [];
  for (const f of files) {
    const text = await fs.readFile(path.join(CONTENT, f), "utf8");
    const meta = Object.fromEntries([...text.matchAll(/^(\w+):\s*(.+)$/gm)].slice(0, 6).map(m => [m[1], m[2]]));
    docs.push({ id: f.replace(/\.md$/, ""), title: meta.title || f, section: meta.section || "marketing",
                blurb: meta.blurb || "" });
  }
  return docs.sort((a, b) => a.title.localeCompare(b.title));
}

export async function readDoc(id) {
  if (!/^[a-z0-9-]+$/.test(id || "")) return null;
  try {
    const text = await fs.readFile(path.join(CONTENT, `${id}.md`), "utf8");
    return text.replace(/^---[\s\S]*?---\n/, "");
  } catch {
    return null;
  }
}
