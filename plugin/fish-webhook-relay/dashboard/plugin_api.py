"""Backend for the fish-webhook-relay settings page (desktop half) at /api/plugins/fish-webhook-relay/.

GET  /status   everything the page shows: gateway/relay/tunnel state, the tool URLs for Fish, setup checks
POST /secret   {"value": "..."} saves the after-call signing secret; {} generates one and returns it once
POST /tunnel   {"enabled": true|false} switches the dev tunnel (the running gateway applies it within ~3 s)
GET  /profiles  the Hermes profiles on this machine, for the "profile that answers" picker
POST /profile  {"name": "..."} picks the profile that answers the tools (gives it an API server key if it has none)

Requests pass through the dashboard's sign-in and per-profile scoping like every plugin API.
"""
from __future__ import annotations

import json
import secrets
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, HTTPException

PLUGIN_ID = "fish-webhook-relay"
SECRET_ENV = "FISH_WEBHOOK_SECRET"
TOOL_TOKEN_ENV = "FISH_TOOL_TOKEN"
TOOLS = [("ask", "/tools/ask", "Ask Hermes anything"), ("agenda", "/tools/agenda", "Read the calendar"),
         ("calendar", "/tools/calendar", "Book an event")]
STALE_AFTER = 20  # seconds without a status heartbeat = gateway half not running

router = APIRouter()


def _home() -> Path:
    from hermes_constants import get_hermes_home
    return Path(get_hermes_home())


def _settings() -> dict[str, Any]:
    from hermes_cli.config import load_config_readonly
    from hermes_cli.plugins_state import _plugin_settings_entry
    entry = _plugin_settings_entry(load_config_readonly() or {}, PLUGIN_ID) or {}
    raw = entry.get("settings")
    return raw if isinstance(raw, dict) else {}


def _env(name: str) -> str:
    from hermes_cli.config import get_env_value_prefer_dotenv
    return (get_env_value_prefer_dotenv(name) or "").strip()


def _multiplexing() -> bool:
    """Hosted Hermes (and anyone with gateway.multiplex_profiles) runs one gateway for every profile."""
    import os
    raw = (os.environ.get("GATEWAY_MULTIPLEX_PROFILES") or "").strip().lower()
    if raw:
        return raw in ("1", "true", "yes", "on")
    cfg = _root_config()
    gw = cfg.get("gateway") if isinstance(cfg.get("gateway"), dict) else {}
    return bool(gw.get("multiplex_profiles"))


def _root_config() -> dict[str, Any]:
    try:
        try:
            import hermes_yaml as yaml
        except ImportError:
            import yaml
        from hermes_constants import get_default_hermes_root
        data = yaml.safe_load((Path(get_default_hermes_root()) / "config.yaml").read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _webhook_platform(multiplex: bool = False) -> dict[str, Any]:
    from hermes_cli.config import load_config_readonly
    # Under multiplexing only the default profile's webhook listener exists.
    cfg = _root_config() if multiplex else (load_config_readonly() or {})
    wh = ((cfg.get("platforms") or {}).get("webhook") or {}) if isinstance(cfg.get("platforms"), dict) else {}
    extra = wh.get("extra") if isinstance(wh.get("extra"), dict) else {}
    port = wh.get("port") or extra.get("port") or 8644
    return {"enabled": bool(wh.get("enabled")), "port": int(port)}


def _read_status() -> dict[str, Any]:
    try:
        data = json.loads((_home() / "plugin-data" / PLUGIN_ID / "status.json").read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


@router.get("/status")
async def status() -> dict[str, Any]:
    st = _read_status()
    s = _settings()
    fresh = bool(st) and time.time() - float(st.get("updated_at") or 0) < STALE_AFTER  # heartbeat every 3 s
    multiplex = bool(st.get("multiplex")) if fresh else _multiplexing()
    webhook = _webhook_platform(multiplex)
    if fresh:
        webhook["enabled"] = True  # the relay only runs once the webhook listener is up
    relay = st.get("relay") or {}
    tunnel = st.get("tunnel") or {}
    route_info = st.get("route") or {}
    route_name = str(route_info.get("name") or s.get("route_name") or "fish-calls").strip() or "fish-calls"
    route_path = str(route_info.get("path") or "") if fresh else ""
    relay_port = int(s.get("relay_port") or 0) or int(relay.get("port") or 0) or webhook["port"] + 1
    tunnel_url = str(tunnel.get("url") or "") if fresh and tunnel.get("state") == "on" else ""
    secret_set = bool(_env(SECRET_ENV))
    token_set = bool(_env(TOOL_TOKEN_ENV))
    fish_url = f"{tunnel_url}{route_path}" if tunnel_url and route_path else ""
    checks = [
        {"id": "webhooks", "ok": webhook["enabled"], "label": "Webhooks turned on (the relay starts with them)"},
        {"id": "gateway", "ok": fresh, "label": "Gateway running with the relay"},
        {"id": "token", "ok": token_set, "label": "Tool token saved"},
        {"id": "tunnel", "ok": bool(tunnel_url), "label": "Dev tunnel on"},
    ]
    return {
        "gateway_running": fresh,
        "webhook": webhook,
        "relay": {"running": fresh and bool(relay.get("running")), "port": relay_port, "error": relay.get("error", "")},
        "tunnel": {
            "enabled": bool(s.get("tunnel_enabled", False)),
            "id": str(s.get("devtunnel_id") or "hermes-fish"),
            "state": (tunnel.get("state") or "off") if fresh else "off",
            "url": tunnel_url,
            "error": tunnel.get("error", "") if fresh else "",
        },
        "tools": [{"id": i, "label": label, "url": f"{tunnel_url}{path}" if tunnel_url else ""} for i, path, label in TOOLS],
        "token_set": token_set,
        "last_tool": st.get("last_tool") or {},
        "calendar_name": str(s.get("calendar_name") or "primary"),
        "allowed_callers": str(s.get("allowed_callers") or ""),
        "route": {"name": route_name, "status": route_info.get("status", "") if fresh else ""},
        "multiplex": multiplex,
        "enable_cmd": ("hermes -p default config set platforms.webhook.enabled true" if multiplex
                       else "hermes config set platforms.webhook.enabled true"),
        "secret_set": secret_set,
        "fish_url": fish_url,
        "last_event": st.get("last_event") or {},
        "deliver_to": str(s.get("deliver_to") or "log"),
        "checks": checks,
        "ready": all(c["ok"] for c in checks),
    }


@router.post("/secret")
async def save_secret(body: dict = Body(default={})) -> dict[str, Any]:
    from hermes_cli.config import save_env_value_secure
    value = str((body or {}).get("value") or "").strip()
    generated = not value
    if generated:
        value = secrets.token_urlsafe(32)
    if len(value) < 16:
        raise HTTPException(status_code=400, detail="Use at least 16 characters.")
    if len(value) > 256:
        raise HTTPException(status_code=400, detail="Fish allows at most 256 characters.")
    save_env_value_secure(SECRET_ENV, value)
    # Returned only when generated here, so you can copy it into Fish once.
    return {"saved": True, "generated": value if generated else None}


@router.post("/tunnel")
async def set_tunnel(body: dict = Body(...)) -> dict[str, Any]:
    from hermes_cli.plugins_state import save_plugin_setting
    enabled = (body or {}).get("enabled")
    if not isinstance(enabled, bool):
        raise HTTPException(status_code=400, detail="enabled must be true or false")
    save_plugin_setting(PLUGIN_ID, ("tunnel_enabled",), enabled)
    return {"enabled": enabled}


def _profiles() -> list[str]:
    from hermes_constants import get_default_hermes_root
    root = Path(get_default_hermes_root()) / "profiles"
    names = sorted(p.name for p in root.iterdir() if p.is_dir() and (p / "config.yaml").exists()) if root.is_dir() else []
    return ["default", *names]


@router.get("/profiles")
async def profiles() -> dict[str, Any]:
    current = str(_settings().get("hermes_profile") or "").strip() or "default"
    return {"profiles": _profiles(), "current": current}


@router.post("/profile")
async def set_profile(body: dict = Body(...)) -> dict[str, Any]:
    import os
    from hermes_cli.plugins_state import save_plugin_setting
    from hermes_constants import get_default_hermes_root
    name = str((body or {}).get("name") or "").strip()
    if name not in _profiles():
        raise HTTPException(status_code=400, detail="Unknown profile")
    created_key = False
    if name != "default":
        # The API server checks a named profile's own API_SERVER_KEY (in that profile's .env).
        env = Path(get_default_hermes_root()) / "profiles" / name / ".env"
        try:
            from dotenv import dotenv_values
            has_key = bool(str(dotenv_values(env).get("API_SERVER_KEY") or "").strip())
        except Exception:
            has_key = False
        if not has_key:
            text = env.read_text(encoding="utf-8") if env.exists() else ""
            if text and not text.endswith("\n"):
                text += "\n"
            env.write_text(text + f"API_SERVER_KEY={secrets.token_hex(32)}\n", encoding="utf-8")
            os.chmod(env, 0o600)
            created_key = True
    save_plugin_setting(PLUGIN_ID, ("hermes_profile",), "" if name == "default" else name)
    return {"profile": name, "created_api_key": created_key}
