"""The firewall: what may come in, and a way back if a rule cuts one off.

Off by default (as Debian ships); switched on, nothing comes in but what is
asked for: answers to what the machine itself started, loopback, ping (if
wanted), SSH, the ports of the roles that are here (roles.py: the Desktop
role's HTTPS, the file server's SMB, ...), and rules of one's own, each from
everywhere, from the local network only, or from one network.

Kept in /etc/akari/firewall.json; from it Akari writes /etc/akari/firewall.nft,
a table of its own (inet akari) that akari-firewall.service loads with nft.
Debian's /etc/nftables.conf is left alone. Docker publishes its containers'
ports past the input chain (through NAT and forwarding): so the table has a
forward chain of its own for them (Container-Ports), before Docker's. Each
published port is open from everywhere, the local networks, the reverse proxy
on another server (proxy.py), one network, or closed; a port nobody set
follows the default, which is the local networks. It decides only new
connections that Docker forwards to a container (ct status dnat), from outside
its bridges; containers among themselves, and the answers, pass. The same
ports go into the input chain where they are open, for docker-proxy (IPv6).

A change waits to be kept, as the network does (netcfg.py): it is loaded, and
akari-fw-revert (90 seconds) loads what was there unless keep() comes first."""

from __future__ import annotations

import contextlib
import ipaddress
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from .netcfg import boot_id, plain, stale

STORE = Path(os.environ.get("AKARI_FIREWALL", "/etc/akari/firewall.json"))
NFT = Path(os.environ.get("AKARI_FIREWALL_NFT", "/etc/akari/firewall.nft"))
PENDING = Path(os.environ.get("AKARI_FW_PENDING", "/var/lib/akari/fw-pending.json"))
UNIT = "akari-firewall.service"
REVERT_UNIT = "akari-fw-revert"
WAIT = 90
LAN = ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fd00::/8", "fe80::/10"]
PORT = re.compile(r"^(\d{1,5})(?:-(\d{1,5}))?/(tcp|udp)\Z")


class FirewallError(ValueError):
    pass


def _run(*cmd: str, timeout: float = 30, stdin: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, input=stdin, capture_output=True, text=True, timeout=timeout)


# ---------- what is set ----------

def load() -> dict:
    s = {"on": False, "ping": True, "ssh": True, "rules": [], "containers": {"default": "lan", "ports": {}}}
    with contextlib.suppress(OSError, ValueError):
        d = json.loads(STORE.read_text(encoding="utf-8"))
        if isinstance(d, dict):
            s.update({k: d[k] for k in ("on", "ping", "ssh", "rules") if k in d})
            if isinstance(d.get("containers"), dict):
                with contextlib.suppress(FirewallError):
                    s["containers"] = check_containers(d["containers"])
    return s


CONTAINER_FROM = ("any", "lan", "proxy", "closed")


def _container_from(v) -> str:
    v = str(v or "").strip()
    if v in CONTAINER_FROM:
        return v
    try:
        return str(ipaddress.ip_network(plain(v), strict=False))
    except ValueError:
        raise FirewallError("Container-Port: von überall (any), aus dem lokalen Netz (lan), nur vom Reverse Proxy (proxy), "
                            "gesperrt (closed) oder ein Netz wie 192.168.1.0/24.") from None


def check_containers(c: dict) -> dict:
    default = _container_from(c.get("default") or "lan")
    if default not in ("any", "lan", "proxy", "closed"):
        raise FirewallError("Für neue Container-Ports: any, lan, proxy oder closed.")
    ports = {}
    for k, v in (c.get("ports") or {}).items():
        m = re.match(r"^(\d{1,5})/(tcp|udp)\Z", str(k))
        if not m or not 0 < int(m[1]) < 65536:
            raise FirewallError(f"„{k}“ ist kein Port wie 8080/tcp.")
        ports[f"{int(m[1])}/{m[2]}"] = _container_from(v)
    return {"default": default, "ports": ports}


def _store(s: dict) -> None:
    STORE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STORE.with_suffix(".tmp")
    tmp.write_text(json.dumps(s, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o644)
    os.replace(tmp, STORE)


def check_rule(r: dict) -> dict:
    port = str(r.get("port") or "").strip().lower()
    if "/" not in port:
        port += "/tcp"
    m = PORT.match(port)
    if not m or not 0 < int(m[1]) < 65536 or (m[2] and not int(m[1]) < int(m[2]) < 65536):
        raise FirewallError("Ein Port wie 25565, 25565/udp oder 8000-8010/tcp.")
    src = str(r.get("from") or "any").strip()
    if src not in ("any", "lan"):
        try:
            src = str(ipaddress.ip_network(plain(src), strict=False))
        except ValueError:
            raise FirewallError("Von überall, aus dem lokalen Netz, oder ein Netz wie 192.168.1.0/24.") from None
    return {"port": port, "from": src, "comment": str(r.get("comment") or "")[:80]}


def role_ports() -> list[dict]:
    """The ports of the roles that are here: they are open while their role is."""
    from . import roles
    out = []
    for r in roles.roles():
        if r["state"] in ("installed", "adding"):
            out += [{"port": p, "from": "any", "comment": r["name"], "role": r["id"]} for p in r.get("ports") or []]
    return out


def rules(s: dict) -> list[dict]:
    """Everything that is let in, as the page shows it: SSH, the roles', one's own."""
    base = [{"port": "22/tcp", "from": "any", "comment": "SSH", "role": "ssh"}] if s["ssh"] else []
    return base + role_ports() + [{**r, "role": None} for r in s["rules"]]


def text(s: dict) -> str:
    """The table, as nft reads it (one transaction: the old table goes, the new comes)."""
    out = ["# Akari OS: the firewall, written from /etc/akari/firewall.json (firewall.py).",
           "table inet akari", "delete table inet akari", ""]
    if not s["on"]:
        return "\n".join(out[:1] + ["table inet akari", "delete table inet akari"]) + "\n"
    out += ["table inet akari {", "  set lan4 { type ipv4_addr; flags interval; elements = { 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16 } }",
            "  set lan6 { type ipv6_addr; flags interval; elements = { fd00::/8, fe80::/10 } }",
            "  chain input {", "    type filter hook input priority filter; policy drop;",
            "    ct state established,related accept", "    ct state invalid drop", "    iif lo accept",
            "    meta l4proto ipv6-icmp accept comment \"IPv6 needs it (neighbours, routers)\""]
    if s["ping"]:
        out.append("    icmp type echo-request accept")
    for r in rules(s):
        proto, port = r["port"].split("/")[1], r["port"].split("/")[0].replace("-", "-")
        where = {"any": [""], "lan": ["ip saddr @lan4 ", "ip6 saddr @lan6 "]}.get(r["from"])
        if where is None:
            net = ipaddress.ip_network(r["from"])
            where = [f"{'ip' if net.version == 4 else 'ip6'} saddr {net} "]
        note = (r.get("comment") or "").replace('"', "'")
        for w in where:
            out.append(f"    {w}{proto} dport {port} accept" + (f" comment \"{note}\"" if note else ""))
    c = s.get("containers") or {"default": "lan", "ports": {}}
    proxies = _proxies()
    for key, src in sorted(c["ports"].items()):            # docker-proxy (IPv6, or no NAT) comes in here
        proto, port = key.split("/")[1], key.split("/")[0]
        for w in _sources(src, proxies):
            out.append(f"    {w}{proto} dport {port} accept comment \"Container\"")
    out += ["  }"]
    out += _forward(c, proxies)
    out += ["}"]
    return "\n".join(out) + "\n"


def _proxies() -> list[str]:
    with contextlib.suppress(Exception):
        from . import proxy
        return proxy.external_addresses()
    return []


def _sources(src: str, proxies: list[str]) -> list[str]:
    """nft's source matches for a container port's setting ("" is everyone; [] nobody)."""
    if src == "any":
        return [""]
    if src == "lan":
        return ["ip saddr @lan4 ", "ip6 saddr @lan6 "]
    if src == "closed":
        return []
    nets = proxies if src == "proxy" else [src]
    out = []
    for n in nets:
        net = ipaddress.ip_network(n, strict=False)
        out.append(f"{'ip' if net.version == 4 else 'ip6'} saddr {net} ")
    return out


def _forward(c: dict, proxies: list[str]) -> list[str]:
    """The chain for published container ports: before Docker's (priority filter - 5), and a drop here is final."""
    out = ["  chain forward {", "    type filter hook forward priority filter - 5; policy accept;",
           "    ct state != new accept", "    ct status dnat jump containers", "  }",
           "  chain containers {",
           "    iifname \"docker0\" return comment \"containers among themselves\"", "    iifname \"br-*\" return"]
    for key, src in sorted(c["ports"].items()):
        proto, port = key.split("/")[1], key.split("/")[0]
        for w in _sources(src, proxies):
            out.append(f"    {w}meta l4proto {proto} ct original proto-dst {port} accept")
        out.append(f"    meta l4proto {proto} ct original proto-dst {port} drop")
    for w in _sources(c["default"], proxies):
        out.append(f"    {w}accept comment \"Container-Ports: Standard\"")
    out += ["    drop", "  }"]
    return out


# ---------- load, keep, go back ----------

def pending() -> dict | None:
    with contextlib.suppress(OSError, ValueError):
        p = json.loads(PENDING.read_text(encoding="utf-8"))
        p["left"] = max(0, int(p["until"] - time.time()))
        return p
    return None


def _nft(*args: str, stdin: str | None = None) -> subprocess.CompletedProcess:
    """nft, in a unit of its own: akarid has no CAP_NET_ADMIN (and as root at the console it is the same)."""
    if os.geteuid() == 0 and not os.environ.get("INVOCATION_ID"):
        return _run("nft", *args, stdin=stdin)
    return _run("systemd-run", "--quiet", "--collect", "--wait", "--pipe", "--service-type=exec", "nft", *args, stdin=stdin, timeout=60)


def _load_nft(content: str) -> None:
    r = _nft("-c", "-f", "-", stdin=content)                  # checked first: a table nft refuses is never loaded
    if r.returncode != 0:
        raise FirewallError("nft nimmt das so nicht an: " + (r.stderr.strip().splitlines() or ["?"])[-1])
    NFT.parent.mkdir(parents=True, exist_ok=True)
    NFT.write_text(content, encoding="utf-8")
    r = _nft("-f", str(NFT))
    if r.returncode != 0:
        raise FirewallError("nft: " + (r.stderr.strip().splitlines() or ["?"])[-1])


def change(new: dict) -> dict:
    """The new setting, loaded at once, with the way back armed."""
    if pending():
        raise FirewallError("Eine Änderung an der Firewall wartet noch darauf, behalten zu werden.")
    old = load()
    s = {"on": bool(new.get("on", old["on"])), "ping": bool(new.get("ping", old["ping"])), "ssh": bool(new.get("ssh", old["ssh"])),
         "rules": [check_rule(r) for r in new.get("rules", old["rules"])],
         "containers": check_containers(new["containers"]) if new.get("containers") is not None else old["containers"]}
    PENDING.parent.mkdir(parents=True, exist_ok=True)
    PENDING.write_text(json.dumps({"old": old, "new": s, "until": time.time() + WAIT, "boot": boot_id()}), encoding="utf-8")
    os.chmod(PENDING, 0o600)
    code = Path(__file__).resolve().parents[1]
    _run("systemctl", "reset-failed", f"{REVERT_UNIT}.service", f"{REVERT_UNIT}.timer")
    _run("systemd-run", "--quiet", f"--unit={REVERT_UNIT}", f"--on-active={WAIT}", "--timer-property=AccuracySec=1s",
         sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {str(code)!r}); from akari import firewall; firewall.revert()")
    try:
        _load_nft(text(s))
    except FirewallError:
        _run("systemctl", "stop", f"{REVERT_UNIT}.timer")
        PENDING.unlink(missing_ok=True)
        raise
    _store(s)                    # akari-firewall.service loads it at boot (it does nothing while the firewall is off)
    return pending() or {}


def keep() -> None:
    if not pending():
        raise FirewallError("Es wartet keine Änderung.")
    _run("systemctl", "stop", f"{REVERT_UNIT}.timer", f"{REVERT_UNIT}.service")
    PENDING.unlink(missing_ok=True)


def revert() -> None:
    p = pending()
    if not p:
        return
    old = p["old"]
    _load_nft(text(old))
    _store(old)
    PENDING.unlink(missing_ok=True)
    _run("systemctl", "stop", f"{REVERT_UNIT}.timer")


def refresh() -> None:
    """Again from the stored setting (at boot, and when a role came or went: its ports follow it)."""
    p = pending()
    if stale(p):                 # the machine went down before anyone kept the change: back to what was
        revert()
        return
    s = load()
    if s["on"] and not p:
        _load_nft(text(s))


def container_ports(s: dict | None = None) -> list[dict]:
    """The ports containers publish now, each with who may reach it (its own setting, or the default)."""
    s = s or load()
    try:
        from . import dockersock
        pub = dockersock.published()
    except Exception:
        return []
    out, seen = [], set()
    for p in pub:
        if p["ip"].startswith("127.") or p["ip"] == "::1" or p["port"] in seen:
            continue                      # only this machine reaches it anyway
        seen.add(p["port"])
        own = s["containers"]["ports"].get(p["port"])
        out.append({**p, "from": own or s["containers"]["default"], "own": own is not None})
    return out


def state() -> dict:
    s = load()
    return {**s, "open": rules(s), "pending": pending(), "nft": str(NFT), "store": str(STORE),
            "docker": Path("/usr/bin/docker").exists() or Path("/usr/sbin/dockerd").exists(),
            "container_ports": container_ports(s), "proxies": _proxies()}


def main() -> None:
    """akari-firewall.service: load the table at boot, and a network nobody kept goes back before it comes up."""
    from . import netcfg
    try:
        netcfg.at_boot()
    except (OSError, KeyError) as e:       # the firewall comes up all the same
        print(f"netcfg: {e!r}", file=sys.stderr)
    refresh()
