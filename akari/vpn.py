"""The VPN (the role vpn, WireGuard): into one's own network from anywhere.

What the VPN is lives in /etc/akari/vpn.json, readable and the machine's plan
for it: the port, the VPN's own network (10.8.0.0/24 by default, this machine
is its .1), the address devices reach it at from outside, the DNS server they
use, and the devices, each with its name, its address in the VPN, its public
key and where its traffic goes ("lan": only into the networks of this machine;
"all": everything, the machine is then the device's way into the internet).
From it Akari writes /etc/wireguard/akari0.conf (root only) and
wg-quick@akari0 runs it; a change to the devices is read with `wg syncconf`,
so connected devices stay connected.

The machine's private key is /etc/wireguard/akari0.key (0600). A device's
private key is made here and given out once, as a QR code and as a file: Akari
keeps only its public key. Lost? Remove the device and add it again.

Forwarding: akari-role-vpn ships /usr/lib/sysctl.d/60-akari-vpn.conf, and the
interface brings an nft table of its own (inet akari_vpn) that masquerades
what comes from the VPN, so the network behind needs no route back. Docker
drops forwarded packets in its own chain; the interface lets its own through
DOCKER-USER, when Docker is there.

akarid has no CAP_NET_ADMIN: wg and nft run in a unit of their own (_priv),
as the firewall does it."""

from __future__ import annotations

import base64
import contextlib
import ipaddress
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from .netcfg import plain

STORE = Path(os.environ.get("AKARI_VPN", "/etc/akari/vpn.json"))
WG_DIR = Path(os.environ.get("AKARI_WG_DIR", "/etc/wireguard"))
IFACE = "akari0"
UNIT = f"wg-quick@{IFACE}.service"
CONF = WG_DIR / f"{IFACE}.conf"
KEY = WG_DIR / f"{IFACE}.key"
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.-]{0,31}\Z")
HOST = re.compile(r"^(?=.{1,253}\Z)[A-Za-z0-9]([A-Za-z0-9-]{0,62}[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]{0,62}[A-Za-z0-9])?)*\Z")
ROUTES = ("lan", "all")
DEFAULT = {"port": 51820, "subnet": "10.8.0.0/24", "endpoint": "", "dns": "", "peers": []}
SKIP_IFACES = re.compile(r"^(lo|docker\d*|br-.*|veth.*|virbr.*|akari0|wg.*|tun.*|tap.*)$")
FRESH = 180            # a handshake younger than this: the device is connected


class VpnError(ValueError):
    pass


def installed() -> bool:
    return bool(shutil.which("wg") or Path("/usr/bin/wg").exists()) and bool(shutil.which("wg-quick") or Path("/usr/bin/wg-quick").exists())


def _run(*cmd: str, stdin: str | None = None, timeout: float = 30) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, input=stdin, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as e:
        return subprocess.CompletedProcess(cmd, 127, "", f"{cmd[0]}: {e.__class__.__name__}")


def _priv(*cmd: str, stdin: str | None = None) -> subprocess.CompletedProcess:
    """A command that needs CAP_NET_ADMIN: as root at the console directly, from akarid in a unit of its own."""
    if os.geteuid() == 0 and not os.environ.get("INVOCATION_ID"):
        return _run(*cmd, stdin=stdin)
    return _run("systemd-run", "--quiet", "--collect", "--wait", "--pipe", "--service-type=exec", *cmd, stdin=stdin, timeout=60)


# ---------- what is set ----------

def load() -> dict:
    s = {**DEFAULT, "peers": []}
    with contextlib.suppress(OSError, ValueError):
        d = json.loads(STORE.read_text(encoding="utf-8"))
        if isinstance(d, dict):
            s.update({k: d[k] for k in DEFAULT if k in d})
    s["peers"] = [_clean_peer(p) for p in s["peers"] if isinstance(p, dict) and p.get("name") and p.get("public_key")]
    return s


def _clean_peer(p: dict) -> dict:
    return {"name": str(p["name"]), "address": str(p.get("address") or ""), "public_key": str(p["public_key"]),
            "route": p.get("route") if p.get("route") in ROUTES else "lan", "created": int(p.get("created") or 0),
            "by": str(p.get("by") or "")}


def _store(s: dict) -> None:
    STORE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STORE.with_suffix(".tmp")
    tmp.write_text(json.dumps(s, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o644)              # public keys and addresses only: the plan of the machine
    os.replace(tmp, STORE)


def port() -> int:
    return int(load()["port"])


def check_settings(new: dict, old: dict) -> dict:
    s = {**old}
    if "port" in new and new["port"] not in (None, ""):
        try:
            p = int(new["port"])
        except (TypeError, ValueError):
            raise VpnError("Der Port ist eine Zahl zwischen 1024 und 65535.") from None
        if not 1024 <= p <= 65535:
            raise VpnError("Der Port ist eine Zahl zwischen 1024 und 65535.")
        s["port"] = p
    if "endpoint" in new and new["endpoint"] is not None:
        e = str(new["endpoint"]).strip().lower()
        if e and not _is_host(e):
            raise VpnError("Die Adresse von außen: ein Name wie heim.example.org oder eine IP-Adresse, ohne Port.")
        s["endpoint"] = e
    if "dns" in new and new["dns"] is not None:
        d = str(new["dns"]).strip()
        if d:
            try:
                ipaddress.ip_address(plain(d))
            except ValueError:
                raise VpnError("Der DNS-Server ist eine IP-Adresse, zum Beispiel 192.168.1.1.") from None
        s["dns"] = d
    if "subnet" in new and new["subnet"]:
        try:
            net = ipaddress.ip_network(str(new["subnet"]).strip(), strict=True)
        except ValueError:
            raise VpnError("Das Netz des VPN: zum Beispiel 10.8.0.0/24.") from None
        if net.version != 4 or not net.is_private or not 16 <= net.prefixlen <= 28:
            raise VpnError("Das Netz des VPN ist ein privates IPv4-Netz zwischen /16 und /28.")
        if s["peers"] and str(net) != s["subnet"]:
            raise VpnError("Das Netz ändert sich nur, solange kein Gerät eingetragen ist.")
        if any(net.overlaps(lan) for lan in lans()):
            raise VpnError("Dieses Netz gibt es hier schon. Ein anderes wählen, zum Beispiel 10.8.0.0/24.")
        s["subnet"] = str(net)
    return s


def _is_host(e: str) -> bool:
    with contextlib.suppress(ValueError):
        ipaddress.ip_address(plain(e.strip("[]")))
        return True
    return bool(HOST.match(e))


def lans() -> list[ipaddress.IPv4Network]:
    """The networks this machine is in (not Docker's, not the VPN's): where "lan" lets a device in."""
    out = []
    with contextlib.suppress(ValueError):
        for link in json.loads(_run("ip", "-j", "-4", "addr").stdout or "[]"):
            if SKIP_IFACES.match(link.get("ifname") or ""):
                continue
            for a in link.get("addr_info", []):
                if a.get("scope") == "global" and a.get("local"):
                    net = ipaddress.ip_interface(f"{a['local']}/{a.get('prefixlen', 32)}").network
                    if net.is_private and net not in out:
                        out.append(net)
    return out


# ---------- keys ----------

def genkey() -> tuple[str, str]:
    """A WireGuard key pair (private, public), from wg."""
    priv = _run("wg", "genkey").stdout.strip()
    pub = _run("wg", "pubkey", stdin=priv + "\n").stdout.strip()
    if not _is_key(priv) or not _is_key(pub):
        raise VpnError("wg macht keine Schlüssel. Ist die Rolle VPN da?")
    return priv, pub


def _is_key(k: str) -> bool:
    with contextlib.suppress(ValueError):
        return len(base64.b64decode(k, validate=True)) == 32
    return False


def server_key() -> tuple[str, str]:
    """This machine's key pair: made once, kept root-only in /etc/wireguard."""
    if KEY.exists():
        priv = KEY.read_text(encoding="utf-8").strip()
    else:
        priv, _ = genkey()
        WG_DIR.mkdir(parents=True, exist_ok=True)
        os.chmod(WG_DIR, 0o700)
        tmp = KEY.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(priv + "\n")
        os.replace(tmp, KEY)
    pub = _run("wg", "pubkey", stdin=priv + "\n").stdout.strip()
    return priv, pub


# ---------- the files ----------

def server_address(s: dict) -> ipaddress.IPv4Interface:
    net = ipaddress.ip_network(s["subnet"])
    return ipaddress.ip_interface(f"{next(net.hosts())}/{net.prefixlen}")


def next_address(s: dict) -> str:
    net = ipaddress.ip_network(s["subnet"])
    used = {str(server_address(s).ip)} | {p["address"].split("/")[0] for p in s["peers"]}
    for h in net.hosts():
        if str(h) not in used:
            return f"{h}/32"
    raise VpnError("Im Netz des VPN ist kein Platz mehr für ein Gerät.")


def server_conf(s: dict, private_key: str) -> str:
    """akari0.conf, as wg-quick reads it."""
    me = server_address(s)
    nft = "/usr/lib/akari/vpn-nat"
    out = ["# Akari OS: the VPN, written from /etc/akari/vpn.json (vpn.py).",
           "# Changes here are overwritten: use Einstellungen → VPN or akari vpn.", "",
           "[Interface]", f"Address = {me}", f"ListenPort = {s['port']}", f"PrivateKey = {private_key}",
           f"PostUp = {nft} up {IFACE} {me.network}", f"PostDown = {nft} down {IFACE} {me.network}", ""]
    for p in s["peers"]:
        out += [f"# {p['name'].replace(chr(10), ' ')}", "[Peer]", f"PublicKey = {p['public_key']}", f"AllowedIPs = {p['address']}", ""]
    return "\n".join(out)


def client_conf(s: dict, peer: dict, private_key: str, server_public: str) -> str:
    """The device's file: what the WireGuard app reads from the QR code."""
    allowed = "0.0.0.0/0, ::/0" if peer["route"] == "all" else ", ".join([str(server_address(s).network), *map(str, lans())])
    endpoint = s["endpoint"] or _fallback_endpoint()
    if ":" in endpoint and not endpoint.startswith("["):
        endpoint = f"[{endpoint}]"
    out = ["[Interface]", f"# {peer['name']} · Akari OS", f"PrivateKey = {private_key}", f"Address = {peer['address']}"]
    if s["dns"]:
        out.append(f"DNS = {s['dns']}")
    out += ["", "[Peer]", f"PublicKey = {server_public}", f"AllowedIPs = {allowed}", f"Endpoint = {endpoint}:{s['port']}",
            "PersistentKeepalive = 25", ""]
    return "\n".join(out)


def _fallback_endpoint() -> str:
    from . import console
    return (console.address() or "").strip("[]")


def _write_conf(s: dict) -> None:
    priv, _ = server_key()
    WG_DIR.mkdir(parents=True, exist_ok=True)
    tmp = CONF.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(server_conf(s, priv))
    os.replace(tmp, CONF)


def _active() -> bool:
    return _run("systemctl", "is-active", "--quiet", UNIT).returncode == 0


def apply(s: dict, restart: bool = False) -> None:
    """Write akari0.conf and bring it to the interface: devices by syncconf, the port by a restart."""
    _write_conf(s)
    if s["peers"] or _active():
        if restart or not _active():
            r = _run("systemctl", "enable", "--now", UNIT) if not _active() else _run("systemctl", "restart", UNIT)
        else:
            stripped = _priv("wg-quick", "strip", IFACE)
            r = _priv("wg", "syncconf", IFACE, "/dev/stdin", stdin=stripped.stdout) if stripped.returncode == 0 else stripped
        if r.returncode != 0:
            raise VpnError("WireGuard startet nicht: " + ((r.stderr or r.stdout).strip().splitlines() or ["?"])[-1])
    # its port follows it in the firewall (firewall.py reads it from here)
    with contextlib.suppress(Exception):
        from . import firewall
        firewall.refresh()


def _need() -> None:
    if not installed():
        raise VpnError("Dafür braucht es die Rolle VPN.")


def settings(new: dict) -> dict:
    _need()
    old = load()
    s = check_settings(new, old)
    apply(s, restart=s["port"] != old["port"] or s["subnet"] != old["subnet"])
    _store(s)
    return state()


def add(name: str, route: str = "lan", by: str = "") -> dict:
    """A new device: its keys, its address, its file. The private key is in the answer only, never kept."""
    _need()
    s = load()
    name = (name or "").strip()
    if not NAME.match(name):
        raise VpnError("Der Name: bis 32 Zeichen, Buchstaben, Ziffern, Leerzeichen, - _ und Punkt.")
    if any(p["name"].lower() == name.lower() for p in s["peers"]):
        raise VpnError("Ein Gerät mit diesem Namen gibt es schon.")
    if route not in ROUTES:
        raise VpnError("Wohin: lan (nur ins Heimnetz) oder all (alles über diesen Rechner).")
    priv, pub = genkey()
    peer = {"name": name, "address": next_address(s), "public_key": pub, "route": route, "created": int(time.time()), "by": by}
    s["peers"].append(peer)
    apply(s)
    _store(s)
    _tell("vpn.device_added", peer)
    conf = client_conf(s, peer, priv, server_key()[1])
    return {"peer": peer, "conf": conf, "qr": qr_svg(conf), "endpoint_missing": not s["endpoint"]}


def remove(name: str) -> None:
    _need()
    s = load()
    rest = [p for p in s["peers"] if p["name"] != name]
    if len(rest) == len(s["peers"]):
        raise VpnError("Dieses Gerät gibt es nicht.")
    gone = next(p for p in s["peers"] if p["name"] == name)
    s["peers"] = rest
    apply(s)
    _store(s)
    _tell("vpn.device_removed", gone)


def _tell(kind: str, peer: dict) -> None:
    with contextlib.suppress(Exception):
        from . import outbox
        outbox.emit(kind, peer["name"], {"name": peer["name"], "address": peer["address"], "route": peer["route"]})


def qr_svg(text: str) -> str:
    r = _run("qrencode", "-t", "SVG", "-m", "2", "-l", "M", "-o", "-", stdin=text)
    return r.stdout if r.returncode == 0 and r.stdout.lstrip().startswith(("<?xml", "<svg")) else ""


def qr_terminal(text: str) -> str:
    r = _run("qrencode", "-t", "ANSIUTF8", "-m", "2", "-o", "-", stdin=text)
    return r.stdout if r.returncode == 0 else ""


# ---------- who is connected ----------

def parse_dump(raw: str, now: float | None = None) -> dict[str, dict]:
    """`wg show akari0 dump`: the first line is the interface, then one line per device, by public key."""
    now = time.time() if now is None else now
    out = {}
    for line in (raw or "").splitlines()[1:]:
        f = line.split("\t")
        if len(f) < 8:
            continue
        hs = int(f[4]) if f[4].isdigit() else 0
        out[f[0]] = {"endpoint": "" if f[2] == "(none)" else f[2], "handshake": hs or None,
                     "online": bool(hs) and now - hs < FRESH,
                     "rx": int(f[5]) if f[5].isdigit() else 0, "tx": int(f[6]) if f[6].isdigit() else 0}
    return out


def live() -> dict[str, dict]:
    if not installed() or not _active():
        return {}
    r = _priv("wg", "show", IFACE, "dump")
    return parse_dump(r.stdout) if r.returncode == 0 else {}


def state() -> dict:
    """For the page: whether the VPN is here, what is set, the devices and who is connected now."""
    s = load()
    on = installed()
    now = live() if on else {}
    return {"installed": on, "running": on and _active(), "port": s["port"], "subnet": s["subnet"], "endpoint": s["endpoint"],
            "suggest_endpoint": _fallback_endpoint() if on and not s["endpoint"] else "", "dns": s["dns"],
            "lans": [str(n) for n in lans()] if on else [], "store": str(STORE), "conf": str(CONF),
            "peers": [{**p, **now.get(p["public_key"], {"online": False, "handshake": None, "rx": 0, "tx": 0, "endpoint": ""})}
                      for p in s["peers"]]}
