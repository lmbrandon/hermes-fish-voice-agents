"""End-to-end check: Fish-signed request -> relay -> real Hermes WebhookAdapter auth.

Run with the Hermes venv: python e2e_check.py
Uses a route whose filter never matches, so an authenticated request returns
{"status":"ignored","reason":"filter"} without starting an agent run, and a bad one returns 404.
"""
import asyncio, hashlib, hmac, importlib.util, json, sys, time
from pathlib import Path

sys.path.insert(0, "/opt/hermes")
HERE = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("fish_relay", HERE / "relay.py")
relay = importlib.util.module_from_spec(spec); spec.loader.exec_module(relay)

from aiohttp import ClientSession
from gateway.config import PlatformConfig
from gateway.platforms.webhook import WebhookAdapter

SECRET = "test-secret-" + "x" * 24
PORT = 18644


def fish_sig(body: bytes, secret=SECRET, ts=None):
    ts = str(int(ts if ts is not None else time.time()))
    mac = hmac.new(secret.encode(), ts.encode() + b"." + body, hashlib.sha256).hexdigest()
    return f"t={ts},v1={mac}"


async def main():
    cfg = PlatformConfig(enabled=True, extra={"host": "127.0.0.1", "port": PORT, "routes": {
        "fish-test": {"secret": SECRET, "signature": "generic",
                      "filters": [{"field": "event", "equals": "__never__"}], "prompt": "x"}}})
    adapter = WebhookAdapter(cfg)
    assert await adapter.connect(), "adapter failed to bind"
    await relay.start_relay(adapter)
    rport = PORT + 1
    body = json.dumps({"event": "call.analyzed", "event_id": "evt_" + "a" * 32,
                       "analysis": {"summary": "Booked Thursday 2 PM"}}).encode()
    cases = {
        "valid fish signature": ({"X-Fish-Webhook-Signature": fish_sig(body), "X-Fish-Webhook-Id": "evt_1"}, 200),
        "wrong secret": ({"X-Fish-Webhook-Signature": fish_sig(body, "other-secret-" + "y" * 20)}, 404),
        "stale timestamp (10 min)": ({"X-Fish-Webhook-Signature": fish_sig(body, ts=time.time() - 600)}, 404),
        "malformed header": ({"X-Fish-Webhook-Signature": "garbage"}, 404),
        "no signature": ({}, 404),
        "smuggled V2 beside bad Fish sig": ({"X-Fish-Webhook-Signature": "garbage",
                                             "X-Webhook-Timestamp": str(int(time.time())),
                                             "X-Webhook-Signature-V2": "0" * 64}, 404),
    }
    ok = True
    async with ClientSession() as s:
        async with s.get(f"http://127.0.0.1:{rport}/fish-relay/health") as r:
            print("health", r.status, await r.text())
        for name, (headers, want) in cases.items():
            headers = {"Content-Type": "application/json", **headers}
            async with s.post(f"http://127.0.0.1:{rport}/webhooks/fish-test", data=body, headers=headers) as r:
                text = await r.text()
                passed = r.status == want
                ok &= passed
                print(f"{'PASS' if passed else 'FAIL'} {name}: {r.status} {text[:80]}")
        # tampered body with a signature for the original body
        sig = fish_sig(body)
        async with s.post(f"http://127.0.0.1:{rport}/webhooks/fish-test", data=body + b" ",
                          headers={"Content-Type": "application/json", "X-Fish-Webhook-Signature": sig}) as r:
            passed = r.status == 404; ok &= passed
            print(f"{'PASS' if passed else 'FAIL'} tampered body: {r.status}")
    await adapter.disconnect()
    for runner in relay._RUNNERS.values():
        await runner.cleanup()
    print("ALL PASS" if ok else "FAILURES")
    return 0 if ok else 1

if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
