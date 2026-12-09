"""The file server's shares (the role files, Samba): where its configuration lives.

What is shared is kept in /etc/akari/shares.json, readable and the machine's
plan for it; from it Akari writes /etc/samba/akari-shares.conf and includes
that at the end of smb.conf, which stays Samba's and the admin's own. After a
change the file is checked (testparm) before smbd reads it again, so a bad
share never takes the server down.

A share: its name (what Windows and macOS show), a folder (by default
/srv/shares/<name>), a line about it, who may use it (every account, or the
ones named), read-only or not, and whether guests may read it. The folders
belong to the group akari-shares, which the accounts that may use a share are
in; files there are the group's, so they can all work on them.

Samba keeps its own passwords. Akari sets an account's when its password is
set (accounts.py) and when it signs in in the browser (gateway.py), so the
account's own password is the share's too; until then it cannot sign in to
the shares, and the page says so."""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

STORE = Path(os.environ.get("AKARI_SHARES", "/etc/akari/shares.json"))
CONF = Path(os.environ.get("AKARI_SMB_SHARES", "/etc/samba/akari-shares.conf"))
SMB = Path(os.environ.get("AKARI_SMB_CONF", "/etc/samba/smb.conf"))
ROOT = Path("/srv/shares")
GROUP = "akari-shares"
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.-]{0,40}\Z")
RESERVED = {"global", "homes", "printers", "print$", "ipc$"}
INCLUDE = f"include = {CONF}"


class ShareError(ValueError):
    pass


def installed() -> bool:
    # /usr/sbin is not on an ordinary account's PATH: look there too
    return bool(shutil.which("smbd") or Path("/usr/sbin/smbd").exists()) and SMB.exists()


def _run(*cmd: str, stdin: str | None = None, timeout: float = 30) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, input=stdin, capture_output=True, text=True, timeout=timeout)


# ---------- what is shared ----------

def load() -> list[dict]:
    with contextlib.suppress(OSError, ValueError):
        data = json.loads(STORE.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return [_clean(s) for s in data if isinstance(s, dict) and s.get("name")]
    return []


def _clean(s: dict) -> dict:
    return {"name": str(s["name"]), "path": str(s.get("path") or ROOT / s["name"]), "comment": str(s.get("comment") or ""),
            "users": [str(u) for u in s.get("users") or []], "read_only": bool(s.get("read_only")), "guest": bool(s.get("guest"))}


def _store(shares: list[dict]) -> None:
    STORE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STORE.with_suffix(".tmp")
    tmp.write_text(json.dumps(shares, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o644)
    os.replace(tmp, STORE)


def check(share: dict, others: list[dict]) -> dict:
    """A share as it may be saved: its name, its folder, the accounts it names."""
    from . import accounts
    s = _clean(share)
    s["name"] = s["name"].strip()
    if not NAME.match(s["name"]) or s["name"].lower() in RESERVED:
        raise ShareError("Der Name: bis 41 Zeichen, Buchstaben, Ziffern, Leerzeichen, - _ und Punkt, vorne ein Buchstabe oder eine Ziffer.")
    if any(o["name"].lower() == s["name"].lower() for o in others):
        raise ShareError("Eine Freigabe mit diesem Namen gibt es schon.")
    p = Path(s["path"]).expanduser()
    if not p.is_absolute() or ".." in p.parts:
        raise ShareError("Der Ordner muss ein ganzer Pfad sein, zum Beispiel /srv/shares/Fotos.")
    if any(str(p) == bad or str(p).startswith(bad + "/") for bad in ("/etc", "/proc", "/sys", "/dev", "/boot", "/usr", "/bin", "/sbin", "/lib", "/run", "/var/lib")) or str(p) == "/":
        raise ShareError("Diesen Ordner gibt man nicht frei: er gehört dem System.")
    s["path"] = str(p)
    known = {a.name for a in accounts.all()}
    unknown = [u for u in s["users"] if u not in known]
    if unknown:
        raise ShareError(f"Diese Konten gibt es nicht: {', '.join(unknown)}.")
    return s


def text(shares: list[dict]) -> str:
    """akari-shares.conf: one section per share, as Samba reads it."""
    out = ["# Akari OS: the shares of the file server, written from /etc/akari/shares.json (shares.py).",
           "# Changes here are overwritten: use Einstellungen → Dateifreigabe or akari share.", ""]
    for s in shares:
        who = " ".join(s["users"]) if s["users"] else f"@{GROUP}"
        out += [f"[{s['name']}]", f"   path = {s['path']}"]
        if s["comment"]:
            out.append(f"   comment = {s['comment'].replace(chr(10), ' ')}")
        if s["guest"]:
            # anyone on the network reads; the accounts it names write, unless it is read-only for all
            out += ["   guest ok = yes", "   read only = yes", f"   write list = {'' if s['read_only'] else who}"]
        else:
            out += [f"   valid users = {who}", "   guest ok = no", f"   read only = {'yes' if s['read_only'] else 'no'}"]
        out += [f"   force group = {GROUP}", "   create mask = 0664", "   directory mask = 2775", ""]
    return "\n".join(out) + "\n"


def _include() -> None:
    """smb.conf takes our file in, once, at its end (inside [global] Samba would read it as global)."""
    with contextlib.suppress(OSError):
        cur = SMB.read_text(encoding="utf-8")
        if INCLUDE in cur:
            return
        SMB.write_text(cur.rstrip("\n") + f"\n\n# Akari OS: the shares from Einstellungen → Dateifreigabe (akari-shares.conf)\n[global]\n   map to guest = Bad User\n{INCLUDE}\n", encoding="utf-8")


def _folders(shares: list[dict]) -> None:
    from . import accounts
    _run("groupadd", "-f", GROUP)
    everyone = [a.name for a in accounts.all()]
    for s in shares:
        p = Path(s["path"])
        new = not p.exists()
        p.mkdir(parents=True, exist_ok=True)
        if new or p.parent == ROOT:
            shutil.chown(p, group=GROUP)
            os.chmod(p, 0o2775 if s["guest"] else 0o2770)
        for u in s["users"] or everyone:
            _run("usermod", "-aG", GROUP, u)


def apply(shares: list[dict]) -> None:
    """Write, check, and let smbd read it: a file testparm refuses is not kept."""
    _folders(shares)
    old = CONF.read_text(encoding="utf-8") if CONF.exists() else None
    CONF.parent.mkdir(parents=True, exist_ok=True)
    CONF.write_text(text(shares), encoding="utf-8")
    _include()
    r = _run("testparm", "-s", "--suppress-prompt")
    if r.returncode != 0:
        if old is None:
            CONF.unlink(missing_ok=True)
        else:
            CONF.write_text(old, encoding="utf-8")
        raise ShareError("Samba nimmt das so nicht an: " + (r.stderr.strip().splitlines() or ["?"])[-1])
    _run("systemctl", "reload-or-restart", "smbd.service")


def save(share: dict, old_name: str | None = None) -> dict:
    if not installed():
        raise ShareError("Dafür braucht es die Rolle Dateiserver.")
    shares = load()
    others = [s for s in shares if s["name"] != (old_name or share.get("name"))]
    s = check(share, others)
    apply(others + [s])
    _store(others + [s])
    return s


def remove(name: str) -> None:
    shares = load()
    rest = [s for s in shares if s["name"] != name]
    if len(rest) == len(shares):
        raise ShareError("Diese Freigabe gibt es nicht.")
    apply(rest)
    _store(rest)            # the folder and its files stay


# ---------- Samba's passwords ----------

def users() -> set[str]:
    """The accounts Samba has a password for."""
    if not shutil.which("pdbedit"):
        return set()
    r = _run("pdbedit", "-L")
    return {line.split(":", 1)[0] for line in r.stdout.splitlines() if ":" in line}


def set_password(name: str, password: str) -> None:
    """Samba's password for an account, the same as its own (accounts.py, gateway.py)."""
    if not shutil.which("smbpasswd"):
        return
    _run("smbpasswd", "-s", "-a", name, stdin=f"{password}\n{password}\n")


def drop(name: str) -> None:
    if shutil.which("smbpasswd"):
        _run("smbpasswd", "-x", name)


def sessions(raw: str) -> dict:
    """smbstatus --json, read: who is signed in from where, and which share each uses."""
    data = json.loads(raw or "{}")
    sess = {}
    for s in (data.get("sessions") or {}).values():
        sess[str(s.get("session_id"))] = {"user": s.get("username") or "", "machine": s.get("remote_machine") or s.get("hostname") or "",
                                         "protocol": s.get("protocol_version") or "", "shares": []}
    for c in (data.get("tcons") or {}).values():
        s = sess.get(str(c.get("session_id")))
        name = c.get("service") or ""
        if s is not None and name and name.upper() != "IPC$" and name not in s["shares"]:
            s["shares"].append(name)
    return {"sessions": list(sess.values()), "open_files": len(data.get("open_files") or {})}


def live() -> dict:
    """For the desktop widget: the shares, how full their disks are, and who uses them now."""
    if not installed():
        return {"installed": False, "shares": [], "sessions": [], "open_files": 0}
    now = {"sessions": [], "open_files": 0}
    with contextlib.suppress(OSError, subprocess.SubprocessError, ValueError):
        r = _run(shutil.which("smbstatus") or "/usr/bin/smbstatus", "--json", timeout=8)
        if r.returncode == 0:
            now = sessions(r.stdout)
    out = []
    for s in load():
        df = None
        with contextlib.suppress(OSError):
            st = os.statvfs(s["path"])
            df = {"total": st.f_blocks * st.f_frsize, "free": st.f_bavail * st.f_frsize}
        out.append({"name": s["name"], "path": s["path"], "df": df,
                    "users": sum(1 for x in now["sessions"] if s["name"] in x["shares"])})
    return {"installed": True, "shares": out, **now}


def state() -> dict:
    """For the page: whether the file server is here, the shares, and who can sign in to them yet."""
    from . import accounts
    ok = users() if installed() else set()
    return {"installed": installed(), "shares": load(), "root": str(ROOT), "store": str(STORE), "conf": str(CONF),
            "accounts": [{"name": a.name, "fullname": a.fullname, "samba": a.name in ok} for a in accounts.all()]}
