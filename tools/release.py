#!/usr/bin/env python3
"""Which packages go up in a release, and to what.

    tools/release.py 1.2.2            writes debian/versions
    tools/release.py 1.2.2 --dry      only says what it would do
    tools/release.py 1.2.2 --also akari-shell   raises one more by hand
    tools/release.py --suffix +git20261206.abc1234
                                      a testing build (akari-distro's CI): only the
                                      packages changed since the tag get the suffix

Compares the tree (committed or not) with the newest release tag (v*): a
package whose files changed gets the new release's version, the others keep
theirs, so an update downloads only what changed. Which files are whose is
the table below, as debian/rules installs them. A changed stanza in
debian/control raises that package; debian/rules is not read (a change there
is named, decide with --also). The release itself (debian/changelog) is
written by hand, as before."""

from __future__ import annotations

import argparse
import fnmatch
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERSIONS = ROOT / "debian" / "versions"

# the first match wins; a path in more than one package lists them all
OWNERS: list[tuple[str, tuple[str, ...]]] = [
    ("akari/static/assets/cursors/*", ("akari-web", "akari-desktop")),   # the browser's cursors, and X's built from them
    ("akari/static/*", ("akari-web",)),
    ("akari/*", ("akari",)),
    ("system/systemd/akarid.service", ("akari-web",)),
    ("system/systemd/akari-session@.service", ("akari-web",)),
    ("system/caddy/*", ("akari-web",)),
    ("system/pam.d/*", ("akari-web",)),
    ("system/systemd/*", ("akari",)),
    ("system/sudoers.d/*", ("akari",)),
    ("system/motd/*", ("akari",)),
    ("system/bin/*", ("akari",)),
    ("system/apt/*", ("akari",)),
    ("system/server/*", ("akari-server",)),
    ("system/vpn/*", ("akari-role-vpn",)),
    ("system/console/*", ("akari-shell",)),
    ("image/rootfs/usr/share/fonts/*", ("akari-shell",)),
    ("image/rootfs/usr/share/akari/zsh/*", ("akari-shell",)),
    ("image/rootfs/usr/share/akari/fastfetch/*", ("akari-shell",)),
    ("image/rootfs/etc/xdg/fastfetch/*", ("akari-shell",)),
    ("image/rootfs/etc/skel/.zshrc", ("akari-shell",)),
    ("tools/vendor.sh", ("akari-shell",)),            # what goes into vendor/ (oh-my-zsh, p10k, gitstatusd, Meslo)
    ("image/cursors/*", ("akari-desktop",)),
]
# in no package
IGNORED = ("tests/*", "tools/*", "design/*", "docs/*", ".github/*", "README.md", "LICENSE", "NOTICE", "TRADEMARKS.md",
           "Dockerfile", "compose*.yaml", "requirements*.txt", "requirements*.lock", ".git*", "debian/changelog", "debian/versions",
           "debian/copyright", "debian/source/*", "image/*")


def git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(ROOT), *args], check=True, capture_output=True, text=True).stdout


def read_versions(text: str) -> dict[str, str]:
    return dict(line.split()[:2] for line in text.splitlines() if line.strip() and not line.startswith("#"))


def stanzas(control: str) -> dict[str, str]:
    out = {}
    for block in control.strip().split("\n\n"):
        m = re.search(r"^Package: (\S+)", block, re.M)
        if m:
            out[m.group(1)] = block.strip()
    return out


def owners(path: str) -> tuple[str, ...] | None:
    if m := re.match(r"debian/(akari[\w-]*)\.\w+", path):
        return (m.group(1),)
    for pattern, pkgs in OWNERS:
        if fnmatch.fnmatch(path, pattern):
            return pkgs
    return () if any(fnmatch.fnmatch(path, p) for p in IGNORED) else None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("release", nargs="?")
    ap.add_argument("--suffix", help="testing: put this on the changed packages' versions")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--also", nargs="*", default=[])
    a = ap.parse_args()
    if not a.release and not a.suffix:
        ap.error("ein Release (1.2.3) oder --suffix")
    tag = git("tag", "-l", "v*", "--sort=-v:refname").split()[0]
    changed = set(git("diff", "--name-only", tag).split()) | set(git("ls-files", "--others", "--exclude-standard").split())
    old = read_versions(git("show", f"{tag}:debian/versions")) if "debian/versions" in git("ls-tree", "-r", "--name-only", tag) else {}
    cur = read_versions(VERSIONS.read_text(encoding="utf-8"))
    old = old or {p: tag[1:] for p in cur}

    why: dict[str, list[str]] = {}
    unknown, rules = [], False
    for path in sorted(changed):
        if path == "debian/control":
            new, before = stanzas((ROOT / path).read_text(encoding="utf-8")), stanzas(git("show", f"{tag}:{path}"))
            for p in cur:
                if new.get(p) != before.get(p):
                    why.setdefault(p, []).append("debian/control")
            continue
        if path == "debian/rules":
            rules = True
            continue
        pkgs = owners(path)
        if pkgs is None:
            unknown.append(path)
        for p in pkgs or ():
            why.setdefault(p, []).append(path)
    for p in a.also:
        if p not in cur:
            sys.exit(f"{p}: kein Paket in debian/versions")
        why.setdefault(p, []).append("--also")

    if a.suffix:
        # testing: what changed gets <its version><suffix>, the rest is stable's package as it is
        text = VERSIONS.read_text(encoding="utf-8")
        for p in cur:
            v = cur[p] + a.suffix if p in why else cur[p]
            print(f"  {p:22} {v}")
            text = re.sub(rf"^({re.escape(p)}\s+)\S+$", rf"\g<1>{v}", text, flags=re.M)
        VERSIONS.write_text(text, encoding="utf-8")
        return 0

    print(f"seit {tag}:")
    out = {}
    for p in cur:
        if p in why:
            out[p] = a.release
            files = why[p]
            print(f"  {p:22} {old.get(p, '?'):>8} → {a.release:<8} {', '.join(files[:3])}{f' (+{len(files) - 3})' if len(files) > 3 else ''}")
        else:
            out[p] = old.get(p, cur[p])
            print(f"  {p:22} {out[p]:>8}   bleibt")
    if rules:
        print("\n  debian/rules hat sich geändert: betrifft es ein Paket, das oben bleibt, mit --also nennen.")
    if unknown:
        print("\n  in keiner Liste (tools/release.py, OWNERS oder IGNORED):\n    " + "\n    ".join(unknown))
    log = re.match(r"\S+ \(([^)]+)\)", (ROOT / "debian" / "changelog").read_text(encoding="utf-8"))
    if log and log.group(1) != a.release:
        print(f"\n  debian/changelog steht noch auf {log.group(1)}: den Eintrag für {a.release} von Hand schreiben.")
    if not a.dry:
        text = VERSIONS.read_text(encoding="utf-8")
        for p, v in out.items():
            text = re.sub(rf"^({re.escape(p)}\s+)\S+$", rf"\g<1>{v}", text, flags=re.M)
        VERSIONS.write_text(text, encoding="utf-8")
        print("\n  debian/versions geschrieben.")
    return 1 if unknown else 0


if __name__ == "__main__":
    sys.exit(main())
