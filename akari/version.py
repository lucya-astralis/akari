"""Which Akari OS this is.

Every package has a version of its own (debian/versions) and goes up only in
a release that changed something in it: an update downloads what changed,
not everything. The release a machine is at is therefore the newest version
among its Akari packages. Run from a source checkout (the dev VM, the
tests), it is the release at the top of debian/changelog.

Standard library only: motd.py loads this file by its path."""

from __future__ import annotations

import contextlib
import re
from pathlib import Path

STATUS = Path("/var/lib/dpkg/status")
SOURCE = Path(__file__).resolve().parent.parent / "debian" / "changelog"
PACKAGES = ("akari", "akari-web", "akari-server", "akari-shell", "akari-desktop", "akari-role-container", "akari-role-files")
_cache: tuple[float, dict[str, str]] | None = None


def key(v: str) -> tuple:
    """Enough of dpkg's order for Akari's versions: 1.2.10 > 1.2.9, 1.2.1+git… > 1.2.1."""
    m = re.match(r"(\d+(?:\.\d+)*)(.*)", v)
    if not m:
        return ((), v)
    return (tuple(int(x) for x in m.group(1).split(".")), m.group(2))


def packages() -> dict[str, str]:
    """The Akari packages installed here and their versions, as dpkg has them."""
    global _cache
    try:
        mtime = STATUS.stat().st_mtime
    except OSError:
        return {}
    if _cache and _cache[0] == mtime:
        return dict(_cache[1])
    out: dict[str, str] = {}
    with contextlib.suppress(OSError):
        for block in STATUS.read_text(encoding="utf-8", errors="replace").split("\n\n"):
            if "Package: akari" not in block:
                continue
            f = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line and not line.startswith(" "))
            if f.get("Package") in PACKAGES and f.get("Status", "").endswith(" installed"):
                out[f["Package"]] = f.get("Version", "")
    _cache = (mtime, out)
    return dict(out)


def source() -> str:
    """The release at the top of debian/changelog, when this runs from a checkout."""
    with contextlib.suppress(OSError):
        m = re.match(r"\S+ \(([^)]+)\)", SOURCE.read_text(encoding="utf-8"))
        if m:
            return m.group(1)
    return ""


def release() -> str:
    """The Akari OS release: from a checkout its changelog, installed the newest Akari package."""
    if SOURCE.exists():
        return source()
    pkgs = packages()
    return max(pkgs.values(), key=key) if pkgs else ""
