"""Keep one Hermes webhook route in sync with the plugin's settings (Settings > Plugins > fish-webhook-relay).

The settings live in ``plugins.entries.fish-webhook-relay.settings`` (config.yaml) and the signing secret
in the profile's ``.env``; both are edited from the Hermes UI. This module turns them into a route in the
profile's ``webhook_subscriptions.json``, the same store ``hermes webhook subscribe`` and the Webhooks
page use. The webhook adapter hot-reloads that file on every request, so UI edits apply without a restart.

Ownership: the route carries ``managed_by: fish-webhook-relay``. A route with the same name that the plugin
did not create is never overwritten or removed.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Callable, Optional

logger = logging.getLogger("plugins.fish_webhook_relay")

PLUGIN_ID = "fish-webhook-relay"
SECRET_ENV = "FISH_WEBHOOK_SECRET"
DEFAULTS: dict[str, Any] = {
    "route_name": "fish-calls",
    "deliver_to": "log",
    "chat_id": "",
    "prompt": ("My AI assistant just finished a call.\nSummary: {analysis.summary}\n"
               "Send me a short recap and anything I need to do next."),
    "summary_only": True,
    "tunnel_enabled": False,
    "relay_port": 0,
    "relay_host": "127.0.0.1",
    "devtunnel_id": "hermes-fish",
}
MANAGED_KEYS = ("description", "events", "secret", "prompt", "skills", "deliver", "deliver_extra",
                "signature", "filters", "managed_by")

_get_config: Optional[Callable[[str, Any], Any]] = None


def bind(get_config: Callable[[str, Any], Any]) -> None:
    """Called from ``register(ctx)`` with ``ctx.get_config``."""
    global _get_config
    _get_config = get_config


def setting(key: str) -> Any:
    default = DEFAULTS.get(key)
    if _get_config is None:
        return default
    try:
        value = _get_config(key, default)
    except Exception:
        return default
    return default if value is None else value


def read_secret() -> str:
    try:
        from hermes_cli.config import get_env_value_prefer_dotenv
        return (get_env_value_prefer_dotenv(SECRET_ENV) or "").strip()
    except Exception:
        return ""


def desired_route(secret: str) -> dict:
    deliver = str(setting("deliver_to") or "log")
    route: dict[str, Any] = {
        "description": "Fish Audio Agents post-call webhook. Managed by the fish-webhook-relay plugin; "
                       "edit it in Settings > Plugins.",
        "events": [],
        "secret": secret,
        "prompt": str(setting("prompt") or DEFAULTS["prompt"]),
        "skills": [],
        "deliver": deliver,
        "signature": "generic",
        "managed_by": PLUGIN_ID,
    }
    chat_id = str(setting("chat_id") or "").strip()
    if chat_id and deliver != "log":
        route["deliver_extra"] = {"chat_id": chat_id}
    if setting("summary_only") is not False:
        # Fish sends call.ended first (no transcript or summary), then call.analyzed.
        # ``payload.event``, not ``event``: a bare ``event`` field means Hermes' header-derived event type.
        route["filters"] = [{"field": "payload.event", "equals": "call.analyzed"}]
    return route


def _same(existing: dict, wanted: dict) -> bool:
    return all(existing.get(k) == wanted.get(k) for k in MANAGED_KEYS)


def sync() -> str:
    """Create, update or remove the managed route. Returns a short status for the log."""
    from hermes_cli import webhook as wh  # owns the store's lock + 0600 atomic writes

    name = str(setting("route_name") or DEFAULTS["route_name"]).strip()
    secret = read_secret()
    result = {"status": "unchanged"}

    def mutate(subs: dict) -> None:
        # Drop routes this plugin created under an old name.
        for other in [k for k, v in subs.items() if k != name and isinstance(v, dict)
                      and v.get("managed_by") == PLUGIN_ID]:
            del subs[other]
            result["status"] = f"removed old route {other}"
        current = subs.get(name)
        if current is not None and (not isinstance(current, dict) or current.get("managed_by") != PLUGIN_ID):
            result["status"] = f"route '{name}' exists and isn't managed by this plugin; left alone"
            return
        if not secret:
            if current is not None:
                del subs[name]
                result["status"] = f"removed '{name}' (no signing secret set)"
            else:
                result["status"] = "waiting for a signing secret"
            return
        wanted = desired_route(secret)
        if current is not None and _same(current, wanted):
            return
        merged = dict(current or {})
        for key in MANAGED_KEYS:
            merged.pop(key, None)
        merged.update(wanted)  # keeps `enabled`, `created_at` and any hand-added keys
        merged.setdefault("created_at", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        subs[name] = merged
        result["status"] = f"{'updated' if current else 'created'} route '{name}'"

    with wh._subscriptions_lock():
        subs = wh._load_subscriptions_unlocked()
        before = repr(subs)
        mutate(subs)
        if repr(subs) != before:
            wh._save_subscriptions_unlocked(subs)
    return result["status"]


_last_status: Optional[str] = None


def sync_and_log() -> None:
    global _last_status
    try:
        status = sync()
    except Exception as exc:
        status = f"sync failed: {exc}"
    if status != _last_status and status != "unchanged":
        logger.info("[fish-relay] %s", status)
        _last_status = status
