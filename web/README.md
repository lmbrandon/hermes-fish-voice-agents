# Voice OS: talk to your website, and let Hermes do the work

A proof-of-concept "AI operating system" page. You don't click: you talk. A Fish Audio voice agent (Live 3, full duplex, so you can interrupt it mid-sentence) moves around the page for you and hands real work to [Hermes Agent](https://github.com/NousResearch/hermes-agent) running on your own machine.

- "Take me to marketing." The page switches sections (a **client tool**: JavaScript in this page that the agent calls).
- "What's my avatar?" It opens the doc, reads it, sums it up out loud, and highlights the lines it's talking about.
- "What does my calendar look like next week?" Hermes reads your Google Calendar; the week appears on screen.
- "Put a call with Sarah on Thursday at 2." Hermes books it.
- "Ask Hermes what I worked on yesterday." Anything else goes to your agent.
- The **Under the hood** panel shows every tool call live.
- Pick the agent's voice and your mic/speaker in the side panel. Voices live in `api/_voices.js` (or a `VOICES` env var).

Desktop-only demo; no mobile layout.

## How it fits together

```
Browser (this site) ── WebRTC ──> Fish Agent (Live 3)
   ▲  client tools: open_section, open_document, highlight_text
   │
Fish webhook tools (background mode) ──> your tunnel ──> fish-webhook-relay (Hermes plugin)
   ask_hermes / get_agenda / add_to_calendar          /tools/ask /tools/agenda /tools/calendar
                                                          └──> Hermes API server (/v1/chat/completions)
```

The site never talks to Hermes directly: Fish calls your relay, and the page draws the results from the SDK's tool events.

## Setup

1. **Hermes side**: install the `fish-webhook-relay` plugin (this repo's `plugin/fish-webhook-relay/` folder), turn on webhooks and Hermes' API server, set a tool token, and start the tunnel. See `../plugin/fish-webhook-relay/README.md`.
2. **Fish side**: [create a Fish Audio account](https://fish.audio?fpr=awzeir&fp_sid=live3) (affiliate link), create an API key at fish.audio > Agents > API keys, then:
   ```bash
   FISH_API_KEY=... RELAY_URL=https://<your-tunnel> FISH_TOOL_TOKEN=... OWNER_NAME=YourName \
   FISH_VOICE_ID=<optional cloned voice id> npm run setup:agent
   ```
   It creates the tools plus two agents (web + phone) and publishes them. Copy the web agent id.
3. **Deploy**: `npx vercel` (or `npm run deploy`), then set env vars in the Vercel project: `SITE_PASSWORD`, `FISH_API_KEY`, `FISH_AGENT_ID`, `OWNER_NAME`, `TIMEZONE`. Redeploy.
4. Open the site, enter the password, click **Start talking**.

Local run without Vercel: `SITE_PASSWORD=... FISH_API_KEY=... FISH_AGENT_ID=... node scripts/local-server.mjs`.

## Make it yours

Your documents are the Markdown files in `content/` (front matter: `title`, `section`, `blurb`). Add one, then add its id to the `open_document` enum in `scripts/setup-fish-agent.mjs` and re-run the setup.

## Security notes

- The page is locked behind `SITE_PASSWORD` (HttpOnly cookie). Sessions are created server-side, so your Fish API key never reaches the browser.
- Your relay requires the tool token on every tool call, sent as a Bearer header (Fish stores it write-only). The phone agent's "ask Hermes" tool only answers numbers in the plugin's `allowed_callers` setting.
- Hermes has real tools. Point the tools at a calendar meant for demos when you film, and keep the allowlist on.

MIT license.
