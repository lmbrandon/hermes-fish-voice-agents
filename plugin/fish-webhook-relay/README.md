# fish-webhook-relay

Gives Fish Audio voice agents a line to Hermes, in every profile:

- **Mid-call tools** (`tools.py`): `POST /tools/ask` (ask Hermes anything), `/tools/agenda` (read one Google Calendar, spoken summary + JSON events), `/tools/calendar` (book one event). Each runs one Hermes turn through the gateway's OpenAI-compatible API server (`/v1/chat/completions`, which waits for the answer) and returns `{"answer": "..."}` for the voice agent to say. Every request needs `Authorization: Bearer <FISH_TOOL_TOKEN>` (Fish's Bearer header kind, stored write-only; `X-Tool-Token` also accepted); phone requests to `/tools/ask` must come from a number in `allowed_callers` when it's set.
- **Persistent Microsoft Dev Tunnel** (`tunnel.py`): one switch, same public URL every time (`https://<id>-8645.<region>.devtunnels.ms`). Log in once with `devtunnel user login -g -d`.
- **Optional after-call recap** (`relay.py` + `managed_route.py`): Fish signs post-call webhooks with `X-Fish-Webhook-Signature: t=<ts>,v1=<hex HMAC-SHA256 of "<ts>.<body>">`, the same MAC as Hermes' generic V2 scheme under other header names. The relay renames the headers, maps `X-Fish-Webhook-Id` to `X-Request-ID`, and forwards the raw body; Hermes verifies the secret and the 5-minute window. Requests without a Fish signature pass through untouched.

The relay listens on webhook port + 1 (127.0.0.1:8645 by default) and starts when the gateway's webhook platform connects.

**Setup:** see `skills/connect-fish-agents/SKILL.md` (also the skill `fish-webhook-relay:connect-fish-agents`). Needs `API_SERVER_KEY` set for the gateway (Hermes API server on) and webhooks enabled.

**Settings** (Plugins → fish-webhook-relay → gear, from `config_schema` in plugin.yaml): tunnel switch and ID; tool token (`FISH_TOOL_TOKEN`), Fish API key, your name, caller allowlist, calendar name, time zone, answering profile; optional recap: signing secret (`FISH_WEBHOOK_SECRET`), destination, chat ID, prompt. Env fallbacks for ports: `FISH_RELAY_PORT`, `FISH_RELAY_HOST`, `FISH_RELAY_TARGET_PORT`, `FISH_RELAY_TARGET_HOST`.

**Install:** copy this folder into `~/.hermes/plugins/` (or a profile's `plugins/`) and `hermes plugins enable fish-webhook-relay`.

**UI:** `desktop/plugin.js` registers Settings ▸ Plugins ▸ Fish Audio relay (status dots, tunnel switch, copyable tool URLs, last tool call, optional recap secret); its backend is `dashboard/plugin_api.py` (`/status`, `/secret`, `/tunnel`). The gateway half (`relay.py` control loop, every 3 s) syncs the recap route, runs the tunnel and writes `plugin-data/fish-webhook-relay/status.json`.

**Multiplexed gateways** (hosted Hermes): `profiles_sync.py` runs one relay/tunnel for all profiles and writes each profile's recap route (`<name>-<profile>`) into the default store.

**Tests:** `python tests/settings_check.py` (settings → managed route → signed request, throwaway HERMES_HOME) and `python tests/e2e_check.py` (real `WebhookAdapter`: valid Fish signature accepted; wrong secret, stale timestamp, malformed header, missing signature, smuggled V2 headers and tampered body rejected), with the Hermes venv. `tests/multiplex_check.py` starts a real tunnel: set a throwaway `devtunnel_id` in it before running, or it takes over your live tunnel.
