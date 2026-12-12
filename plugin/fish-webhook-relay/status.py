"""Live status shared between the gateway half (writer) and the settings page backend (reader).

A small JSON file in ``<HERMES_HOME>/plugin-data/fish-webhook-relay/status.json``, rewritten atomically.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

_LOCK = threading.Lock()


def data_dir(home=None) -> Path:
    if home is None:
        from hermes_constants import get_hermes_home
        home = get_hermes_home()
    return Path(home) / "plugin-data" / "fish-webhook-relay"


def path(home=None) -> Path:
    return data_dir(home) / "status.json"


def read(home=None) -> dict[str, Any]:
    try:
        data = json.loads(path(home).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def update(home=None, multiplex: bool = False, **sections: dict) -> dict[str, Any]:
    """Merge ``{section: {key: value}}`` into the file and stamp ``updated_at``/``gateway_pid``."""
    with _LOCK:
        data = read(home)
        for name, values in sections.items():
            current = data.get(name) if isinstance(data.get(name), dict) else {}
            data[name] = {**current, **values}
        data["updated_at"] = time.time()
        data["gateway_pid"] = os.getpid()
        data["multiplex"] = multiplex
        target = path(home)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".status-")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=1)
        os.replace(tmp, target)
        return data
