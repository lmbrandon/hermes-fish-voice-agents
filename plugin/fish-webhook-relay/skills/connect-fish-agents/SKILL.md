---
name: connect-fish-agents
description: "Use when connecting Fish Audio Agents webhooks to Hermes."
---

# Connect Fish Audio Agents to Hermes

The `fish-webhook-relay` plugin gives a Fish Agent mid-call tools that talk to Hermes (ask anything, read the calendar, book events) over a persistent Microsoft Dev Tunnel, plus an optional after-call recap.

## Steps

Everything is on one page: **Settings ▸ Plugins ▸ Fish Audio relay** (plugin row → gear). The desktop half is opt-in: turn on the plugin's **Desktop** toggle in the Plugins dialog once.

1. **Webhooks on** (the relay starts with the webhook listener): single-profile gateway: `hermes config set platforms.webhook.enabled true`. Multiplexed gateway (hosted Hermes; `gateway.multiplex_profiles: true`): only the default profile's listener exists, so run `hermes -p default config set platforms.webhook.enabled true`. The running gateway applies it live ("started webhook").
2. **API server on**: the tools call `/v1/chat/completions`, so the gateway needs `API_SERVER_KEY` (hosted Hermes sets it in the gateway env; `API_SERVER_PORT` defaults to 8642).
3. **Tool token**: Agent settings ▸ Tool token (→ `FISH_TOOL_TOKEN` in the default profile `.env`). Also set your name, the calendar to use, time zone and the phone allowlist there.
4. **Tunnel**: log in once on the machine: `devtunnel user login -g -d` (GitHub device code). Then switch **Public tunnel** on. URL: `https://<devtunnel_id>-8645.<region>.devtunnels.ms`, the same every time.
5. **In Fish**: webhook tools, POST, execution mode **background** (timeout up to 300 s), headers `Authorization: Bearer <token>` (header kind `authorization_bearer`: Fish stores it write-only; custom header values are readable through the API) and custom `X-Tunnel-Skip-AntiPhishing-Page: true`; the relay still accepts `X-Tool-Token` from older setups, URLs `<tunnel>/tools/ask|agenda|calendar`. Phone tools pin `"channel": "phone"` and `"caller_number": "{{system.caller_number}}"` in the body template. The web demo's `scripts/setup-fish-agent.mjs` creates all of it through Fish's API.
6. **Test** from Fish's side: `POST https://api.fish.audio/v1/agent/tools/{id}/test` with body `{"arguments": {...}}`. The page shows the last tool call.

## Optional: after-call recap

Fish signs post-call webhooks with `X-Fish-Webhook-Signature: t=<ts>,v1=<hmac>`, the same HMAC as Hermes' generic V2 scheme under other header names; the relay renames the headers. Save an after-call signing secret (→ `FISH_WEBHOOK_SECRET`); the plugin then creates the `fish-calls` route. In Fish: Agent → Webhooks → Post-call → the URL the page shows, same secret, Publish. Responses: 200 = skipped `call.ended`, 202 = Hermes working, 404 = secret mismatch. Don't also create the route with `hermes webhook subscribe`.

## Pitfalls

- Hermes webhook routes answer 202 and work in the background, so they can't return an answer to a call. Mid-call answers go through the API server (`tools.py`).
- On camera, set `calendar_name` to a demo calendar. Otherwise Hermes reads every calendar (private events included), and a full week of all calendars took about 3 minutes.
- The server clock is UTC: "today" comes from the `timezone` setting.
- Fish passes tool output to the browser in tool events truncated at 4 KB; `/tools/agenda` keeps events compact (25 max).
- Dev Tunnels CLI on Debian without libicu dies with "Couldn't find a valid ICU package"; `DOTNET_SYSTEM_GLOBALIZATION_INVARIANT` doesn't help. Extract `libicu76` from deb.debian.org into `plugin-data/fish-webhook-relay/bin/lib/`; the plugin sets `LD_LIBRARY_PATH` itself.
- Plugin modules load once per gateway process: after editing relay.py/tools.py/tunnel.py restart the gateway (hosted: `s6-svc -r /run/hermes-service/gateway-default`). That kills an agent session running inside the gateway, so schedule it from a background process. After editing `dashboard/plugin_api.py`, restart the dashboard (hosted: `s6-svc -r /run/service/dashboard`).
- Page shows no tunnel address although the switch is on: the relay isn't running. Check `plugin-data/fish-webhook-relay/status.json`, whether the webhook listener is on in the right profile (default, when multiplexed), and the gateway log for `[fish-relay]`.
- In the hosted venv PyYAML isn't installed: read other profiles' config with `hermes_yaml`.
