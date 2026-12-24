"""The network, changed safely: an address per port, and a way back.

Akari writes what it sets as systemd-networkd files of its own,
/etc/systemd/network/10-akari-<port>.network: DHCP, or a fixed address with
its gateway and name servers. Named 10-akari, they come before what netplan or
cloud-init made (10-netplan-*), so networkd takes Akari's. Where ifupdown has
the port (Debian's installer sets it up so), its lines in
/etc/network/interfaces are commented out and networkd takes over; the old file
is kept for the way back.

A change of the network can cut off whoever makes it, above all over SSH or in
the browser on another machine. So every change waits to be kept: it is made,
and a timer (akari-net-revert, a unit of its own, 90 seconds) puts back what
was there unless the change is confirmed before, from wherever the machine is
reachable now. The commands that touch the network run as units of their own
too (systemd-run): akarid has no CAP_NET_ADMIN, and a unit outlives the
connection it may cut.

    netcfg.ports()                    each port: what it has now, who sets it up, Akari's setting
    netcfg.change(port, setting)      make it, the way back armed
    netcfg.keep() / netcfg.revert()   keep it, or go back now
"""

from __future__ import annotations

import contextlib
import ipaddress
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

NETWORKD = Path(os.environ.get("AKARI_NETWORKD", "/etc/systemd/network"))
IFUPDOWN = Path(os.environ.get("AKARI_IFUPDOWN", "/etc/network/interfaces"))
RESOLV = Path(os.environ.get("AKARI_RESOLV", "/etc/resolv.conf"))
PENDING = Path(os.environ.get("AKARI_NET_PENDING", "/var/lib/akari/net-pending.json"))
REVERT_UNIT = "akari-net-revert"
WAIT = 90
PORT = re.compile(r"^[A-Za-z0-9_.:@-]{1,15}\Z")


ADDRESS = re.compile(r"[0-9A-Fa-f:.]+(%[A-Za-z0-9_.-]{1,15})?(/[0-9.]{1,15})?")


class NetError(ValueError):
    pass


def plain(v) -> str:
    """An address as written, for ipaddress to read: that takes anything after a % (a port's name),
    also spaces and line breaks, which would end up in a configuration file. ValueError."""
    v = str(v or "").strip()
    if not ADDRESS.fullmatch(v):
        raise ValueError(v)
    return v


def boot_id() -> str:
    with contextlib.suppress(OSError):
        return Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip()
    return ""


def stale(p: dict | None) -> bool:
    """A change that waited to be kept when the machine went down: its timer went with it."""
    return bool(p) and (p["boot"] != boot_id() if "boot" in p else p["left"] == 0)


def _run(*cmd: str, timeout: float = 30) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def _as_unit(*cmd: str, wait: bool = True) -> None:
    """A command that changes the network, in a unit of its own (full root, and it outlives the caller)."""
    args = ["systemd-run", "--quiet", "--collect", "--service-type=exec"]
    _run(*args, *(["--wait"] if wait else []), *cmd, timeout=60)


def file_for(port: str) -> Path:
    return NETWORKD / f"10-akari-{port}.network"


def _active(unit: str) -> bool:
    return _run("systemctl", "is-active", unit).stdout.strip() == "active"


# ---------- what is there ----------

def _ifupdown_has(port: str) -> bool:
    with contextlib.suppress(OSError):
        return bool(re.search(rf"^\s*(iface|auto|allow-hotplug)\s+{re.escape(port)}\b", IFUPDOWN.read_text(), re.M))
    return False


def setting(port: str) -> dict | None:
    """Akari's own setting for a port, read back from its file."""
    f = file_for(port)
    if not f.exists():
        return None
    s = {"mode": "static", "address": "", "gateway": "", "dns": []}
    for line in f.read_text(encoding="utf-8").splitlines():
        k, _, v = line.partition("=")
        k, v = k.strip(), v.strip()
        if k == "DHCP" and v in ("yes", "ipv4"):
            s["mode"] = "dhcp"
        elif k == "Address" and not s["address"]:
            s["address"] = v
        elif k == "Gateway":
            s["gateway"] = v
        elif k == "DNS":
            s["dns"] += v.split()
    return s


def ports() -> list[dict]:
    links, addrs = [], {}
    with contextlib.suppress(ValueError):
        links = json.loads(_run("ip", "-j", "addr").stdout or "[]")
    out = []
    for l in links:
        name = l.get("ifname", "")
        if l.get("link_type") != "ether" or name.startswith(("veth", "docker", "br-")):
            continue
        a4 = [a for a in l.get("addr_info", []) if a.get("family") == "inet" and a.get("scope") == "global"]
        out.append({
            "name": name, "mac": l.get("address"),
            "up": l.get("operstate") == "UP",
            "addresses": [f"{a['local']}/{a['prefixlen']}" for a in l.get("addr_info", []) if a.get("scope") == "global"],
            "dhcp": any(a.get("dynamic") for a in a4),
            "by": "akari" if file_for(name).exists() else "ifupdown" if _ifupdown_has(name) else "networkd" if _active("systemd-networkd") else "?",
            "setting": setting(name),
        })
    return out


def resolver() -> str:
    return "resolved" if _active("systemd-resolved") else "file"


# ---------- a setting, checked ----------

def check(port: str, s: dict) -> dict:
    if not PORT.match(port or "") or not Path(f"/sys/class/net/{port}").exists():
        raise NetError("Diesen Anschluss gibt es nicht.")
    mode = s.get("mode")
    dns = [d.strip() for d in (s.get("dns") or []) if str(d).strip()]
    for d in dns:
        try:
            ipaddress.ip_address(plain(d))
        except ValueError:
            raise NetError(f"{d} ist keine IP-Adresse für DNS.") from None
    if mode == "dhcp":
        return {"mode": "dhcp", "address": "", "gateway": "", "dns": dns}
    if mode != "static":
        raise NetError("Automatisch (DHCP) oder fest.")
    try:
        net = ipaddress.ip_interface(plain(s.get("address")))
    except ValueError:
        raise NetError("Die Adresse mit Präfix, zum Beispiel 192.168.1.10/24.") from None
    if net.network.prefixlen == net.max_prefixlen:
        raise NetError("Die Adresse braucht ihr Präfix, zum Beispiel /24.")
    gw = (s.get("gateway") or "").strip()
    if gw:
        try:
            g = ipaddress.ip_address(plain(gw))
        except ValueError:
            raise NetError("Das Gateway ist keine IP-Adresse.") from None
        if g not in net.network:
            raise NetError(f"Das Gateway {gw} liegt nicht im Netz {net.network}.")
    return {"mode": "static", "address": str(net), "gateway": gw, "dns": dns}


def text(port: str, s: dict) -> str:
    out = ["# Akari OS: this port as set in Akari (netcfg.py). Akari writes this file again when it changes.",
           "[Match]", f"Name={port}", "", "[Network]"]
    if s["mode"] == "dhcp":
        out.append("DHCP=yes")
    else:
        out.append(f"Address={s['address']}")
        if s["gateway"]:
            out.append(f"Gateway={s['gateway']}")
    out += [f"DNS={d}" for d in s["dns"]]
    if s["mode"] == "dhcp" and s["dns"]:
        out += ["", "[DHCPv4]", "UseDNS=no", "", "[IPv6AcceptRA]", "UseDNS=no"]       # one's own name servers, not the router's
    return "\n".join(out) + "\n"


# ---------- change, keep, go back ----------

def pending() -> dict | None:
    with contextlib.suppress(OSError, ValueError):
        p = json.loads(PENDING.read_text(encoding="utf-8"))
        p["left"] = max(0, int(p["until"] - time.time()))
        return p
    return None


def _read(p: Path) -> str | None:
    with contextlib.suppress(OSError):
        return p.read_text(encoding="utf-8")
    return None


def change(port: str, s: dict) -> dict:
    """Make it, with the way back armed: unless keep() comes within WAIT seconds, revert() runs."""
    if pending():
        raise NetError("Eine Änderung am Netzwerk wartet noch darauf, behalten zu werden.")
    s = check(port, s)
    before = {"port": port, "file": _read(file_for(port)), "ifupdown": _read(IFUPDOWN) if _ifupdown_has(port) else None,
              "resolv": _read(RESOLV) if s["dns"] and resolver() == "file" and not RESOLV.is_symlink() else None,
              "until": time.time() + WAIT, "boot": boot_id(), "setting": s}
    PENDING.parent.mkdir(parents=True, exist_ok=True)
    PENDING.write_text(json.dumps(before), encoding="utf-8")
    os.chmod(PENDING, 0o600)
    # the way back first: whatever happens next, in 90 seconds it is as before
    _run("systemctl", "reset-failed", f"{REVERT_UNIT}.service", f"{REVERT_UNIT}.timer")
    code = Path(__file__).resolve().parents[1]           # where this akari is (/usr/lib/akari, or a checkout)
    _run("systemd-run", "--quiet", f"--unit={REVERT_UNIT}", f"--on-active={WAIT}", "--timer-property=AccuracySec=1s",
         sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {str(code)!r}); from akari import netcfg; netcfg.revert()")
    NETWORKD.mkdir(parents=True, exist_ok=True)
    file_for(port).write_text(text(port, s), encoding="utf-8")
    os.chmod(file_for(port), 0o644)
    if before["ifupdown"] is not None:
        # ifupdown lets go of the port: its lines stay, commented, and come back with revert()
        lines, inside = [], False
        for line in before["ifupdown"].splitlines():
            w = line.split()
            starts = bool(w) and w[0] in ("auto", "allow-hotplug", "iface", "mapping", "source", "allow-auto")
            if starts:
                inside = len(w) > 1 and w[1] == port
            lines.append(f"#akari# {line}" if (inside or (starts and port in w[1:])) and line.strip() else line)
        IFUPDOWN.write_text("\n".join(lines) + "\n", encoding="utf-8")
    if before["resolv"] is not None:
        RESOLV.write_text("# Akari OS (netcfg.py)\n" + "".join(f"nameserver {d}\n" for d in s["dns"]), encoding="utf-8")
    # now the network itself, from a unit: ifupdown down for this port, networkd up and reading
    script = (f"{'ip addr flush dev ' + port + '; ' if before['ifupdown'] is not None else ''}"
              "systemctl enable --now systemd-networkd.service >/dev/null 2>&1; "
              f"networkctl reload; networkctl reconfigure {port}")
    _as_unit("sh", "-c", script, wait=False)
    return pending() or {}


def keep() -> None:
    if not pending():
        raise NetError("Es wartet keine Änderung.")
    _run("systemctl", "stop", f"{REVERT_UNIT}.timer", f"{REVERT_UNIT}.service")
    PENDING.unlink(missing_ok=True)


def revert() -> None:
    """Back to how it was before the change that waits (the timer runs this, or one asks for it)."""
    p = pending()
    if not p:
        return
    port = p["port"]
    _files_back(p)
    PENDING.unlink(missing_ok=True)
    _run("systemctl", "stop", f"{REVERT_UNIT}.timer")
    back = f"networkctl reload; networkctl reconfigure {port}"
    if p["ifupdown"] is not None:
        back = f"ip addr flush dev {port}; networkctl reload; ifup --force {port}"
    _as_unit("sh", "-c", back, wait=False)


def at_boot() -> None:
    """Before the network comes up (akari-firewall.service): a change nobody kept before the machine
    went down goes back, so a restart always leads to the network that worked."""
    p = pending()
    if stale(p):
        _files_back(p)
        PENDING.unlink(missing_ok=True)


def _files_back(p: dict) -> None:
    port = p["port"]
    if p["file"] is None:
        file_for(port).unlink(missing_ok=True)
    else:
        file_for(port).write_text(p["file"], encoding="utf-8")
    if p["ifupdown"] is not None:
        IFUPDOWN.write_text(p["ifupdown"], encoding="utf-8")
    if p["resolv"] is not None:
        RESOLV.write_text(p["resolv"], encoding="utf-8")


def drop(port: str) -> None:
    """Akari lets go of a port: its file goes, networkd or ifupdown do what they did before Akari."""
    if not PORT.match(port or "") or not file_for(port).exists():
        raise NetError("Akari richtet diesen Anschluss nicht ein.")
    file_for(port).unlink()
    _as_unit("sh", "-c", f"networkctl reload; networkctl reconfigure {port}", wait=False)
