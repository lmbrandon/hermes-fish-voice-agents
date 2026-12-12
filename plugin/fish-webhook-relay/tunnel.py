"""Microsoft Dev Tunnel for the relay, switched on and off from the plugin's settings.

Runs inside the gateway process next to the relay (``tunnel_enabled`` setting). The tunnel is persistent:
created once as ``<devtunnel_id>`` with anonymous access, then hosted with ``devtunnel host <id>``, so the
public address (``https://<id>-<port>.<region>.devtunnels.ms``) is the same every time and the URLs you
paste into Fish never change.

``devtunnel`` is used from PATH, else downloaded once into ``<HERMES_HOME>/plugin-data/fish-webhook-relay/bin``.
Log in once on the machine: ``devtunnel user login -g -d`` (GitHub device code). On Linux without libicu, put
the ICU ``.so`` files in ``bin/lib`` next to it; they're added to ``LD_LIBRARY_PATH`` automatically.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import platform
import re
import shutil
import signal
import stat
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Optional

from . import status

logger = logging.getLogger("plugins.fish_webhook_relay")

_URL = re.compile(r"https://[a-z0-9]+-\d+\.[a-z0-9]+\.devtunnels\.ms")
_DOWNLOAD = {"linux": "linux-x64", "darwin": "osx-x64", "win": "win-x64"}


def find_devtunnel(download: bool = True) -> Optional[Path]:
    found = shutil.which("devtunnel")
    if found:
        return Path(found)
    name = "devtunnel.exe" if sys.platform.startswith("win") else "devtunnel"
    local = status.data_dir() / "bin" / name
    if local.exists() or not download:
        return local if local.exists() else None
    plat = "win" if sys.platform.startswith("win") else ("darwin" if sys.platform == "darwin" else "linux")
    arch = _DOWNLOAD[plat]
    if platform.machine().lower() in ("arm64", "aarch64"):
        arch = arch.replace("x64", "arm64")
    local.parent.mkdir(parents=True, exist_ok=True)
    logger.info("[fish-relay] downloading devtunnel (%s)", arch)
    urllib.request.urlretrieve(f"https://aka.ms/TunnelsCliDownload/{arch}", local)  # noqa: S310 - fixed https URL
    local.chmod(local.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return local


def devtunnel_env() -> dict:
    env = dict(os.environ)
    lib = status.data_dir() / "bin" / "lib"
    if lib.is_dir():
        env["LD_LIBRARY_PATH"] = f"{lib}:{env.get('LD_LIBRARY_PATH', '')}".rstrip(":")
    return env


def prepare(binary: Path, tunnel_id: str, port: int) -> str:
    """Create the persistent tunnel (anonymous access) and its port if missing. Returns '' or an error."""
    env = devtunnel_env()
    run = lambda *a: subprocess.run([str(binary), *a], env=env, capture_output=True, text=True, timeout=60)
    who = run("user", "show")
    if who.returncode != 0 or "not logged in" in (who.stdout + who.stderr).lower():
        return "Log in to Dev Tunnels once on this machine: devtunnel user login -g -d"
    if run("show", tunnel_id).returncode != 0:
        made = run("create", tunnel_id, "--allow-anonymous")
        if made.returncode != 0:
            return f"Couldn't create dev tunnel {tunnel_id}: {(made.stderr or made.stdout).strip()[:200]}"
    if str(port) not in run("port", "list", tunnel_id).stdout:
        run("port", "create", tunnel_id, "-p", str(port))
    run("access", "create", tunnel_id, "--anonymous")  # Fish connects without a dev tunnels login
    return ""


class Tunnel:
    """``devtunnel host`` managed by pid, detached from the gateway so it survives gateway restarts.

    Its log is ``plugin-data/fish-webhook-relay/devtunnel.log``; ``tunnel.json`` records the pid, the
    (tunnel id, port) it was started with and its address. A restarted gateway adopts a matching process.
    """

    def __init__(self) -> None:
        self.pid: Optional[int] = None
        self.key: Optional[tuple] = None  # (tunnel id, port)
        self._log_pos = 0
        self.state: dict = {"enabled": False, "state": "off", "url": "", "error": "", "mode": "devtunnel"}

    def _file(self) -> Path:
        return status.data_dir() / "tunnel.json"

    def _log(self) -> Path:
        return status.data_dir() / "devtunnel.log"

    def _save(self) -> None:
        data = {"pid": self.pid, "key": list(self.key) if self.key else None, "url": self.state.get("url", "")}
        try:
            self._file().parent.mkdir(parents=True, exist_ok=True)
            tmp = self._file().with_suffix(".tmp")
            tmp.write_text(json.dumps(data))
            os.replace(tmp, self._file())
        except OSError:
            pass

    def _load(self) -> dict:
        try:
            data = json.loads(self._file().read_text())
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    @staticmethod
    def _alive(pid: Optional[int]) -> bool:
        if not pid:
            return False
        try:
            os.kill(int(pid), 0)
        except (OSError, ValueError):
            return False
        try:  # guard against pid reuse
            return b"devtunnel" in Path(f"/proc/{int(pid)}/cmdline").read_bytes()
        except OSError:
            return True  # no /proc (macOS): trust the signal check

    def _set(self, values: dict) -> None:
        self.state = {**self.state, **values}
        try:
            status.update(tunnel=self.state)
        except Exception:
            pass

    async def reconcile(self, enabled: bool, tunnel_id: str, relay_port: int) -> None:
        wanted = (tunnel_id or "hermes-fish", relay_port) if enabled else None
        if self.pid is None:
            self._adopt(wanted)
        if self.pid is not None and not self._alive(self.pid):
            self.pid, self.key = None, None
            self._save()
            self._set({"state": "error", "url": "", "error": "devtunnel stopped unexpectedly; restarting it"})
        if self.pid is not None:
            self._scan_log()
        if wanted == self.key and (self.pid is not None or wanted is None):
            return
        if self.pid is not None:
            await self.stop()
        if wanted is None:
            self._set({"enabled": False, "state": "off", "url": "", "error": ""})
            return
        await self.start(wanted)

    def _adopt(self, wanted: Optional[tuple]) -> None:
        """Pick up a devtunnel host a previous gateway started; stop it if it no longer matches."""
        saved = self._load()
        pid = saved.get("pid")
        if not self._alive(pid):
            return
        key = tuple(saved.get("key") or ()) or None
        if key and len(key) == 4 and key[0] == "devtunnel":  # written by plugin 0.5.0: (mode, port, _, id)
            key = (key[3], key[1])
        if wanted is not None and key == wanted:
            self.pid, self.key = int(pid), key
            self._set({"enabled": True, "state": "on" if saved.get("url") else "starting",
                       "url": saved.get("url", ""), "error": ""})
            self._save()
            try:
                self._log_pos = self._log().stat().st_size
            except OSError:
                self._log_pos = 0
            logger.info("[fish-relay] kept the running dev tunnel (pid %s): %s", pid, saved.get("url", ""))
        else:
            self._kill(int(pid))

    async def start(self, wanted: tuple) -> None:
        tunnel_id, relay_port = wanted
        self.key = wanted
        self._set({"enabled": True, "state": "starting", "url": "", "error": ""})
        try:
            binary = await asyncio.to_thread(find_devtunnel)
            err = await asyncio.to_thread(prepare, binary, tunnel_id, relay_port)
        except Exception as exc:
            err = f"Couldn't set up devtunnel: {exc}"
        if err:
            self._set({"state": "error", "error": err})
            return
        log = self._log()
        log.parent.mkdir(parents=True, exist_ok=True)
        try:
            with open(log, "wb") as fh:
                kwargs = {"creationflags": 0x00000008 | 0x00000200} if sys.platform.startswith("win") else \
                    {"start_new_session": True}
                proc = subprocess.Popen([str(binary), "host", tunnel_id], env=devtunnel_env(),
                                        stdin=subprocess.DEVNULL, stdout=fh, stderr=fh, **kwargs)
        except Exception as exc:
            self._set({"state": "error", "error": f"Couldn't start devtunnel: {exc}"})
            return
        self.pid, self._log_pos = proc.pid, 0
        self._save()
        logger.info("[fish-relay] dev tunnel %s starting (pid %s) -> 127.0.0.1:%d", tunnel_id, proc.pid, relay_port)
        for _ in range(40):
            await asyncio.sleep(0.5)
            self._scan_log()
            if self.state.get("state") == "on":
                break

    def _scan_log(self) -> None:
        try:
            with open(self._log(), "rb") as fh:
                fh.seek(self._log_pos)
                chunk = fh.read()
                self._log_pos = fh.tell()
        except OSError:
            return
        for raw in chunk.decode(errors="replace").splitlines():
            if (m := _URL.search(raw)) and self.state.get("url") != m.group(0):
                self._set({"state": "on", "url": m.group(0), "error": ""})
                self._save()
                logger.info("[fish-relay] dev tunnel up: %s", m.group(0))
            elif "error" in raw.lower() and self.state.get("state") != "on":
                self._set({"error": raw.strip()[:300]})

    @staticmethod
    def _kill(pid: int) -> None:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass

    async def stop(self) -> None:
        pid, self.pid, self.key = self.pid, None, None
        self._save()
        if pid is None or not self._alive(pid):
            return
        self._kill(pid)
        for _ in range(20):
            await asyncio.sleep(0.5)
            if not self._alive(pid):
                break
        else:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        logger.info("[fish-relay] dev tunnel stopped")


TUNNEL = Tunnel()
