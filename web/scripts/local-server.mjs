#!/usr/bin/env node
// Minimal local runner (no Vercel login needed): serves public/ and maps /api/<name> to api/<name>.js.
// Usage: SITE_PASSWORD=... FISH_API_KEY=... FISH_AGENT_ID=... node scripts/local-server.mjs  (http://localhost:3000)
import http from "node:http";
import fs from "node:fs/promises";
import path from "node:path";
import { pathToFileURL } from "node:url";

const root = process.cwd(), port = Number(process.env.PORT || 3000);
const types = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml" };

http.createServer(async (req, res) => {
  const url = new URL(req.url, "http://x");
  res.status = c => ((res.statusCode = c), res);
  res.json = o => (res.setHeader("Content-Type", "application/json"), res.end(JSON.stringify(o)));
  res.send = b => res.end(b);
  if (url.pathname.startsWith("/api/")) {
    const name = url.pathname.slice(5).replace(/[^a-z0-9-]/gi, "");
    let raw = ""; for await (const c of req) raw += c;
    try { req.body = raw ? JSON.parse(raw) : {}; } catch { req.body = {}; }
    req.query = Object.fromEntries(url.searchParams);
    try { const mod = await import(pathToFileURL(path.join(root, "api", name + ".js"))); return await mod.default(req, res); }
    catch (e) { console.error(e); return res.status(404).json({ error: "no such api" }); }
  }
  const file = path.join(root, "public", url.pathname === "/" ? "index.html" : path.normalize(url.pathname));
  try { const body = await fs.readFile(file); res.setHeader("Content-Type", types[path.extname(file)] || "application/octet-stream"); res.end(body); }
  catch { res.statusCode = 404; res.end("not found"); }
}).listen(port, () => console.log(`Voice OS on http://localhost:${port}`));
