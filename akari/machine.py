"""How this machine is, for the monitoring of the lab (lucent/CONNECTOR.md, section 8).

Lucent asks once a minute with the connector secret and brings the answer to
the tool that watches the servers (arca). Nothing to install and nothing to
set up here: pairing Akari with Lucent is all of it. The form is the one
arca's own agent sends for servers that do not run Akari.

Load and traffic are the mean since the last question, kept apart from what
stats.py keeps for the desktop."""

from __future__ import annotations

import contextlib
import os
import re
import time
from pathlib import Path

from . import config, dockersock, host, services, stats

# networks the machine has for itself: their addresses say nothing about where it is
INNER = re.compile(r"^(lo|docker|br-|veth|virbr|cni|flannel|cali|podman|lxc|tap)")
SENSORS = ("coretemp", "k10temp", "zenpower", "cpu_thermal", "acpitz", "soc_thermal")
HWMON = Path("/sys/class/hwmon")
_last: tuple[float, tuple[int, int], tuple[int, int]] | None = None


def _traffic() -> tuple[int, int]:
    rx = tx = 0
    with contextlib.suppress(OSError):
        for line in Path("/proc/net/dev").read_text().splitlines()[2:]:
            name, _, rest = line.partition(":")
            v = rest.split()
            if len(v) > 8 and not INNER.match(name.strip()):
                rx, tx = rx + int(v[0]), tx + int(v[8])
    return rx, tx


def _rates() -> tuple[float | None, dict]:
    global _last
    now, cpu, net = time.monotonic(), stats._cpu_times()[0], _traffic()
    if _last is None:                      # the first question: a short look instead of none
        _last = (now, cpu, net)
        time.sleep(0.3)
        now, cpu, net = time.monotonic(), stats._cpu_times()[0], _traffic()
    at, cpu0, net0 = _last
    _last = (now, cpu, net)
    dt = max(0.1, now - at)
    busy = 100 * (cpu[0] - cpu0[0]) / max(1, cpu[1] - cpu0[1])
    return round(min(100, max(0, busy)), 1), {"rx": max(0, round((net[0] - net0[0]) / dt)), "tx": max(0, round((net[1] - net0[1]) / dt))}


def _temperature() -> float | None:
    best = None
    with contextlib.suppress(OSError):
        for chip in HWMON.iterdir():
            with contextlib.suppress(OSError, ValueError):
                if (chip / "name").read_text().strip() not in SENSORS:
                    continue
                for f in chip.glob("temp*_input"):
                    v = int(f.read_text())
                    if 0 < v < 150000:
                        best = max(best or 0, v / 1000)
    return best


def _containers() -> tuple[str, list[dict] | None]:
    if not dockersock.available():
        return "", None
    try:
        rows = dockersock.containers()
    except dockersock.DockerUnavailable:
        return "silent", None
    out = []
    for c in rows:
        labels, status = c.get("Labels") or {}, c.get("Status") or ""
        out.append({"name": (c.get("Names") or ["/?"])[0].lstrip("/"), "image": c.get("Image", ""), "state": c.get("State", ""),
                    "health": "unhealthy" if "(unhealthy)" in status else "healthy" if "(healthy)" in status else "",
                    "stack": labels.get("com.docker.compose.project") or "",
                    "ports": sorted({p["PublicPort"] for p in c.get("Ports") or [] if p.get("PublicPort")})})
    return "open", out


def _failed() -> list[str] | None:
    try:
        return services.failed()
    except Exception:                      # systemctl did not answer: not known, not "none"
        return None


def report() -> dict:
    busy, net = _rates()
    mem = stats._mem()
    docker, containers = _containers()
    up = None
    with contextlib.suppress(OSError, ValueError):
        up = float(Path("/proc/uptime").read_text().split()[0])
    return {
        "name": config.HOSTNAME, "agent": f"akari-os {config.installed_version()}", "os": f"{config.os_name()} ({config.base()})",
        "kernel": os.uname().release, "virt": host._virt() or "", "uptime": up,
        "addresses": [a.split("/")[0] for i in host.network()["interfaces"] if not INNER.match(i["name"] or "") for a in i["addresses"]],
        "cpu": {"percent": busy, "cores": os.cpu_count(), "load": os.getloadavg()[0]},
        "mem": {"total": mem["total"], "used": mem["used"]},
        "swap": {"total": mem["swap_total"], "used": mem["swap_used"]} if mem["swap_total"] else None,
        "disks": [{"mount": d["mount"], "total": d["used"] + d["free"], "used": d["used"]} for d in host.disks()],
        "net": net, "temp": _temperature(), "failed": _failed(), "updates": len(host.upgradable()),
        "docker": docker, "containers": containers,
    }
