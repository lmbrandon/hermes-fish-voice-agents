"""Fish Audio -> Hermes webhook relay.

Fish Audio signs post-call webhooks as::

    X-Fish-Webhook-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256 of "<t>.<raw body>">

Hermes' generic V2 webhook scheme is the same MAC under different headers::

    X-Webhook-Timestamp: <unix seconds>
    X-Webhook-Signature-V2: <hex HMAC-SHA256 of "<timestamp>.<raw body>">

So the relay only renames headers and forwards the raw body unchanged. It never sees or needs the
secret: the Hermes webhook adapter still verifies the signature, the 5-minute replay window and the
route's secret. Requests without a Fish signature are forwarded untouched, so one public tunnel can
serve every route (for example Fish webhook *tools* that authenticate with ``X-Gitlab-Token``).
"""
from __future__ import annotations

import logging
import os
import re
from typing import Mapping, Optional

logger = logging.getLogger("plugins.fish_webhook_relay")

FISH_SIGNATURE = "X-Fish-Webhook-Signature"
FISH_EVENT_ID = "X-Fish-Webhook-Id"
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_DIGITS = re.compile(r"^\d+$")
# Hop-by-hop and length headers are rebuilt by the client; signature families other than Fish's are
# passed through untouched so a non-Fish caller keeps its own auth.
_DROP = {"host", "content-length", "transfer-encoding", "connection", "keep-alive", "accept-encoding"}

# port -> aiohttp AppRunner, so a gateway reconnect never double-binds the relay.
_RUNNERS: dict[int, object] = {}
_TASKS: list = []
_MULTIPLEX = False
_PROFILE_PREFIX = re.compile(r"^/p/[A-Za-z0-9_.-]+(/webhooks/.*)$")


def parse_fish_signature(value: str) -> Optional[tuple[str, str]]:
    """Return ``(timestamp, hex_mac)`` from a Fish signature header, or None when malformed."""
    parts: dict[str, str] = {}
    for element in (value or "").split(","):
        key, sep, val = element.strip().partition("=")
        if sep and key in ("t", "v1") and key not in parts:
            parts[key] = val.strip()
    timestamp, mac = parts.get("t", ""), parts.get("v1", "").lower()
    if not _DIGITS.match(timestamp) or not _HEX64.match(mac):
        return None
    return timestamp, mac


def translate_headers(headers: Mapping[str, str]) -> tuple[dict[str, str], bool]:
    """Headers to forward to Hermes, and whether a Fish signature was translated.

    A malformed Fish signature is forwarded with no Hermes signature at all, so Hermes rejects it
    (fail closed) instead of the relay guessing.
    """
    fish_value = next((v for k, v in headers.items() if k.lower() == FISH_SIGNATURE.lower()), None)
    # With a Fish signature present, any caller-supplied generic headers are dropped so they can't be
    # smuggled in beside it; the only V2 pair Hermes sees is the one translated from Fish's header.
    generic = {"x-webhook-signature-v2", "x-webhook-timestamp", "x-webhook-signature"}
    out = {name: value for name, value in headers.items()
           if name.lower() not in _DROP and name.lower() != FISH_SIGNATURE.lower()
           and not (fish_value is not None and name.lower() in generic)}
    if fish_value is None:
        return out, False
    parsed = parse_fish_signature(fish_value)
    if parsed:
        out["X-Webhook-Timestamp"], out["X-Webhook-Signature-V2"] = parsed
    event_id = next((v for k, v in headers.items() if k.lower() == FISH_EVENT_ID.lower()), "")
    if event_id and not any(k.lower() == "x-request-id" for k in out):
        out["X-Request-ID"] = event_id  # Hermes de-duplicates retries by this id
    return out, bool(parsed)


def relay_settings(adapter) -> tuple[str, int, str, int]:
    """(relay_host, relay_port, target_host, target_port) from env, falling back to the adapter."""
    target_port = int(os.environ.get("FISH_RELAY_TARGET_PORT") or getattr(adapter, "_port", 0) or 8644)
    adapter_host = getattr(adapter, "_host", None)
    target_host = os.environ.get("FISH_RELAY_TARGET_HOST") or (
        "127.0.0.1" if adapter_host in (None, "", "0.0.0.0", "::") else adapter_host)
    mr = _managed()
    ui_host = str(mr.setting("relay_host") or "").strip() if mr else ""
    ui_port = int(mr.setting("relay_port") or 0) if mr else 0
    relay_host = ui_host or os.environ.get("FISH_RELAY_HOST") or "127.0.0.1"
    relay_port = ui_port or int(os.environ.get("FISH_RELAY_PORT") or target_port + 1)
    return relay_host, relay_port, target_host, target_port


def _plugin_modules():
    """(managed_route, tunnel, status) when running as the installed plugin; Nones in standalone tests."""
    try:
        from . import managed_route, status, tunnel
        return managed_route, tunnel, status
    except ImportError:
        return None, None, None


def _managed():
    return _plugin_modules()[0]


async def _sync_route() -> None:
    import asyncio
    mr = _managed()
    if mr is not None:
        await asyncio.to_thread(mr.sync_and_log)


async def _control_loop(relay_host: str, relay_port: int, target_port: int, multiplex: bool = False,
                        interval: float = 3.0) -> None:
    """Every few seconds: apply settings to the webhook route(s) and the tunnel, and publish status."""
    import asyncio
    mr, tn, st = _plugin_modules()
    if mr is None:
        return
    relay_info = {"running": True, "host": relay_host, "port": relay_port, "webhook_port": target_port, "error": ""}
    while True:
        try:
            if multiplex:
                from . import profiles_sync as ps
                views = await asyncio.to_thread(ps.served_profiles)
                route_status = await asyncio.to_thread(ps.sync_routes, views)
                enabled, tunnel_id = ps.tunnel_request(views)
                await tn.TUNNEL.reconcile(enabled, tunnel_id, relay_port)
                await asyncio.to_thread(ps.publish_status, views, route_status, relay_info, dict(tn.TUNNEL.state))
            else:
                await _sync_route()
                await tn.TUNNEL.reconcile(bool(mr.setting("tunnel_enabled")),
                                          str(mr.setting("devtunnel_id") or "hermes-fish"), relay_port)
                name = str(mr.setting("route_name") or "fish-calls")
                await asyncio.to_thread(st.update, relay=relay_info,
                                        route={"name": name, "path": f"/webhooks/{name}",
                                               "status": mr._last_status or "", "secret_set": bool(mr.read_secret())})
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # never let one bad tick stop the loop
            logger.warning("[fish-relay] control loop: %s", exc)
        await asyncio.sleep(interval)


def _record_event(path: str, body: bytes, status_code: int, translated: bool) -> None:
    st = _plugin_modules()[2]
    if st is None:
        return
    import json, time
    try:
        event = str(json.loads(body or b"{}").get("event") or "")
    except Exception:
        event = ""
    try:
        st.update(last_event={"at": time.time(), "path": path, "status": status_code, "event": event,
                              "fish_signed": translated})
    except Exception:
        pass


def build_app(target_base: str, max_body: int = 1_048_576):
    from aiohttp import ClientSession, ClientTimeout, web

    async def health(_request):
        return web.json_response({"status": "ok", "relay": "fish-webhook-relay", "target": target_base})

    async def forward(request: web.Request):
        if request.method != "POST":
            return web.json_response({"error": "POST only"}, status=405)
        body = await request.read()
        if not _MULTIPLEX:
            await _sync_route()  # pick up any change made in the settings before Hermes checks it
        headers, translated = translate_headers(request.headers)
        path_qs = request.rel_url.raw_path_qs
        if _MULTIPLEX and (m := _PROFILE_PREFIX.match(path_qs)):
            path_qs = m.group(1)  # older /p/<profile>/webhooks/... URLs: managed routes are default-bound now
        url = target_base + path_qs
        try:
            async with ClientSession(timeout=ClientTimeout(total=30)) as session:
                async with session.post(url, data=body, headers=headers) as resp:
                    payload = await resp.read()
                    logger.info("[fish-relay] %s -> %s (%s) fish_signature=%s", request.rel_url.path,
                                resp.status, url, translated)
                    _record_event(request.rel_url.path, body, resp.status, translated)
                    return web.Response(status=resp.status, body=payload,
                                        content_type=resp.content_type or "application/json")
        except Exception as exc:  # Hermes down: 502 so Fish retries on its schedule
            logger.warning("[fish-relay] forward to %s failed: %s", url, exc)
            _record_event(request.rel_url.path, body, 502, translated)
            return web.json_response({"error": "Hermes webhook listener unreachable"}, status=502)

    app = web.Application(client_max_size=max_body)
    app.router.add_get("/fish-relay/health", health)
    try:  # mid-call tools (/tools/ask, /tools/calendar); see tools.py
        from . import tools
    except ImportError:
        tools = None
    if tools is not None:
        tools.build_routes(app)
    app.router.add_route("*", "/{tail:.*}", forward)
    return app


async def start_relay(adapter) -> None:
    import asyncio
    import atexit
    from aiohttp import web
    relay_host, relay_port, target_host, target_port = relay_settings(adapter)
    if relay_port in _RUNNERS:
        return
    target = f"http://{'[' + target_host + ']' if ':' in target_host else target_host}:{target_port}"
    runner = web.AppRunner(build_app(target, int(getattr(adapter, "_max_body_bytes", 1_048_576))))
    await runner.setup()
    st = _plugin_modules()[2]
    try:
        await web.TCPSite(runner, relay_host, relay_port).start()
    except OSError as exc:
        await runner.cleanup()
        logger.error("[fish-relay] could not bind %s:%d (%s). Change 'Relay port' in the plugin settings.",
                     relay_host, relay_port, exc)
        if st is not None:
            st.update(relay={"running": False, "port": relay_port, "error": f"Port {relay_port} is in use: {exc}"})
        return
    _RUNNERS[relay_port] = runner
    tn = _plugin_modules()[1]
    if st is not None:
        st.update(relay={"running": True, "host": relay_host, "port": relay_port, "webhook_port": target_port,
                         "error": ""}, last_event={})
    multiplex = False
    try:
        from . import profiles_sync
        multiplex = profiles_sync.multiplexing(adapter)
    except ImportError:
        pass
    global _MULTIPLEX
    _MULTIPLEX = multiplex
    _TASKS.append(asyncio.get_running_loop().create_task(
        _control_loop(relay_host, relay_port, target_port, multiplex)))
    logger.info("[fish-relay] listening on %s:%d -> %s (%s)", relay_host, relay_port, target,
                "all profiles" if multiplex else "this profile")


async def stop_all() -> None:
    """Tests and shutdown: stop the control loop, the tunnel and the relay."""
    for task in _TASKS:
        task.cancel()
    _TASKS.clear()
    tn = _plugin_modules()[1]
    if tn is not None:
        await tn.TUNNEL.stop()
    for port, runner in list(_RUNNERS.items()):
        await runner.cleanup()
        _RUNNERS.pop(port, None)
