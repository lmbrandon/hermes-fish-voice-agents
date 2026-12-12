"""fish-webhook-relay: lets Fish Audio Agents post-call webhooks reach Hermes webhook routes.

Starts a small relay next to the webhook listener whenever the gateway's webhook platform connects.
See README.md for setup; the logic lives in relay.py.
"""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path

logger = logging.getLogger("plugins.fish_webhook_relay")
_HERE = Path(__file__).resolve().parent


def _on_webhook_connect(native, adapter) -> None:  # noqa: ARG001 - webhook passes native=None
    from . import relay
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        logger.warning("[fish-relay] no running event loop at webhook connect; relay not started")
        return
    task = loop.create_task(relay.start_relay(adapter))
    task.add_done_callback(lambda t: t.exception() and logger.error("[fish-relay] start failed: %s", t.exception()))


def register(ctx) -> None:
    from . import managed_route
    managed_route.bind(ctx.get_config)
    ctx.register_platform_handler("webhook", _on_webhook_connect)
    skill = _HERE / "skills" / "connect-fish-agents" / "SKILL.md"
    if skill.exists():
        ctx.register_skill("connect-fish-agents", skill,
                           description="Use when connecting Fish Audio Agents webhooks to Hermes.")
