"""Web addresses for what runs in containers, and the reverse proxy: this machine's Caddy, or another server's.

Two ways a container's web app gets a name with HTTPS:

  this machine   Caddy, which already serves Akari on 443, also serves names
                 of one's own: cloud.example.org → a port on this machine.
                 The certificate is Let's Encrypt's (public: the name points
                 here and 80/443 are reachable from outside) or Caddy's own
                 (internal: for names in the home network). Each name may be
                 for everyone or only for the local networks.
  another server a reverse proxy elsewhere (Nginx Proxy Manager, Traefik,
                 another Akari …) forwards to this machine. Its addresses are
                 named here: the firewall then can open a container's port to
                 that proxy only (Firewall → Container-Ports: "Reverse Proxy"),
                 and Caddy trusts its X-Forwarded-For, so Akari sees who really
                 asks.

Safe by default: a name only ever leads to a port on this machine
(127.0.0.1), never to Akari's own doors (akarid 8130, Lucent's door 8131) or
another host; every site sends nosniff, a strict referrer and no Server
header, public ones HSTS. What Akari writes is checked by `caddy validate`
before Caddy reloads; a file Caddy refuses is not kept.

/etc/akari/proxy.json is the plan; from it Akari writes
/etc/akari/caddy/sites/akari.caddy and /etc/akari/caddy/global/akari.caddy,
which Akari's Caddyfile imports."""

from __future__ import annotations

import contextlib
import ipaddress
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from .netcfg import plain

STORE = Path(os.environ.get("AKARI_PROXY", "/etc/akari/proxy.json"))
CADDY_DIR = Path(os.environ.get("AKARI_CADDY_DIR", "/etc/akari/caddy"))
CADDYFILE = Path(os.environ.get("AKARI_CADDYFILE", "/etc/akari/Caddyfile"))
SITES = CADDY_DIR / "sites" / "akari.caddy"
GLOBAL = CADDY_DIR / "global" / "akari.caddy"
HOST = re.compile(r"^(?=.{1,253}\Z)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\Z")
RESERVED = {22, 80, 443, 2222, 8130, 8131}
LAN = ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8", "fd00::/8", "fe80::/10", "::1/128"]
TLS = ("public", "internal")
ACCESS = ("any", "lan")


class ProxyError(ValueError):
    pass


def installed() -> bool:
    return bool(shutil.which("caddy")) and CADDYFILE.exists()


def _run(*cmd: str, timeout: float = 30, env: dict | None = None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
    except (OSError, subprocess.SubprocessError) as e:
        return subprocess.CompletedProcess(cmd, 127, "", f"{cmd[0]}: {e.__class__.__name__}")


def load() -> dict:
    s = {"sites": [], "external": {"on": False, "addresses": []}}
    with contextlib.suppress(OSError, ValueError):
        d = json.loads(STORE.read_text(encoding="utf-8"))
        if isinstance(d, dict):
            s["sites"] = [x for x in d.get("sites") or [] if isinstance(x, dict) and x.get("host")]
            ext = d.get("external") or {}
            s["external"] = {"on": bool(ext.get("on")), "addresses": [str(a) for a in ext.get("addresses") or []]}
    return s


def _store(s: dict) -> None:
    STORE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STORE.with_suffix(".tmp")
    tmp.write_text(json.dumps(s, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o644)
    os.replace(tmp, STORE)


def external_addresses() -> list[str]:
    """The other server's addresses, when a reverse proxy elsewhere is in use (the firewall reads them)."""
    s = load()["external"]
    return s["addresses"] if s["on"] else []


# ---------- checking ----------

def check_site(site: dict, others: list[dict]) -> dict:
    host = str(site.get("host") or "").strip().lower().rstrip(".")
    if not HOST.match(host) or host.replace(".", "").isdigit():
        raise ProxyError("Ein Name wie cloud.example.org oder nas.heim.lan, ohne https:// und ohne Pfad.")
    if any(o["host"] == host for o in others):
        raise ProxyError("Diesen Namen gibt es schon.")
    try:
        port = int(site.get("port"))
    except (TypeError, ValueError):
        raise ProxyError("Der Port ist eine Zahl: der Port, den der Container auf diesem Rechner veröffentlicht.") from None
    if not 1 <= port <= 65535 or port in RESERVED:
        raise ProxyError("Dieser Port gehört Akari selbst oder ist keiner. Den Port des Containers nehmen, etwa 8080.")
    tls = site.get("tls") or ("internal" if host.endswith((".lan", ".local", ".home", ".internal", ".home.arpa")) else "public")
    if tls not in TLS:
        raise ProxyError("Zertifikat: public (Let's Encrypt) oder internal (Caddys eigenes).")
    if tls == "public" and host.endswith((".local", ".lan", ".home", ".internal", ".home.arpa")):
        raise ProxyError("Für Namen im Heimnetz gibt es kein öffentliches Zertifikat: internal wählen.")
    access = site.get("access") or "any"
    if access not in ACCESS:
        raise ProxyError("Wer darf: any (alle) oder lan (nur die lokalen Netze).")
    stack = str(site.get("stack") or "")[:40]
    return {"host": host, "port": port, "tls": tls, "access": access, "stack": stack,
            "created": int(site.get("created") or time.time())}


def check_external(ext: dict) -> dict:
    out = []
    for a in ext.get("addresses") or []:
        a = str(a).strip()
        if not a:
            continue
        try:
            net = ipaddress.ip_network(plain(a), strict=False)
        except ValueError:
            raise ProxyError(f"„{a}“ ist keine Adresse: so wie 192.168.1.5 oder 192.168.1.0/28.") from None
        if net.prefixlen < (24 if net.version == 4 else 64):
            raise ProxyError(f"„{a}“ ist zu weit: nur die Adresse des Reverse Proxys, höchstens ein /24.")
        out.append(str(net))
    on = bool(ext.get("on"))
    if on and not out:
        raise ProxyError("Die Adresse des anderen Servers fehlt.")
    return {"on": on, "addresses": out}


# ---------- Caddy's files ----------

def sites_text(s: dict) -> str:
    out = ["# Akari OS: web addresses, written from /etc/akari/proxy.json (proxy.py).",
           "# Changes here are overwritten: use Docker → Adressen or akari proxy.", ""]
    for x in s["sites"]:
        out.append(f"{x['host']} {{")
        if x["tls"] == "internal":
            out.append("\ttls internal")
        if x["access"] == "lan":
            # client_ip: behind the other server's reverse proxy, the address it forwards for (trusted_proxies);
            # remote_ip there would be the proxy's own, in the LAN, and let everyone in
            m = "client_ip" if _caddy_version() >= (2, 8) else "remote_ip"
            if m == "remote_ip" and s["external"]["on"]:
                raise ProxyError("Nur im lokalen Netz geht hinter einem anderen Reverse Proxy erst mit Caddy 2.8; "
                                 "dort den Zugang begrenzen oder hier „alle“ wählen.")
            out += [f"\t@outside not {m} {' '.join(LAN)}", "\trespond @outside \"Nur im lokalen Netz.\" 403"]
        out += ["\theader {", "\t\tX-Content-Type-Options nosniff", "\t\tReferrer-Policy strict-origin-when-cross-origin", "\t\t-Server"]
        if x["tls"] == "public":
            out.append("\t\tStrict-Transport-Security \"max-age=31536000\"")
        out.append("\t}")
        ext = s["external"]["addresses"] if s["external"]["on"] else []
        if ext and _caddy_version() < (2, 7):
            # before 2.7 there is no server-wide trusted_proxies: the app then gets the other proxy's
            # X-Forwarded-For through reverse_proxy's own (and nobody else's)
            out += [f"\treverse_proxy 127.0.0.1:{x['port']} {{", f"\t\ttrusted_proxies {' '.join(ext)}", "\t}"]
        else:
            out.append(f"\treverse_proxy 127.0.0.1:{x['port']}")
        out += ["}", ""]
    return "\n".join(out)


_VERSION: tuple[int, int] | None = None


def _caddy_version() -> tuple[int, int]:
    global _VERSION
    if _VERSION is None:
        _VERSION = (0, 0)
        with contextlib.suppress(Exception):
            m = re.search(r"v?(\d+)\.(\d+)", _run("caddy", "version", timeout=10).stdout)
            if m:
                _VERSION = (int(m[1]), int(m[2]))
    return _VERSION


def global_text(s: dict) -> str:
    out = ["# Akari OS: Caddy's global options from /etc/akari/proxy.json (proxy.py)."]
    if s["external"]["on"] and s["external"]["addresses"] and _caddy_version() >= (2, 7):
        # requests that come through the other server: its X-Forwarded-For counts, nobody else's
        out += ["servers {", f"\ttrusted_proxies static {' '.join(s['external']['addresses'])}", "}"]
    return "\n".join(out) + "\n"


def _write(path: Path, text: str) -> str | None:
    old = path.read_text(encoding="utf-8") if path.exists() else None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    os.chmod(path, 0o644)
    return old


def apply(s: dict) -> None:
    """Write, let Caddy check the whole configuration, reload; a refused one goes back to what was."""
    if not installed():
        raise ProxyError("Webadressen brauchen Caddy, das mit der Rolle Desktop kommt.")
    if "/etc/akari/caddy/sites/" not in CADDYFILE.read_text(encoding="utf-8"):
        raise ProxyError(f"{CADDYFILE} liest die Adressen nicht ein (von Hand geändert?): die Zeilen „import /etc/akari/caddy/…“ "
                         "aus der Fassung des Pakets übernehmen (.dpkg-dist).")
    olds = {SITES: _write(SITES, sites_text(s)), GLOBAL: _write(GLOBAL, global_text(s))}
    # validate sets up what it checks (an internal CA among it): in a storage of its own, thrown away, not
    # in root's home and not in Caddy's (/var/lib/caddy belongs to the user caddy)
    with tempfile.TemporaryDirectory(prefix="akari-caddy-") as tmp:
        r = _run("caddy", "validate", "--adapter", "caddyfile", "--config", str(CADDYFILE), timeout=60,
                 env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": tmp, "XDG_DATA_HOME": tmp, "XDG_CONFIG_HOME": tmp})
    if r.returncode != 0:
        for p, old in olds.items():
            p.unlink(missing_ok=True) if old is None else p.write_text(old, encoding="utf-8")
        line = next((ln for ln in reversed((r.stderr or r.stdout).splitlines()) if ln.strip()), "?")
        raise ProxyError("Caddy nimmt das so nicht an: " + line[-300:])
    r = _run("systemctl", "reload", "caddy.service", timeout=60)
    if r.returncode != 0:
        raise ProxyError("Caddy lädt die Adressen nicht neu: " + (r.stderr.strip().splitlines() or ["?"])[-1])


# ---------- changing ----------

def set_site(site: dict, old_host: str | None = None) -> dict:
    s = load()
    others = [x for x in s["sites"] if x["host"] != (old_host or str(site.get("host") or "").strip().lower())]
    x = check_site(site, others)
    new = {**s, "sites": sorted(others + [x], key=lambda y: y["host"])}
    apply(new)
    _store(new)
    return x


def remove_site(host: str) -> None:
    s = load()
    rest = [x for x in s["sites"] if x["host"] != host]
    if len(rest) == len(s["sites"]):
        raise ProxyError("Diese Adresse gibt es nicht.")
    new = {**s, "sites": rest}
    apply(new)
    _store(new)


def set_external(ext: dict) -> dict:
    s = load()
    new = {**s, "external": check_external(ext)}
    apply(new)
    _store(new)
    with contextlib.suppress(Exception):            # "Reverse Proxy" in the firewall means these addresses now
        from . import firewall
        firewall.refresh()
    return new["external"]


def state() -> dict:
    s = load()
    published = []
    with contextlib.suppress(Exception):
        from . import dockersock
        published = dockersock.published()
    by_port = {}
    for p in published:
        if p["port"].endswith("/tcp"):
            by_port.setdefault(int(p["port"].split("/")[0]), p)
    sites = [{**x, "target": by_port.get(x["port"]), "url": f"https://{x['host']}"} for x in s["sites"]]
    from . import console
    return {"installed": installed(), "sites": sites, "external": s["external"], "address": console.address(),
            "ports": [{"port": int(p["port"].split("/")[0]), "container": p["container"], "stack": p["stack"], "ip": p["ip"]}
                      for p in published if p["port"].endswith("/tcp")],
            "store": str(STORE), "file": str(SITES)}
