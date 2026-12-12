"""Multi-profile mode: one relay, one tunnel and one route table serving every profile.

When the gateway multiplexes profiles (``gateway.multiplex_profiles`` / ``GATEWAY_MULTIPLEX_PROFILES``,
the default on hosted Hermes), only the default profile's webhook listener exists. Named profiles are
served from it under ``/p/<profile>/webhooks/<route>``, and every route lives in the default profile's
``webhook_subscriptions.json`` with a ``profile`` field binding it. Route names share one namespace, so
a named profile's route is ``<webhook name>-<profile>``. Routes are default-bound (see ``_route_for``).

This module reads each served profile's own plugin settings (its config.yaml) and secrets (its .env),
writes the managed routes into the gateway's store, and writes each profile's status file so that
profile's settings page shows its own URL.
"""
from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any, Optional

from . import managed_route as mr
from . import status

logger = logging.getLogger("plugins.fish_webhook_relay")


def multiplexing(adapter) -> bool:
    cfg = getattr(getattr(adapter, "gateway_runner", None), "config", None)
    return bool(getattr(cfg, "multiplex_profiles", False))


def _read_yaml(path: Path) -> dict:
    try:
        try:
            import hermes_yaml as yaml  # Hermes' own YAML (PyYAML isn't installed in the hosted venv)
        except ImportError:
            import yaml
        data = yaml.safe_load(path.read_text(encoding="utf-8-sig")) or {}
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _read_env(path: Path) -> dict[str, str]:
    try:
        from dotenv import dotenv_values
        return {k: (v or "") for k, v in dotenv_values(path).items()}
    except Exception:
        return {}


class ProfileView:
    """One profile's plugin settings and secrets, read from its own files."""

    def __init__(self, name: str, home: Path) -> None:
        self.name, self.home = name, Path(home)
        cfg = _read_yaml(self.home / "config.yaml")
        plugins = cfg.get("plugins") if isinstance(cfg.get("plugins"), dict) else {}
        enabled = plugins.get("enabled") or []
        disabled = plugins.get("disabled") or []
        self.enabled = mr.PLUGIN_ID in enabled and mr.PLUGIN_ID not in disabled
        try:
            from hermes_cli.plugins_state import _plugin_settings_entry
            entry = _plugin_settings_entry(cfg, mr.PLUGIN_ID) or {}
        except Exception:
            entry = {}
        raw = entry.get("settings") if isinstance(entry, dict) else None
        self.settings = raw if isinstance(raw, dict) else {}
        self.env = _read_env(self.home / ".env")

    def setting(self, key: str) -> Any:
        value = self.settings.get(key)
        return mr.DEFAULTS.get(key) if value is None else value

    def secret(self, key: str = mr.SECRET_ENV) -> str:
        return str(self.env.get(key) or "").strip()

    @property
    def route_key(self) -> str:
        base = str(self.setting("route_name") or "fish-calls").strip() or "fish-calls"
        return base if self.name == "default" else f"{base}-{self.name}"

    @property
    def url_path(self) -> str:
        return f"/webhooks/{self.route_key}"


def served_profiles() -> list[ProfileView]:
    from hermes_cli.profiles import profiles_to_serve
    views = [ProfileView(name, home) for name, home in profiles_to_serve(multiplex=True)]
    return [v for v in views if v.enabled]


def _route_for(view: ProfileView) -> dict:
    # Reuse the single-profile builder with this profile's settings.
    previous = mr._get_config
    mr._get_config = lambda key, default=None: view.settings.get(key, default)
    try:
        route = mr.desired_route(view.secret())
    finally:
        mr._get_config = previous
    # Not bound with ``profile:``. On multiplexed gateways, Hermes refuses admission ("not_found") for
    # /p/<profile>/ webhook deliveries, while default-bound routes run. Each profile still has its own
    # route (name, secret, prompt, recap destination); the follow-up runs as the default profile.
    route["description"] += f" Settings from profile '{view.name}'."
    return route


def sync_routes(views: list[ProfileView]) -> dict[str, str]:
    """Write every profile's managed route into the gateway's store. Returns {profile: status}."""
    from hermes_cli import webhook as wh
    wanted = {v.route_key: (v, _route_for(v)) for v in views if v.secret()}
    result = {v.name: ("waiting for a signing secret" if not v.secret() else "unchanged") for v in views}
    keys = mr.MANAGED_KEYS + ("profile",)
    with wh._subscriptions_lock():
        subs = wh._load_subscriptions_unlocked()
        before = repr(subs)
        for key in [k for k, v in subs.items() if isinstance(v, dict) and v.get("managed_by") == mr.PLUGIN_ID
                    and k not in wanted]:
            del subs[key]
        for key, (view, route) in wanted.items():
            current = subs.get(key)
            if current is not None and (not isinstance(current, dict) or current.get("managed_by") != mr.PLUGIN_ID):
                result[view.name] = f"route '{key}' exists and isn't managed by this plugin; left alone"
                continue
            if current is not None and all(current.get(k) == route.get(k) for k in keys):
                result[view.name] = "ready"
                continue
            merged = {k: v for k, v in (current or {}).items() if k not in keys}
            merged.update(route)
            merged.setdefault("created_at", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
            subs[key] = merged
            result[view.name] = "ready"
            logger.info("[fish-relay] %s route '%s' for profile %s", "updated" if current else "created", key, view.name)
        if repr(subs) != before:
            wh._save_subscriptions_unlocked(subs)
    return result


def tunnel_request(views: list[ProfileView]) -> tuple[bool, str]:
    """(enabled, dev tunnel id): on when any profile switches it on; that profile's tunnel id wins."""
    for view in views:
        if view.setting("tunnel_enabled"):
            return True, str(view.setting("devtunnel_id") or "hermes-fish")
    return False, "hermes-fish"


def publish_status(views: list[ProfileView], route_status: dict[str, str], relay: dict, tunnel: Optional[dict],
                   ) -> None:
    for view in views:
        sections = {"relay": relay, "route": {"name": view.route_key, "path": view.url_path,
                                              "status": route_status.get(view.name, ""),
                                              "secret_set": bool(view.secret())}}
        if tunnel is not None:
            sections["tunnel"] = tunnel
        try:
            status.update(home=view.home, multiplex=True, **sections)
        except Exception as exc:
            logger.debug("[fish-relay] status for %s: %s", view.name, exc)
