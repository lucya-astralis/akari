#!/usr/bin/python3 -I
"""The welcome after signing in at the console or over SSH: Akari's mark, and
beside it what is worth knowing at a glance, as Ubuntu's sysinfo does.

pam_motd runs /etc/update-motd.d/* as root at every login; 10-akari runs
this file. It stands alone (no akari imports, standard library only) and
asks nothing slow: the update count is what akarid last found (apt.json),
Docker is asked over its socket with a short timeout. Whatever is not there
is left out rather than shown as an error.

    python3 motd.py            the welcome, coloured
    NO_COLOR=1 python3 motd.py without colour

In English, or in German where the system speaks German (LANG de_*, from the
environment or /etc/default/locale; AKARI_LANG=de|en overrides): german() and
L() are also what the console (console.py) and the manager (manager.py) use.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import socket
import subprocess
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE = Path("/var/lib/akari")
AKARID = Path(os.environ.get("AKARI_AKARID_UNIT", "/usr/lib/systemd/system/akarid.service"))   # the Desktop role (akari-web)

# the mark: wings in Facet's violet, head and tail white (the fastfetch logo, smaller)
LOGO = [
    "     \x01▄█\x02",
    "    \x01▄█▀\x02 ▄▄▄▄",
    "   \x01▄█▀\x02 ▄███▀",
    "  \x01▄█▀\x02 ▄███▀ ▄▄▄▄",
    " \x01▄█▀\x02 ▄███▀ ▄███▀",
    "\x01▄█▀\x02 ▄███▀ ▄███▀",
]
WIDTH = 16

COLOUR = not os.environ.get("NO_COLOR")
VIOLET, WHITE, DIM, KEY, OK, WARN, RESET, BOLD = (
    ("\033[38;5;141m", "\033[97m", "\033[38;5;245m", "\033[38;5;141m", "\033[38;5;114m", "\033[38;5;221m", "\033[0m", "\033[1m")
    if COLOUR else ("",) * 8)


def german() -> bool:
    """Whether the console speaks German: AKARI_LANG, then the locale, then the system's."""
    v = os.environ.get("AKARI_LANG") or next((os.environ[k] for k in ("LC_ALL", "LC_MESSAGES", "LANG") if os.environ.get(k)), "")
    if not v:
        with contextlib.suppress(OSError):
            m = re.search(r'^\s*LANG="?([^"\s]+)', Path("/etc/default/locale").read_text(), re.M)
            v = m.group(1) if m else ""
    return v.lower().startswith("de")


def L(de: str, en: str) -> str:
    """The German text or the English one, as the console speaks."""
    return de if german() else en


def num(s: str) -> str:
    """A decimal number as the language writes it: 0,5 or 0.5."""
    return s.replace(".", ",") if german() else s


def _run(*cmd: str, timeout: float = 2) -> str:
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout
    return ""


def _json(path: Path) -> dict:
    with contextlib.suppress(OSError, ValueError):
        return json.loads(path.read_text(encoding="utf-8"))
    return {}


def version() -> str:
    """The Akari OS release (version.py, loaded by its path: this file stands alone)."""
    import importlib.util
    with contextlib.suppress(Exception):
        spec = importlib.util.spec_from_file_location("akari_version", HERE / "version.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod.release()
    return ""


def debian() -> str:
    with contextlib.suppress(OSError):
        v = Path("/etc/debian_version").read_text().strip()
        code = re.search(r"^VERSION_CODENAME=(\S+)", Path("/etc/os-release").read_text(), re.M)
        return f"Debian {v}" + (f" ({code.group(1)})" if code else "")
    return ""


def address() -> str | None:
    out = _run("ip", "-4", "-o", "route", "get", "1.1.1.1").split()
    if "src" in out:
        return out[out.index("src") + 1]
    for line in _run("ip", "-4", "-o", "addr", "show", "scope", "global").splitlines():
        parts = line.split()
        if "inet" in parts:
            return parts[parts.index("inet") + 1].split("/")[0]
    return None


def _gb(n: float) -> str:
    return num(f"{n / 1e9:.1f}") + " GB"


def _bar(frac: float) -> str:
    """A percentage, coloured by how full."""
    pct = round(frac * 100)
    c = OK if pct < 75 else WARN if pct < 90 else "\033[38;5;203m" if COLOUR else ""
    return f"{c}{pct} %{RESET}"


def uptime() -> str:
    with contextlib.suppress(OSError, ValueError):
        s = int(float(Path("/proc/uptime").read_text().split()[0]))
        d, h, m = s // 86400, s % 86400 // 3600, s % 3600 // 60
        parts = ([f"{d} {L('Tag' if d == 1 else 'Tage', 'day' if d == 1 else 'days')}"] if d else []) + \
            ([f"{h} {L('Std.', 'h')}"] if h else []) + ([f"{m} {L('Min.', 'min')}"] if not d else [])
        return ", ".join(parts) or L("gerade eben", "just now")
    return ""


def load() -> str:
    with contextlib.suppress(OSError):
        one, five, fifteen = os.getloadavg()
        cpus = os.cpu_count() or 1
        return num(f"{one:.2f} {five:.2f} {fifteen:.2f}") + f"{DIM} · {cpus} {L('Kern' if cpus == 1 else 'Kerne', 'core' if cpus == 1 else 'cores')}{RESET}"
    return ""


def memory() -> str:
    with contextlib.suppress(OSError, ValueError, KeyError):
        info = {l.split(":")[0]: int(l.split()[1]) * 1024 for l in Path("/proc/meminfo").read_text().splitlines()}
        total, avail = info["MemTotal"], info["MemAvailable"]
        return f"{_gb(total - avail)} / {_gb(total)}  {_bar((total - avail) / total)}"
    return ""


def disk(path: str = "/") -> str:
    with contextlib.suppress(OSError):
        u = shutil.disk_usage(path)
        return f"{_gb(u.used)} / {_gb(u.total)}  {_bar(u.used / u.total)}"
    return ""


def updates() -> str:
    s = _json(STATE / "apt.json")
    n = s.get("count")
    if n is None:
        return ""
    return f"{WARN}{n} {L('verfügbar', 'available')}{RESET}{DIM} · akari → Updates{RESET}" if n else f"{OK}{L('aktuell', 'up to date')}{RESET}"


def docker() -> str:
    """Running containers, over the socket (no docker CLI needed, nothing slow)."""
    path = "/var/run/docker.sock"
    if not os.path.exists(path):
        return ""
    with contextlib.suppress(OSError, ValueError), socket.socket(socket.AF_UNIX) as s:
        s.settimeout(1)
        s.connect(path)
        s.sendall(b"GET /v1.43/info HTTP/1.0\r\nHost: docker\r\n\r\n")
        raw = b""
        while chunk := s.recv(65536):
            raw += chunk
        info = json.loads(raw.split(b"\r\n\r\n", 1)[1])
        on, all_ = info.get("ContainersRunning", 0), info.get("Containers", 0)
        return L(f"{on} von {all_} Containern laufen", f"{on} of {all_} containers running") if all_ else L("keine Container", "no containers")
    return ""


def services() -> str:
    """Whether all of systemd's services are well (Dienste app: which are not)."""
    out = _run("systemctl", "list-units", "--type=service", "--state=failed", "--no-legend", "--plain")
    n = len([l for l in out.splitlines() if l.strip()])
    return f"{OK}{L('alle in Ordnung', 'all well')}{RESET}" if not n else f"{WARN}{n} {L('fehlgeschlagen', 'failed')}{RESET}{DIM} · akari → {L('Dienste', 'Services')}{RESET}"


def lucent() -> str:
    p = _json(STATE / "lucent.json")
    if not p.get("issuer"):
        return ""
    # a Lucent on this machine (from the Docker app) has an inside address: say where it is instead
    if re.match(r"^https?://(0\.0\.0\.0|127\.|localhost|lucya-lucent)", p.get("lucent_url") or p["issuer"]):
        return f"{L('gekoppelt', 'paired')}{DIM} · {L('auf diesem Rechner, Port 8060', 'on this machine, port 8060')}{RESET}"
    return f"{L('gekoppelt', 'paired')}{DIM} · {p['issuer']}{RESET}"


def accounts() -> str:
    """Who is in the desktop right now (akari-session@<name> units)."""
    out = _run("systemctl", "list-units", "--state=active", "--no-legend", "--plain", "akari-session@*.service")
    names = sorted({m.group(1) for m in re.finditer(r"akari-session@(.+?)\.service", out)})
    return ", ".join(names) if names else ""


def lines() -> list[str]:
    ip = address()
    v = version()
    rows = [
        ("", f"{WHITE}Akari OS{RESET} {v}{DIM} · {debian()}{RESET}" if v else f"{WHITE}Akari OS{RESET}"),
        ("", ""),
        (L("Im Browser", "In a browser"), f"{WHITE}https://{ip}/{RESET}" if ip else f"{WARN}{L('keine Netzwerkadresse', 'no network address')}{RESET}") if AKARID.exists() else
        ("SSH", f"{WHITE}ssh {ip}{RESET}{DIM} · {L('ohne Oberfläche im Browser (Rolle Desktop)', 'no interface in the browser (Desktop role)')}{RESET}" if ip else f"{WARN}{L('keine Netzwerkadresse', 'no network address')}{RESET}"),
        (L("Läuft seit", "Up for"), uptime()),
        (L("Last", "Load"), load()),
        (L("Speicher", "Memory"), memory()),
        (L("Platte", "Disk"), disk("/")),
        ("Updates", updates()),
        (L("Im Desktop", "In the desktop"), accounts()),
        (L("Dienste", "Services"), services()),
        ("Docker", docker()),
        ("Lucent", lucent()),
    ]
    info = [(f"{KEY}{k:<14}{RESET} {v}" if k else v) for k, v in rows if v or not k]
    logo = [l.replace("\x01", VIOLET).replace("\x02", WHITE) + RESET for l in LOGO]
    plain = [l.replace("\x01", "").replace("\x02", "") for l in LOGO]
    out = [""]
    for i in range(max(len(logo), len(info))):
        mark = (" " + logo[i] + " " * (WIDTH - len(plain[i]))) if i < len(logo) else " " * (WIDTH + 1)
        out.append(f"{mark}  {info[i] if i < len(info) else ''}".rstrip())
    # the manager, on a line of its own so it is not missed
    out += ["", f"  {VIOLET}›{RESET} {L('Diesen Rechner verwalten', 'Manage this machine')}: {WHITE}{BOLD}akari{RESET}"
                f"{DIM}  ·  {L('Rollen, Dienste, Updates', 'roles, services, updates')}  ·  akari --help{RESET}"]
    return out + [""]


if __name__ == "__main__":
    # a clean screen first: the login prompt and the QR code above it are done with
    if COLOUR:
        print("\033[H\033[2J", end="")
    print("\n".join(lines()))
