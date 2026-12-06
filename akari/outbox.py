"""What happened on this machine, for Lucent (connector contract 1, section 4: events).

An outbox of numbered events (seq rises, never reused), kept 30 days and at
most MAX of them, in /var/lib/akari/lucent-events.json (root only). Lucent
fetches from its last number (GET /lucent/v1/events, lucent.py), so a Lucent
that was down catches up. Nothing is written while Akari is not paired: no
one would fetch it.

Who emits: host.py when an apt job ended (a role came or went, updates were
installed, or that failed), vpn.py when a device came or went, stacks.py
when a stack was updated, has newer images, failed or could not be backed
up, and
lucent.py's watch() when a service failed or runs again. This is the core:
no web stack, the akari command emits too."""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import time

from . import config

FILE = config.SYSTEM / "lucent-events.json"
PAIRING = config.SYSTEM / "lucent.json"
KEEP = 30 * 86400
MAX = 1000
TYPES = ("server.role_added", "server.role_removed", "server.role_failed", "server.updates_installed", "server.updates_failed",
         "service.failed", "service.recovered", "vpn.device_added", "vpn.device_removed",
         "stack.updated", "stack.update_available", "stack.failed", "stack.backup_failed", "container.died", "container.unhealthy")


def _paired() -> bool:
    return PAIRING.exists()


def _read() -> dict:
    with contextlib.suppress(OSError, ValueError):
        d = json.loads(FILE.read_text(encoding="utf-8"))
        if isinstance(d, dict):
            return {"seq": int(d.get("seq") or 0), "events": list(d.get("events") or []), "state": dict(d.get("state") or {})}
    return {"seq": 0, "events": [], "state": {}}


def _change(fn) -> dict:
    """Read, change and write the outbox under a lock (akarid and the akari command may both write)."""
    FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(FILE.with_suffix(".lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        d = _read()
        fn(d)
        now = time.time()
        d["events"] = [e for e in d["events"] if now - e.get("at", now) < KEEP][-MAX:]
        tmp = FILE.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
        os.replace(tmp, FILE)
        return d


def emit(kind: str, subject: str, data: dict | None = None) -> int | None:
    """One event; its number, or None when Akari is not paired (or the outbox cannot be written)."""
    if kind not in TYPES or not _paired():
        return None
    out = {}

    def add(d):
        d["seq"] += 1
        out["seq"] = d["seq"]
        d["events"].append({"seq": d["seq"], "at": int(time.time()), "type": kind, "subject": str(subject)[:200], "data": data or {}})
    try:
        _change(add)
    except OSError:
        return None
    return out.get("seq")


def after(n: int, limit: int = 200) -> list[dict]:
    limit = max(1, min(int(limit or 200), 500))
    return [e for e in _read()["events"] if e.get("seq", 0) > n][:limit]


def remember(key: str, value) -> object:
    """A value the emitters keep between looks (the services that had failed); returns the old one."""
    old = {}

    def put(d):
        old["v"] = d["state"].get(key)
        d["state"][key] = value
    with contextlib.suppress(OSError):
        _change(put)
    return old.get("v")
