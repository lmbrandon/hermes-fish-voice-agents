"""Settings-UI path check, in a throwaway HERMES_HOME:

1. the manifest renders as Settings > Plugins fields (the same function the desktop app calls);
2. values saved the way the UI saves them create the managed webhook route;
3. a Fish-signed request through the relay passes Hermes auth on that route, a wrong secret doesn't;
4. changing a setting updates the route live; clearing the secret removes it; a hand-made route
   with the same name is never touched.

Run with the Hermes venv: python tests/settings_check.py
"""
import asyncio, hashlib, hmac, importlib.util, json, os, sys, tempfile, time
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
HOME = Path(tempfile.mkdtemp(prefix="fishrelay-home-"))
os.environ["HERMES_HOME"] = str(HOME)
sys.path.insert(0, "/opt/hermes")
PORT = 18744
SECRET = "ui-secret-" + "z" * 30
(HOME / "config.yaml").write_text("plugins:\n  enabled: [fish-webhook-relay]\n")
ok = True


def check(name, cond, extra=""):
    global ok
    ok &= bool(cond)
    print(f"{'PASS' if cond else 'FAIL'} {name} {extra}")


def load_pkg():
    spec = importlib.util.spec_from_file_location("fish_webhook_relay", PLUGIN / "__init__.py",
                                                  submodule_search_locations=[str(PLUGIN)])
    mod = importlib.util.module_from_spec(spec); sys.modules["fish_webhook_relay"] = mod
    spec.loader.exec_module(mod)
    import importlib as _il
    _il.import_module("fish_webhook_relay.managed_route"); _il.import_module("fish_webhook_relay.relay")
    return mod


def sig(body, secret=SECRET):
    ts = str(int(time.time()))
    return f"t={ts},v1={hmac.new(secret.encode(), ts.encode() + b'.' + body, hashlib.sha256).hexdigest()}"


def subs():
    p = HOME / "webhook_subscriptions.json"
    return json.loads(p.read_text()) if p.exists() else {}


async def main():
    from hermes_cli.plugins_settings.fields import plugin_settings_fields, save_plugin_settings
    from hermes_cli.config import save_env_value
    from hermes_cli.plugins_state import _plugin_settings_entry
    from hermes_cli.config import load_config_readonly

    fields = plugin_settings_fields("fish-webhook-relay", PLUGIN)
    kinds = {f["key"]: f["type"] for f in fields}
    check("UI renders 15 fields", len(fields) == 15, json.dumps(kinds))
    check("secret field stored in .env as FISH_WEBHOOK_SECRET",
          any(f["type"] == "secret" and f.get("env") == "FISH_WEBHOOK_SECRET" and not f["has_value"] for f in fields))
    check("deliver_to is a dropdown", kinds.get("deliver_to") == "enum")

    pkg = load_pkg()
    mr = pkg.managed_route

    def get_config(key, default=None):  # what ctx.get_config reads
        entry = _plugin_settings_entry(load_config_readonly() or {}, "fish-webhook-relay") or {}
        return (entry.get("settings") or {}).get(key, default)
    mr.bind(get_config)

    check("no secret -> no route", mr.sync() == "waiting for a signing secret" and not subs())
    save_plugin_settings("fish-webhook-relay", PLUGIN, {"deliver_to": "log", "route_name": "fish-calls"})
    save_env_value("FISH_WEBHOOK_SECRET", SECRET)  # what the UI's PUT /api/env does
    check("secret saved -> route created", "created" in mr.sync() and subs().get("fish-calls", {}).get("secret") == SECRET)
    check("route file is 0600", oct((HOME / "webhook_subscriptions.json").stat().st_mode & 0o777) == "0o600")

    from gateway.platforms.webhook_filters import WebhookRouteProcessor
    route = subs()["fish-calls"]
    proc = WebhookRouteProcessor()
    check("filter lets call.analyzed through", proc.route_filters_match(route, {"event": "call.analyzed"}, "unknown", {}))
    check("filter drops call.ended", not proc.route_filters_match(route, {"event": "call.ended"}, "unknown", {}))

    from gateway.config import PlatformConfig
    from gateway.platforms.webhook import WebhookAdapter
    adapter = WebhookAdapter(PlatformConfig(enabled=True, extra={"host": "127.0.0.1", "port": PORT}))
    assert await adapter.connect()
    await pkg.relay.start_relay(adapter)
    from aiohttp import ClientSession
    url = f"http://127.0.0.1:{PORT + 1}/webhooks/fish-calls"
    ended = json.dumps({"event": "call.ended", "event_id": "evt_1"}).encode()
    async with ClientSession() as s:
        async with s.post(url, data=ended, headers={"Content-Type": "application/json",
                                                     "X-Fish-Webhook-Signature": sig(ended)}) as r:
            t = await r.text()
            check("Fish-signed call.ended: auth OK, skipped by summary-only filter", r.status == 200 and "filter" in t, t)
        async with s.post(url, data=ended, headers={"Content-Type": "application/json",
                                                     "X-Fish-Webhook-Signature": sig(ended, "wrong-" + "q" * 30)}) as r:
            check("wrong secret rejected", r.status == 404, str(r.status))

        save_plugin_settings("fish-webhook-relay", PLUGIN, {"summary_only": False})
        mr.sync()
        check("turning summary-only off removes the filter live", "filters" not in subs()["fish-calls"])

        save_plugin_settings("fish-webhook-relay", PLUGIN, {"route_name": "front-desk"})
        mr.sync()
        check("rename moves the route", set(subs()) == {"front-desk"})

        save_env_value("FISH_WEBHOOK_SECRET", "")
        mr.sync()
        check("clearing the secret removes the route", not subs())

    store = {"front-desk": {"secret": "mine-" + "k" * 30, "prompt": "hand made", "deliver": "log"}}
    (HOME / "webhook_subscriptions.json").write_text(json.dumps(store))
    save_env_value("FISH_WEBHOOK_SECRET", SECRET)
    status = mr.sync()
    check("hand-made route with same name left alone", subs() == store, status)

    await adapter.disconnect()
    for t in pkg.relay._TASKS: t.cancel()
    for r in pkg.relay._RUNNERS.values(): await r.cleanup()
    print("ALL PASS" if ok else "FAILURES")
    return 0 if ok else 1

sys.exit(asyncio.run(main()))
