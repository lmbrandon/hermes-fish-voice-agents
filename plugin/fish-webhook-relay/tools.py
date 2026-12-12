"""Mid-call webhook tools: let a Fish Agent ask Hermes something and hear the answer on the same call.

Two endpoints on the relay (same port and tunnel as the post-call webhook):

* ``POST /tools/ask``       body ``{"question": "...", "caller_number": "{{system.caller_number}}",
                                    "session_id": "{{system.session_id}}"}``
* ``POST /tools/calendar``  body ``{"title": "...", "start": "...", "duration_minutes": 30, "attendee_email": "",
                                    "notes": "", "caller_number": "...", "session_id": "..."}``

Hermes webhook routes answer 202 and work in the background, so they can't hand an answer back to a call.
These endpoints instead call the gateway's OpenAI-compatible API server (``/v1/chat/completions``), which
waits for the agent's final reply, and return ``{"answer": "..."}`` for the Fish Agent to say out loud.
Use the Fish tool's **background** execution mode (timeout up to 300 s): the agent keeps talking while
Hermes works and speaks the answer at the next natural pause.

Security: anyone who can reach the tunnel URL and dial the phone number could drive the agent, and Hermes
has real tools. So every request needs ``Authorization: Bearer <FISH_TOOL_TOKEN>`` (a Fish "Bearer" header, which
Fish stores write-only; the older ``X-Tool-Token: <token>`` header is still accepted) (set on the
Fish tool, never spoken), and ``/tools/ask`` additionally only serves caller numbers listed in the
``allowed_callers`` setting when it is set. ``/tools/calendar`` only builds one fixed instruction from typed
fields, so it can safely be offered to any caller.
"""
from __future__ import annotations

import hmac
import logging
import os
import re
import time
from typing import Any

logger = logging.getLogger("plugins.fish_webhook_relay")

TOKEN_ENV = "FISH_TOOL_TOKEN"
DEFAULTS: dict[str, Any] = {
    "allowed_callers": "",
    "hermes_profile": "",
    "api_server_url": "",
    "owner_name": "the owner",
    "calendar_name": "primary",
    "timezone": "UTC",
    "ask_instructions": (
        "You are the brain behind {owner}'s AI phone assistant. A voice agent is on a live phone call and is "
        "asking you on the caller's behalf. Do the task with your tools if it needs them. Then reply with what "
        "the voice agent should say: one to three short, natural spoken sentences. Plain text only: no "
        "markdown, no lists, no links, no emoji. Say dates as words (\"Thursday at two PM\"). If you couldn't do "
        "it, say so plainly in one sentence."),
    "calendar_instructions": (
        "Create exactly one event on {owner}'s Google Calendar named '{calendar}' with these details, then stop. Do not "
        "change, delete or create anything else.\n"
        "Title: {title}\nStart: {start}\nDuration: {duration} minutes\nGuest email: {attendee}\nNotes: {notes}\n"
        "Today is {today}. Resolve relative dates like \"next Tuesday\" against today, in the calendar's own "
        "time zone. Reply with one short spoken confirmation that includes the day and time, e.g. \"Done, "
        "you're booked Thursday, December 17th at 2 PM.\" If it failed, say so in one sentence."),
}
_last_tool: dict[str, Any] = {}


_VIEWS: dict[str, Any] = {"at": 0.0, "views": []}


def _profile_views() -> list:
    """Multiplexed gateway only: every profile that has the plugin on, non-default profiles first.

    One gateway serves all profiles there, but you edit the settings from whichever profile you use, so
    a value set in any profile counts: the first profile (alphabetical, default last) that sets it wins.
    Re-read at most every 5 s.
    """
    try:
        from . import relay
        if not relay._MULTIPLEX:
            return []
        if time.time() - _VIEWS["at"] > 5:
            from . import profiles_sync as ps
            views = ps.served_profiles()
            _VIEWS.update(at=time.time(), views=sorted(views, key=lambda v: (v.name == "default", v.name)))
        return _VIEWS["views"]
    except Exception:
        return []


def setting(key: str) -> Any:
    for view in _profile_views():
        value = view.settings.get(key)
        if value not in (None, ""):
            return value
    try:
        from . import managed_route as mr
        value = mr.setting(key)
    except ImportError:
        value = None
    return DEFAULTS.get(key) if value in (None, "") else value


def _secret(name: str) -> str:
    for view in _profile_views():
        if view.secret(name):
            return view.secret(name)
    try:
        from hermes_cli.config import get_env_value_prefer_dotenv
        value = get_env_value_prefer_dotenv(name)
    except Exception:
        value = None
    return str(value or os.environ.get(name) or "").strip()


def _profile_env(profile: str, name: str) -> str:
    """A named profile's own .env value (the API server keys each profile separately)."""
    try:
        from dotenv import dotenv_values
        from hermes_constants import get_default_hermes_root
        from pathlib import Path
        return str(dotenv_values(Path(get_default_hermes_root()) / "profiles" / profile / ".env").get(name) or "").strip()
    except Exception:
        return ""


def _target_profile() -> str:
    profile = str(setting("hermes_profile") or "").strip()
    return "" if profile in ("", "default") else profile


def _today() -> str:
    """Today's date in the owner's time zone (the server usually runs on UTC)."""
    try:
        from datetime import datetime
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo(str(setting("timezone")))).strftime("%A, %B %d, %Y (%Z)")
    except Exception:
        return time.strftime("%A, %B %d, %Y")


def _digits(number: str) -> str:
    return re.sub(r"\D", "", number or "")


def caller_allowed(number: str, allowed: str) -> bool:
    """True when no allowlist is set, or the caller's digits match one entry (ignoring a leading 1)."""
    entries = [_digits(x) for x in re.split(r"[,\s;]+", allowed or "") if _digits(x)]
    if not entries:
        return True
    got = _digits(number).removeprefix("1") if len(_digits(number)) == 11 else _digits(number)
    return any(got == (e.removeprefix("1") if len(e) == 11 else e) for e in entries)


def _api_base() -> str:
    url = str(setting("api_server_url") or "").strip().rstrip("/")
    if not url:
        host = os.environ.get("API_SERVER_HOST") or "127.0.0.1"
        if host in ("0.0.0.0", "::"):
            host = "127.0.0.1"
        url = f"http://{host}:{os.environ.get('API_SERVER_PORT') or 8642}"
    profile = _target_profile()
    return f"{url}/p/{profile}" if profile else url


def _record(kind: str, status: int, detail: str) -> None:
    _last_tool.update({"at": time.time(), "tool": kind, "status": status, "detail": detail[:200]})
    try:
        from . import status as st
        st.update(last_tool=dict(_last_tool))
    except Exception:
        pass


async def ask_hermes(system: str, user: str, session_key: str = "", timeout: float = 280.0,
                     raw: bool = False) -> tuple[int, str]:
    """Run one Hermes turn through the API server; returns (http status, reply text or error)."""
    from aiohttp import ClientSession, ClientTimeout
    profile = _target_profile()
    # The default profile uses the gateway's key; a named profile has its own API_SERVER_KEY in its .env.
    key = _profile_env(profile, "API_SERVER_KEY") if profile else (os.environ.get("API_SERVER_KEY") or _secret("API_SERVER_KEY"))
    if not key:
        return 503, (f"Profile '{profile}' has no API_SERVER_KEY yet; pick it again on the plugin page." if profile
                     else "Hermes' API server isn't set up (API_SERVER_KEY is missing).")
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    if session_key:
        headers["X-Hermes-Session-Key"] = f"fish-call-{session_key}"[:128]
    body = {"model": "hermes-agent", "stream": False,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    url = _api_base() + "/v1/chat/completions"
    try:
        async with ClientSession(timeout=ClientTimeout(total=timeout)) as session:
            async with session.post(url, json=body, headers=headers) as resp:
                data = await resp.json(content_type=None)
                if resp.status != 200:
                    msg = (data or {}).get("error", {}) if isinstance(data, dict) else {}
                    msg = msg.get("message") if isinstance(msg, dict) else str(msg)
                    return resp.status, f"Hermes returned an error: {msg or resp.status}"
                text = (data.get("choices") or [{}])[0].get("message", {}).get("content") or ""
                if raw:
                    return 200, text
                return 200, _speakable(text) or "Hermes finished but didn't say anything."
    except Exception as exc:
        logger.warning("[fish-relay] tool call to %s failed: %s", url, exc)
        return 502, "I couldn't reach Hermes just now."


def _speakable(text: str) -> str:
    """Strip markdown leftovers so text-to-speech doesn't read symbols aloud."""
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text or "")
    text = re.sub(r"[*_`#>|]+", "", text)
    text = re.sub(r"^\s*[-•]\s+", "", text, flags=re.M)
    return re.sub(r"\s+", " ", text).strip()[:1500]


def build_routes(app) -> None:
    from aiohttp import web

    async def _authorize(request: web.Request) -> tuple[dict, web.Response | None]:
        token = _secret(TOKEN_ENV)
        if not token:
            return {}, web.json_response({"error": "Tools are off: set FISH_TOOL_TOKEN in Hermes."}, status=503)
        sent = request.headers.get("X-Tool-Token") or ""
        auth = request.headers.get("Authorization") or ""
        if auth.lower().startswith("bearer "):
            sent = sent or auth[7:]
        if not hmac.compare_digest(sent.strip(), token):
            return {}, web.json_response({"error": "unauthorized"}, status=401)
        try:
            data = await request.json()
        except Exception:
            data = {}
        return (data if isinstance(data, dict) else {}), None

    async def ask(request: web.Request):
        data, denied = await _authorize(request)
        if denied is not None:
            _record("ask", denied.status, "rejected")
            return denied
        caller = str(data.get("caller_number") or "")
        # The allowlist guards the phone line. The web demo sends channel "web" from its own password-gated
        # backend; the phone tool's body template pins channel "phone", so a caller can't switch it.
        from_web = str(data.get("channel") or "") == "web"
        if not from_web and not caller_allowed(caller, str(setting("allowed_callers") or "")):
            _record("ask", 403, f"caller {caller[-4:]} not allowed")
            return web.json_response({"answer": "Sorry, I can only do that for the owner of this line."})
        question = str(data.get("question") or data.get("request") or "").strip()
        if not question:
            return web.json_response({"answer": "What would you like me to ask Hermes?"})
        system = str(setting("ask_instructions")).replace("{owner}", str(setting("owner_name")))
        code, answer = await ask_hermes(system, question, str(data.get("session_id") or ""))
        _record("ask", code, question)
        logger.info("[fish-relay] /tools/ask -> %s", code)
        return web.json_response({"answer": answer}, status=200 if code == 200 else 502)

    async def calendar(request: web.Request):
        data, denied = await _authorize(request)
        if denied is not None:
            _record("calendar", denied.status, "rejected")
            return denied
        title = str(data.get("title") or "").strip()
        start = str(data.get("start") or "").strip()
        if not title or not start:
            return web.json_response({"answer": "I need a title and a day and time to book that."})
        try:
            duration = max(5, min(int(float(data.get("duration_minutes") or 30)), 600))
        except (TypeError, ValueError):
            duration = 30
        clean = lambda v: re.sub(r"[\r\n]+", " ", str(v or "")).strip()[:300] or "none"
        prompt = str(setting("calendar_instructions")).format(
            owner=setting("owner_name"), calendar=setting("calendar_name"), title=clean(title), start=clean(start), duration=duration,
            attendee=clean(data.get("attendee_email")), notes=clean(data.get("notes")),
            today=_today())
        system = str(setting("ask_instructions")).replace("{owner}", str(setting("owner_name")))
        code, answer = await ask_hermes(system, prompt, str(data.get("session_id") or ""))
        _record("calendar", code, title)
        logger.info("[fish-relay] /tools/calendar -> %s", code)
        return web.json_response({"answer": answer}, status=200 if code == 200 else 502)

    async def agenda(request: web.Request):
        """Events for a range as JSON for screens, plus a spoken summary for the voice agent."""
        import json as _json
        data, denied = await _authorize(request)
        if denied is not None:
            _record("agenda", denied.status, "rejected")
            return denied
        rng = clean_range = re.sub(r"[^a-z_ ]", "", str(data.get("range") or "this_week").lower())[:30] or "this_week"
        system = ("You return machine-readable data. Reply with ONLY one JSON object, no code fences, no prose.")
        prompt = (f"Today is {_today()}. Read {setting('owner_name')}'s Google Calendar "
                  f"(only the calendar named '{setting('calendar_name')}'; ignore every other calendar) for this range: {rng.replace('_', ' ')}. Don't change anything. "
                  'Return {"summary": "<one to three short spoken sentences summarizing the schedule, dates as '
                  'words, plain text>", "events": [{"title": "...", "start": "<ISO 8601 with offset>", '
                  '"end": "<ISO 8601 with offset>", "all_day": false, "location": ""}]} sorted by start. '
                  'If there are no events, return an empty list and say so in the summary.')
        code, text = await ask_hermes(system, prompt, str(data.get("session_id") or ""), raw=True)
        _record("agenda", code, rng)
        if code != 200:
            return web.json_response({"answer": text, "events": []}, status=502)
        match = re.search(r"\{.*\}", text, re.S)
        try:
            parsed = _json.loads(match.group(0)) if match else {}
        except ValueError:
            parsed = {}
        events = parsed.get("events") if isinstance(parsed.get("events"), list) else []
        # Fish passes tool output to the page truncated at 4 KB: keep events compact.
        events = [{k: v for k, v in {"title": str(e.get("title") or "")[:60], "start": e.get("start"),
                                     "end": e.get("end"), "all_day": bool(e.get("all_day")) or None}.items() if v}
                  for e in events if isinstance(e, dict)][:25]
        summary = _speakable(str(parsed.get("summary") or "")) or "I pulled up your calendar."
        logger.info("[fish-relay] /tools/agenda -> %s (%d events)", code, len(events))
        return web.json_response({"answer": summary, "range": clean_range, "events": events})

    app.router.add_post("/tools/ask", ask)
    app.router.add_post("/tools/calendar", calendar)
    app.router.add_post("/tools/agenda", agenda)
