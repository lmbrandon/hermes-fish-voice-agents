# Hermes × Fish Audio voice agents

Give your [Hermes Agent](https://github.com/NousResearch/hermes-agent) a voice. Call it on the phone or talk to it on a web page, and it does real work while it talks: answers questions with Hermes, reads your Google Calendar, books meetings.

The voice runs on **Fish Audio Live 3**, a full-duplex voice model: it keeps listening while it speaks, so it waits while you read out a phone number, keeps going when you say "yeah," and stops when you cut in.

👉 **Get a Fish Audio account: [fish.audio](https://fish.audio?fpr=awzeir&fp_sid=live3)**. Every account starts with a $5 trial balance (about 140 minutes of web conversation).

> Affiliate disclosure: the Fish Audio links in this repo are affiliate links. If you sign up through them, I may earn a commission at no extra cost to you.

## What's inside

| Folder | What it is |
|---|---|
| [`plugin/fish-webhook-relay`](plugin/fish-webhook-relay) | Hermes plugin. Mid-call tools for Fish agents (`/tools/ask`, `/tools/agenda`, `/tools/calendar`), a persistent Microsoft Dev Tunnel so Fish can reach your Hermes, and optional after-call recaps. |
| [`web`](web) | **Voice OS**, a password-protected demo site. A voice agent drives the page (opens sections, reads and highlights documents) and hands real work to Hermes. Deploys to Vercel. |

```
Phone call or web page ──> Fish Agent (Live 3)
                              │ webhook tools, background mode
                              ▼
                    your Dev Tunnel URL ──> fish-webhook-relay (Hermes plugin)
                                              └──> Hermes API server ──> your agent's tools
```

## Quick start

You need a running Hermes (gateway) and a [Fish Audio account](https://fish.audio?fpr=awzeir&fp_sid=live3).

1. **Install the plugin**
   ```bash
   cp -r plugin/fish-webhook-relay ~/.hermes/plugins/
   hermes plugins enable fish-webhook-relay
   hermes config set platforms.webhook.enabled true
   ```
2. **Turn on Hermes' API server** (the tools wait for your agent's answer through it). Add to `~/.hermes/.env`, then restart the gateway:
   ```bash
   API_SERVER_ENABLED=true
   API_SERVER_KEY=<a long random value>
   ```
3. **Settings** (Hermes ▸ Settings ▸ Plugins ▸ fish-webhook-relay ▸ gear): set a **Tool token** (any long random value), your name, your time zone, the Google Calendar to use and the phone number(s) allowed to ask Hermes. Hermes needs Google Calendar access for the calendar tools (Google Workspace skill or a calendar connector).
4. **Tunnel**: install the [Dev Tunnels CLI](https://learn.microsoft.com/azure/developer/dev-tunnels/get-started) (or let the plugin download it), log in once with `devtunnel user login -g -d`, then switch **Public tunnel** on. Your URL looks like `https://<id>-8645.<region>.devtunnels.ms` and stays the same.
5. **Create the Fish agents and tools** with one script (needs a Fish API key from fish.audio ▸ Agents ▸ API keys):
   ```bash
   cd web
   FISH_API_KEY=... RELAY_URL=https://<your-tunnel> FISH_TOOL_TOKEN=<tool token> OWNER_NAME=YourName \
     node scripts/setup-fish-agent.mjs
   ```
   It creates a web agent and a phone agent with all tools and publishes both.
6. **Call it**: in the Fish console, buy or import a number and bind it to the phone agent. For the web demo, see [`web/README.md`](web/README.md).

## Security

- Every tool request needs your tool token, sent by Fish as a Bearer header (`Authorization: Bearer ...`). Fish stores Bearer values write-only, so they never show up in the console or API. Without it the relay answers 401.
- On phone calls, "ask Hermes" only works for numbers you allowlist. Hermes has real tools, so keep the allowlist on.
- Your Fish API key stays on your server (the web demo creates sessions server-side).
- Point the calendar tools at a demo calendar when you record.

## Troubleshooting

- **devtunnel on Linux says "Couldn't find a valid ICU package"**: install `libicu` with your package manager, or put the ICU `.so` files in `<HERMES_HOME>/plugin-data/fish-webhook-relay/bin/lib/`.
- **Tool calls return 401**: the tool token in Fish doesn't match the plugin's.
- **"Hermes' API server isn't set up"**: `API_SERVER_KEY` isn't set for the gateway.
- **Web call sounds like a phone line**: Bluetooth headsets drop to low quality while their mic is on. Pick another microphone in the side panel.

Built for a YouTube walkthrough. Try Fish Agents here: **[fish.audio](https://fish.audio?fpr=awzeir&fp_sid=live3)**.

MIT license.
