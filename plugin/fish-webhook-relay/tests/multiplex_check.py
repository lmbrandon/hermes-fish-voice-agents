"""Multi-profile (hosted Hermes) check: one gateway, default webhook listener, a named profile's settings.

Throwaway root with profiles/alpha. alpha has the plugin on, a signing secret and the tunnel switched on.
Checks: the route lands in the root store bound to alpha; a Fish-signed request to
/p/alpha/webhooks/fish-calls-alpha passes auth through the relay; a real quick tunnel starts; alpha's
settings page (backend run under alpha's HERMES_HOME) shows the public URL with the /p/alpha prefix.

Run with the Hermes venv: python tests/multiplex_check.py
"""
import asyncio, hashlib, hmac, importlib, importlib.util, json, os, subprocess, sys, tempfile, time
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
ROOT = Path(tempfile.mkdtemp(prefix="fishrelay-mux-"))
ALPHA = ROOT / "profiles" / "alpha"
ALPHA.mkdir(parents=True)
os.environ["HERMES_HOME"] = str(ROOT)
os.environ["GATEWAY_MULTIPLEX_PROFILES"] = "true"
sys.path.insert(0, "/opt/hermes")
PORT = 18944
SECRET = "alpha-secret-" + "m" * 30
(ROOT / "config.yaml").write_text(
    f"plugins:\n  enabled: [fish-webhook-relay]\nplatforms:\n  webhook:\n    enabled: true\n    extra:\n      port: {PORT}\n")
(ALPHA / "config.yaml").write_text(
    "plugins:\n  enabled: [fish-webhook-relay]\n  entries:\n    fish-webhook-relay:\n      settings:\n"
    "        tunnel_enabled: true\n        deliver_to: log\n")
(ALPHA / ".env").write_text(f"FISH_WEBHOOK_SECRET={SECRET}\n")
ok = True


def check(name, cond, extra=""):
    global ok
    ok &= bool(cond)
    print(f"{'PASS' if cond else 'FAIL'} {name} {extra}", flush=True)


def sig(body, secret):
    ts = str(int(time.time()))
    return f"t={ts},v1={hmac.new(secret.encode(), ts.encode() + b'.' + body, hashlib.sha256).hexdigest()}"


def alpha_page_status():
    code = ("import sys,json,importlib.util;sys.path.insert(0,'/opt/hermes');"
            "from fastapi import FastAPI;from fastapi.testclient import TestClient;"
            f"s=importlib.util.spec_from_file_location('a','{PLUGIN}/dashboard/plugin_api.py');"
            "m=importlib.util.module_from_spec(s);s.loader.exec_module(m);a=FastAPI();a.include_router(m.router);"
            "print(json.dumps(TestClient(a).get('/status').json()))")
    env = {**os.environ, "HERMES_HOME": str(ALPHA)}
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True).stdout.strip()
    return json.loads(out.splitlines()[-1])


class Runner:  # just enough of GatewayRunner for the adapter's profile routing
    class config:
        multiplex_profiles = True


async def main():
    spec = importlib.util.spec_from_file_location("fish_webhook_relay", PLUGIN / "__init__.py",
                                                  submodule_search_locations=[str(PLUGIN)])
    pkg = importlib.util.module_from_spec(spec); sys.modules["fish_webhook_relay"] = pkg; spec.loader.exec_module(pkg)
    for sub in ("managed_route", "relay", "tunnel", "status", "profiles_sync"):
        importlib.import_module(f"fish_webhook_relay.{sub}")

    from gateway.config import PlatformConfig
    from gateway.platforms.webhook import WebhookAdapter
    adapter = WebhookAdapter(PlatformConfig(enabled=True, extra={"host": "127.0.0.1", "port": PORT}))
    adapter.gateway_runner = Runner()
    assert await adapter.connect()
    await pkg.relay.start_relay(adapter)
    check("multiplex detected", pkg.relay._MULTIPLEX)

    await asyncio.sleep(4)
    subs = json.loads((ROOT / "webhook_subscriptions.json").read_text())
    route = subs.get("fish-calls-alpha", {})
    check("alpha's route in the shared store (default-bound)", "profile" not in route and route.get("secret") == SECRET,
          json.dumps(sorted(subs)))
    check("default has no route (no secret)", "fish-calls" not in subs)

    from aiohttp import ClientSession
    body = json.dumps({"event": "call.ended"}).encode()
    local = f"http://127.0.0.1:{PORT + 1}/webhooks/fish-calls-alpha"
    async with ClientSession() as s:
        async with s.post(local, data=body, headers={"Content-Type": "application/json",
                                                     "X-Fish-Webhook-Signature": sig(body, SECRET)}) as r:
            t = await r.text()
            check("Fish-signed request for alpha passes auth", r.status == 200 and "filter" in t, f"{r.status} {t}")
        async with s.post(local, data=body, headers={"Content-Type": "application/json",
                                                     "X-Fish-Webhook-Signature": sig(body, "nope-" + "x" * 30)}) as r:
            check("wrong secret rejected", r.status == 404, str(r.status))

    page = {}
    for _ in range(60):
        await asyncio.sleep(2)
        page = await asyncio.to_thread(alpha_page_status)
        if page.get("fish_url"):
            break
    check("alpha's page shows alpha's public URL", page.get("fish_url", "").endswith(
        "/webhooks/fish-calls-alpha") and "/p/" not in page.get("fish_url", "") and page["fish_url"].startswith("https://"), page.get("fish_url"))
    check("alpha's page: all checks green", page.get("ready"),
          json.dumps({c["id"]: c["ok"] for c in page.get("checks", [])}))

    async with ClientSession() as s:
        got = None
        for _ in range(40):
            try:
                async with s.post(page["fish_url"], data=body, headers={
                        "Content-Type": "application/json", "X-Fish-Webhook-Signature": sig(body, SECRET)}) as r:
                    got = (r.status, await r.text())
                    if r.status in (200, 202, 404):
                        break
            except Exception as exc:
                got = (0, str(exc))
            await asyncio.sleep(3)
        check("signed request over the public URL reaches alpha", got and got[0] == 200, str(got))

    async with ClientSession() as s:
        async with s.post(f"http://127.0.0.1:{PORT + 1}/p/alpha/webhooks/fish-calls-alpha", data=body, headers={
                "Content-Type": "application/json", "X-Fish-Webhook-Signature": sig(body, SECRET)}) as r:
            check("old /p/alpha URL still accepted", r.status == 200, str(r.status))

    pid = pkg.tunnel.TUNNEL.pid
    fresh = pkg.tunnel.Tunnel()  # what a restarted gateway does
    await fresh.reconcile(True, "quick", PORT + 1, "", None)
    check("restarted gateway keeps the same tunnel and address", fresh.pid == pid and fresh.state.get("url") == page["fish_url"].split("/webhooks")[0],
          f"{fresh.pid} {fresh.state.get('url')}")

    (ALPHA / "config.yaml").write_text("plugins:\n  enabled: [fish-webhook-relay]\n  entries:\n    fish-webhook-relay:\n"
                                       "      settings:\n        tunnel_enabled: false\n        deliver_to: log\n")
    for _ in range(10):
        await asyncio.sleep(1.5)
        if pkg.tunnel.TUNNEL.pid is None:
            break
    check("switching alpha's tunnel off stops it", pkg.tunnel.TUNNEL.pid is None and not pkg.tunnel.Tunnel._alive(pid))
    await pkg.relay.stop_all()
    await adapter.disconnect()
    print("ALL PASS" if ok else "FAILURES")
    return 0 if ok else 1

sys.exit(asyncio.run(main()))
