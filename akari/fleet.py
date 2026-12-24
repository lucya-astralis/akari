"""The fleet: the machines one manages from here, over SSH, with no server in the middle.

Every Akari can lead: it has a fleet key of its own (/var/lib/akari/fleet), and
its list of machines (/etc/akari/fleet.json). The machine where one opens the
Server-Manager is, for that moment, the centre; there is no fixed one.

Joining, as pairing works:

  1. On the new machine: sudo akari fleet join LEADER. It fetches the leader's
     public fleet key (GET /api/fleet/key) and asks to join
     (POST /api/fleet/join) with its address and its SSH host key.
  2. Both show a code made of both keys (code()). Nothing else vouches for the
     leader's key: it came over a connection anyone in between could have
     answered. So the new machine asks whether the leader shows the same code,
     and only then makes the account akari-fleet, that may sign in with that key
     only and run nothing but akari (a forced command, akari-fleet-shell, and
     sudoers for /usr/bin/akari).
  3. On the leader the request waits until someone who manages compares the
     codes too and accepts it; then the machine is in the list, its host key in
     the fleet's known_hosts.

The leader then asks each machine `akari status --json`, and can run akari
there (plan apply, update install, ...), always as akari-fleet over SSH with
the host key checked. akari fleet leave on a machine undoes 2."""

from __future__ import annotations

import contextlib
import hashlib
import ipaddress
import json
import os
import re
import secrets
import shlex
import subprocess
import threading
import time
from pathlib import Path

DIR = Path(os.environ.get("AKARI_FLEET_DIR", "/var/lib/akari/fleet"))
KEY = DIR / "id_ed25519"
KNOWN = DIR / "known_hosts"
REQUESTS = DIR / "requests.json"
MEMBERS = Path(os.environ.get("AKARI_FLEET", "/etc/akari/fleet.json"))
USER = "akari-fleet"
LEADER_KEY = re.compile(r"ssh-ed25519 [A-Za-z0-9+/=]{40,}( \S+)?")
CODE_LETTERS = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"       # none that look alike
SHELL = "/usr/bin/akari-fleet-shell"
SUDOERS = Path("/etc/sudoers.d/akari-fleet")
NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}\Z")
HOSTKEY = re.compile(r"^ssh-ed25519 [A-Za-z0-9+/=]{40,}\Z")
WAIT = 15 * 60               # a request to join is forgotten after this
MAX_REQUESTS = 10
MAX_FROM_ONE = 3             # of them from one address
_asking = threading.Lock()   # requests come in side by side, and all are in one file
# what the leader may run on a machine (akari-fleet-shell checks the first word after akari)
ALLOWED = {"status", "plan", "update", "roles", "role", "service", "firewall", "network", "share", "host", "user"}


class FleetError(ValueError):
    pass


def _run(*cmd: str, stdin: str | None = None, timeout: float = 30) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, input=stdin, capture_output=True, text=True, timeout=timeout)


def _read(p: Path, default):
    with contextlib.suppress(OSError, ValueError):
        return json.loads(p.read_text(encoding="utf-8"))
    return default


def _write(p: Path, data, mode: int = 0o600) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.chmod(tmp, mode)
    os.replace(tmp, p)


# ---------- the leader's side ----------

def key() -> str:
    """The fleet's public key, made the first time it is asked for."""
    if not KEY.exists():
        DIR.mkdir(parents=True, exist_ok=True)
        os.chmod(DIR, 0o700)
        r = _run("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", f"akari-fleet@{os.uname().nodename}", "-f", str(KEY))
        if r.returncode != 0:
            raise FleetError("ssh-keygen: " + r.stderr.strip())
    return KEY.with_suffix(".pub").read_text(encoding="utf-8").strip()


def code(leader_key: str, host_key: str) -> str:
    """Four groups of four both sides show: the same only if both have the same two keys. Someone in
    between may choose keys for both sides until the codes agree, so it is long (80 bits) and each
    try is slow; six digits took a moment to match."""
    h = hashlib.pbkdf2_hmac("sha256", f"{leader_key.split()[1]}|{host_key.split()[1]}".encode(), b"akari fleet code 2", 20_000)
    n = int.from_bytes(h[:10], "big")
    s = "".join(CODE_LETTERS[n >> 5 * i & 31] for i in range(16))
    return " ".join(s[i:i + 4] for i in range(0, 16, 4))


def same_code(a: str, b: str) -> bool:
    """Compared as a person types it: without the spaces, small letters too."""
    a, b = ("".join(str(x or "").split()).upper() for x in (a, b))
    return bool(a) and a == b


def members() -> list[dict]:
    return _read(MEMBERS, [])


def requests() -> list[dict]:
    now = time.time()
    return [r for r in _read(REQUESTS, []) if now - r.get("at", 0) < WAIT]


def _net(address: str) -> str:
    """Whom an address stands for: itself; with IPv6 its /64, one machine has all of that."""
    try:
        ip = ipaddress.ip_address((address or "").partition("%")[0])
    except ValueError:
        return address or ""
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return str(ip) if ip.version == 4 else str(ipaddress.ip_network((ip, 64), strict=False))


def _crowded(reqs: list[dict]) -> dict | None:
    """The oldest request of the address that has the most open, if one has more than one."""
    by: dict[str, list[dict]] = {}
    for r in reqs:
        by.setdefault(r.get("from", ""), []).append(r)
    most = max(by.values(), key=len, default=[])
    return min(most, key=lambda r: r["at"]) if len(most) > 1 else None


def ask_to_join(name: str, host: str, port: int, host_key: str, origin: str = "") -> dict:
    """A machine asks to join (no account: it is only a request; someone who manages accepts it)."""
    name = (name or "").strip().lower()
    if not NAME.match(name):
        raise FleetError("Der Name des Rechners ist ungültig.")
    if not HOSTKEY.match((host_key or "").strip()):
        raise FleetError("Der Host-Schlüssel fehlt oder ist kein ed25519-Schlüssel.")
    if not re.fullmatch(r"[A-Za-z0-9.:\-\[\]]{1,255}", host or ""):
        raise FleetError("Die Adresse ist ungültig.")
    if not 1 <= int(port or 22) <= 65535:
        raise FleetError("Der Port ist ungültig.")
    # anyone may ask, so a request that waits is never replaced by another key under its name:
    # someone else could put theirs in its place, with a code made to look the same
    origin = _net(origin)
    with _asking:
        open_ = requests()
        same = next((r for r in open_ if r["name"] == name), None)
        if same and same["host_key"] != host_key.strip():
            raise FleetError("Für diesen Namen wartet schon eine Anfrage mit einem anderen Schlüssel. Erst annehmen oder ablehnen.")
        reqs = [r for r in open_ if r["name"] != name]
        if sum(r.get("from", "") == origin for r in reqs) >= MAX_FROM_ONE:
            raise FleetError("Von dieser Adresse warten schon genug Anfragen. Erst annehmen oder ablehnen.")
        if len(reqs) >= MAX_REQUESTS:
            # full: whoever asked most gives a place, so nobody can hold all of them
            out = _crowded(reqs)
            if not out:
                raise FleetError("Zu viele offene Anfragen. Erst die anderen annehmen oder ablehnen.")
            reqs = [r for r in reqs if r["id"] != out["id"]]
        r = {"id": secrets.token_hex(6), "name": name, "host": host, "port": int(port or 22), "host_key": host_key.strip(),
             "code": code(key(), host_key.strip()), "at": time.time(), "from": origin}
        _write(REQUESTS, reqs + [r])
    return {"code": r["code"], "leader": os.uname().nodename}


def accept(rid: str) -> dict:
    with _asking:
        reqs = requests()
        r = next((x for x in reqs if x["id"] == rid or same_code(x["code"], rid)), None)
        if not r:
            raise FleetError("Diese Anfrage gibt es nicht (mehr).")
        m = {"name": r["name"], "host": r["host"], "port": r["port"], "host_key": r["host_key"], "added": int(time.time())}
        _write(MEMBERS, [x for x in members() if x["name"] != m["name"]] + [m], 0o644)
        _write(REQUESTS, [x for x in reqs if x["id"] != r["id"]])
    _known()
    return m


def reject(rid: str) -> None:
    with _asking:
        _write(REQUESTS, [x for x in requests() if x["id"] != rid])


def remove(name: str) -> None:
    ms = members()
    if not any(m["name"] == name for m in ms):
        raise FleetError("Diesen Rechner gibt es in der Flotte nicht.")
    _write(MEMBERS, [m for m in ms if m["name"] != name], 0o644)
    _known()


def _known() -> None:
    """The fleet's known_hosts: each machine's host key under its address, so ssh checks it."""
    lines = []
    for m in members():
        h = m["host"] if int(m.get("port") or 22) == 22 else f"[{m['host']}]:{m['port']}"
        lines.append(f"{h} {m['host_key']}")
    DIR.mkdir(parents=True, exist_ok=True)
    KNOWN.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")


def ssh(m: dict, *args: str, stdin: str | None = None, timeout: float = 30) -> subprocess.CompletedProcess:
    """akari ARGS on a machine of the fleet, as akari-fleet, with its host key checked."""
    key()
    cmd = ["ssh", "-T", "-i", str(KEY), "-o", f"UserKnownHostsFile={KNOWN}", "-o", "StrictHostKeyChecking=yes",
           "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "IdentitiesOnly=yes", "-p", str(m.get("port") or 22),
           f"{USER}@{m['host']}", shlex.join(["akari", *args])]
    try:
        return _run(*cmd, stdin=stdin, timeout=timeout)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 124, "", "keine Antwort")


def status(m: dict) -> dict:
    r = ssh(m, "status", "--json", timeout=20)
    if r.returncode != 0:
        why = (r.stderr.strip().splitlines() or ["?"])[-1]
        return {"name": m["name"], "host": m["host"], "reachable": False, "error": why}
    try:
        return {"name": m["name"], "host": m["host"], "reachable": True, **json.loads(r.stdout)}
    except ValueError:
        return {"name": m["name"], "host": m["host"], "reachable": False, "error": "keine Antwort von akari"}


def overview() -> list[dict]:
    """Every machine's state, asked at the same time."""
    from concurrent.futures import ThreadPoolExecutor
    ms = members()
    if not ms:
        return []
    with ThreadPoolExecutor(max_workers=min(8, len(ms))) as pool:
        return list(pool.map(status, ms))


# ---------- the member's side ----------

def host_key() -> str:
    with contextlib.suppress(OSError):
        return " ".join(Path("/etc/ssh/ssh_host_ed25519_key.pub").read_text(encoding="utf-8").split()[:2])
    raise FleetError("Dieser Rechner hat keinen ed25519-Host-Schlüssel für SSH.")


def allow(leader_key: str) -> None:
    """The account akari-fleet: signs in with the leader's key only, runs akari only (akari-fleet-shell, sudoers)."""
    if not LEADER_KEY.fullmatch(leader_key.strip()):
        raise FleetError("Der Schlüssel des Leiters ist kein ed25519-Schlüssel.")
    if _run("id", USER).returncode != 0:
        r = _run("useradd", "--system", "--create-home", "--home-dir", f"/var/lib/{USER}", "--shell", "/bin/sh",
                 "--comment", "Akari OS fleet (akari over SSH, from the leader)", USER)
        if r.returncode != 0:
            raise FleetError("useradd: " + r.stderr.strip())
    home = Path(f"/var/lib/{USER}")
    ssh_dir = home / ".ssh"
    ssh_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    line = f'restrict,command="{SHELL}" {leader_key.strip()}'
    ak = ssh_dir / "authorized_keys"
    have = ak.read_text(encoding="utf-8").splitlines() if ak.exists() else []
    if line not in have:
        ak.write_text("\n".join([*have, line]) + "\n", encoding="utf-8")
    os.chmod(ak, 0o600)
    _run("chown", "-R", f"{USER}:{USER}", str(ssh_dir))
    tmp = SUDOERS.with_suffix(".tmp")
    tmp.write_text(f"# Akari OS: the fleet's leader runs akari here, nothing else (fleet.py)\n{USER} ALL=(root) NOPASSWD: /usr/bin/akari\n", encoding="utf-8")
    os.chmod(tmp, 0o440)
    if _run("visudo", "-cf", str(tmp)).returncode != 0:
        tmp.unlink(missing_ok=True)
        raise FleetError("sudoers für akari-fleet ist ungültig.")
    os.replace(tmp, SUDOERS)


def leave() -> None:
    SUDOERS.unlink(missing_ok=True)
    _run("userdel", "--remove", USER)


def shell(original: str | None) -> int:
    """akari-fleet-shell: the only thing the leader's key runs. One akari command, no shell between."""
    import sys
    try:
        args = shlex.split(original or "")
    except ValueError:
        args = []
    if len(args) < 2 or args[0] != "akari" or args[1] not in ALLOWED:
        print("akari-fleet: nur akari-Befehle der Flotte.", file=sys.stderr)
        return 2
    os.execvp("sudo", ["sudo", "-n", "/usr/bin/akari", *args[1:]])
    return 1
