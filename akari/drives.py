"""Network drives: other machines' storage, mounted here (SMB, NFS, iSCSI).

What is mounted is kept in /etc/akari/drives.json, readable and without
secrets; passwords live next to it in /etc/akari/drives/<name>.cred (root
only, 0600), in the form mount.cifs reads. From the list Akari writes one
systemd mount unit per drive into /etc/systemd/system, marked as its own,
and systemd mounts it: now, and at every boot after the network
(remote-fs.target, _netdev, nofail: a drive that is away never holds up the
boot). akarid itself never mounts anything, so it needs no capability for it.

A drive: its name, the kind (smb, nfs, iscsi), the server, what on it (the
share, the export, the target's IQN), the folder it appears in (by default
/mnt/<name>), read-only or not, and whether it is connected. SMB also has an
account on the server (or none: guest), a domain and a protocol version;
the files belong to an account here (or root), and to the group akari-drives
when every account may use the drive. NFS keeps the server's owners. iSCSI
is a disk over the network: Akari logs in with open-iscsi (CHAP if given),
finds the LUN's device, and mounts the filesystem on it; an empty disk is
formatted with ext4 only when asked, and only if there is nothing on it.

A change is tried before it is kept: a drive that does not mount is taken
down again, the old one (when it was an edit) comes back, and the error says
why, from the unit's journal."""

from __future__ import annotations

import contextlib
import glob
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

STORE = Path(os.environ.get("AKARI_DRIVES", "/etc/akari/drives.json"))
SECRETS = Path(os.environ.get("AKARI_DRIVE_SECRETS", "/etc/akari/drives"))
UNITS = Path(os.environ.get("AKARI_UNITS", "/etc/systemd/system"))
ROOT = Path("/mnt")
GROUP = "akari-drives"
MARK = "# Akari OS: network drive"
KINDS = ("smb", "nfs", "iscsi")
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,40}\Z")
HOST = re.compile(r"^(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?|[0-9A-Fa-f:]+)\Z")
PORTAL = re.compile(r"^(?P<host>\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?)(:(?P<port>\d{1,5}))?\Z")
IQN = re.compile(r"^(iqn\.\d{4}-\d{2}\.[a-z0-9][a-z0-9.-]*(:[^\s/\\]{1,200})?|eui\.[0-9A-Fa-f]{16}|naa\.[0-9A-Fa-f]{16,32})\Z")
OPTIONS = re.compile(r"^[A-Za-z0-9_.=,:/+-]{0,300}\Z")
TEXT = re.compile(r"^[^\x00-\x1f\x7f]{0,128}\Z")       # one line: user names, domains, passwords
VERSIONS = {"smb": ("", "3.1.1", "3.0", "2.1", "2.0", "1.0"), "nfs": ("", "4.2", "4.1", "4", "3")}
SYSTEM = ("/etc", "/proc", "/sys", "/dev", "/boot", "/usr", "/bin", "/sbin", "/lib", "/lib64", "/run", "/var", "/tmp", "/root", "/opt")
ISCSI_PORT = 3260


class DriveError(ValueError):
    pass


def _run(*cmd: str, timeout: float = 30, stdin: str | None = None, env: dict | None = None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, input=stdin, capture_output=True, text=True, timeout=timeout,
                              env={**os.environ, **env} if env else None)
    except FileNotFoundError:
        return subprocess.CompletedProcess(cmd, 127, "", f"{cmd[0]}: nicht installiert")
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 124, "", f"{cmd[0]}: keine Antwort nach {int(timeout)} Sekunden")


def _have(prog: str) -> bool:
    # /usr/sbin and /sbin are not on an ordinary account's PATH: look there too
    return bool(shutil.which(prog) or any(Path(d, prog).exists() for d in ("/usr/sbin", "/sbin")))


def tools() -> dict[str, bool]:
    """Which kinds this machine can mount, and which servers it can ask what they have."""
    return {"smb": _have("mount.cifs"), "nfs": _have("mount.nfs"), "iscsi": _have("iscsiadm"),
            "smb_scan": _have("smbclient"), "nfs_scan": _have("showmount"), "iscsi_scan": _have("iscsiadm")}


# ---------- what is mounted ----------

def load() -> list[dict]:
    with contextlib.suppress(OSError, ValueError):
        data = json.loads(STORE.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return [_clean(d) for d in data if isinstance(d, dict) and d.get("name")]
    return []


def _int(v, default: int = 0) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _clean(d: dict) -> dict:
    kind = str(d.get("kind") or "smb").lower()
    return {"name": str(d["name"]).strip(), "kind": kind, "server": str(d.get("server") or "").strip(),
            "remote": str(d.get("remote") or "").strip(), "path": str(d.get("path") or ROOT / str(d["name"]).strip()),
            "user": str(d.get("user") or "").strip(), "domain": str(d.get("domain") or "").strip(),
            "version": str(d.get("version") or "").strip(), "owner": str(d.get("owner") or "").strip(),
            "shared": bool(d.get("shared", True)), "read_only": bool(d.get("read_only")), "on": bool(d.get("on", True)),
            "lun": _int(d.get("lun")), "part": _int(d.get("part")), "options": str(d.get("options") or "").strip()}


def _store(drives: list[dict]) -> None:
    STORE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STORE.with_suffix(".tmp")
    tmp.write_text(json.dumps(drives, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o644)
    os.replace(tmp, STORE)


def _bad_path(p: Path) -> bool:
    s = str(p)
    return s == "/" or any(s == bad or s.startswith(bad + "/") for bad in SYSTEM)


def check(drive: dict, others: list[dict]) -> dict:
    """A drive as it may be saved: every field of its kind in order, nothing that would reach the system."""
    from . import accounts
    d = _clean(drive)
    if not NAME.match(d["name"]):
        raise DriveError("Der Name: bis 41 Zeichen, Buchstaben, Ziffern, - _ und Punkt, vorne ein Buchstabe oder eine Ziffer.")
    if any(o["name"].lower() == d["name"].lower() for o in others):
        raise DriveError("Ein Netzlaufwerk mit diesem Namen gibt es schon.")
    if d["kind"] not in KINDS:
        raise DriveError("Die Art: smb, nfs oder iscsi.")
    if d["kind"] == "iscsi":
        m = PORTAL.match(d["server"])
        if not m or (m.group("port") and not 0 < int(m.group("port")) < 65536):
            raise DriveError("Der Server: ein Name oder eine Adresse, für iSCSI auch mit Port (nas.local:3260).")
        if not m.group("port"):
            d["server"] = f"{d['server']}:{ISCSI_PORT}"
    elif not HOST.match(d["server"]):
        raise DriveError("Der Server: ein Name oder eine Adresse, etwa nas.local oder 192.168.1.20.")
    if d["kind"] == "smb":
        d["remote"] = d["remote"].strip("/\\").replace("\\", "/")
        if not d["remote"] or not TEXT.match(d["remote"]) or ".." in d["remote"].split("/"):
            raise DriveError("Die Freigabe auf dem Server: ihr Name, etwa Fotos.")
    elif d["kind"] == "nfs":
        if not re.match(r"^/[^\s\x00-\x1f]*\Z", d["remote"]) or ".." in d["remote"].split("/"):
            raise DriveError("Der Export auf dem Server: ein ganzer Pfad, etwa /srv/nfs/fotos.")
    elif not IQN.match(d["remote"]):
        raise DriveError("Das Ziel: sein IQN, etwa iqn.2004-04.com.qnap:ts-253:iscsi.fotos.")
    if d["version"] not in VERSIONS.get(d["kind"], ("",)):
        raise DriveError(f"Diese Version gibt es für {d['kind'].upper()} nicht.")
    for key, what in (("user", "Der Benutzer"), ("domain", "Die Domäne")):
        if not TEXT.match(d[key]) or (key == "user" and ("%" in d[key] or "," in d[key])):
            raise DriveError(f"{what} passt so nicht: eine Zeile, ohne Komma und %.")
    if not OPTIONS.match(d["options"]):
        raise DriveError("Weitere Optionen: durch Komma getrennt, etwa noatime,soft.")
    if not 0 <= d["lun"] <= 255 or not 0 <= d["part"] <= 128:
        raise DriveError("LUN 0 bis 255, Partition 0 (die ganze Platte) bis 128.")
    p = Path(os.path.normpath(Path(d["path"]).expanduser()))
    if not p.is_absolute() or ".." in Path(d["path"]).parts:
        raise DriveError("Der Ordner muss ein ganzer Pfad sein, zum Beispiel /mnt/Fotos.")
    if _bad_path(p):
        raise DriveError("Dort hängt man kein Laufwerk ein: der Ordner gehört dem System.")
    if any(Path(o["path"]) == p for o in others):
        raise DriveError("In diesem Ordner hängt schon ein anderes Netzlaufwerk.")
    d["path"] = str(p)
    if d["owner"] and d["owner"] not in {a.name for a in accounts.all()}:
        raise DriveError(f"Das Konto {d['owner']} gibt es nicht.")
    if d["kind"] != "smb":
        d.update(domain="", owner="" if d["kind"] == "nfs" else d["owner"])
    if d["kind"] == "nfs":
        d["user"] = ""
    if d["kind"] != "iscsi":
        d.update(lun=0, part=0)
    return d


# ---------- the unit ----------

def unit_name(path: str) -> str:
    """systemd's name for the mount unit of a folder (systemd-escape --path --suffix=mount)."""
    p = os.path.normpath(path).strip("/")
    if not p:
        return "-.mount"
    out = []
    for i, ch in enumerate(p):
        if ch == "/":
            out.append("-")
        elif ch.isascii() and (ch.isalnum() or ch in ":_.") and not (i == 0 and ch == "."):
            out.append(ch)
        else:
            out.extend(f"\\x{b:02x}" for b in ch.encode())
    return "".join(out) + ".mount"


def _unit(d: dict) -> Path:
    return UNITS / unit_name(d["path"])


def secret_file(name: str) -> Path:
    return SECRETS / f"{name}.cred"


def _secret(name: str) -> dict:
    out = {}
    with contextlib.suppress(OSError):
        for line in secret_file(name).read_text(encoding="utf-8").splitlines():
            k, _, v = line.partition("=")
            out[k.strip()] = v
    return out


def _write_secret(name: str, user: str, password: str, domain: str = "") -> None:
    SECRETS.mkdir(parents=True, exist_ok=True)
    os.chmod(SECRETS, 0o700)
    f = secret_file(name)
    tmp = f.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        out.write(f"username={user}\npassword={password}\n" + (f"domain={domain}\n" if domain else ""))
    os.replace(tmp, f)


def _options(d: dict) -> list[str]:
    opts = ["_netdev", "nofail"]
    if d["kind"] == "smb":
        import grp
        import pwd
        uid, gid = 0, 0
        if d["owner"]:
            with contextlib.suppress(KeyError):
                pw = pwd.getpwnam(d["owner"])
                uid, gid = pw.pw_uid, pw.pw_gid
        if d["shared"]:
            with contextlib.suppress(KeyError):
                gid = grp.getgrnam(GROUP).gr_gid
        opts += [f"credentials={secret_file(d['name'])}" if d["user"] else "guest", f"uid={uid}", f"gid={gid}",
                 "file_mode=0664" if d["shared"] else "file_mode=0640", "dir_mode=0775" if d["shared"] else "dir_mode=0750", "iocharset=utf8"]
        if d["version"]:
            opts.append(f"vers={d['version']}")
    elif d["kind"] == "nfs" and d["version"]:
        opts.append(f"nfsvers={d['version']}")
    if d["read_only"]:
        opts.append("ro")
    opts += [o for o in d["options"].split(",") if o]
    return opts


def what(d: dict) -> str:
    if d["kind"] == "smb":
        return f"//{d['server']}/{d['remote']}"
    if d["kind"] == "nfs":
        return f"{d['server']}:{d['remote']}"
    return f"iscsi://{d['server']}/{d['remote']}/{d['lun']}"


def text(d: dict, device: str = "") -> str:
    """The mount unit for a drive, as systemd reads it."""
    after = "network-online.target"
    wants = "network-online.target"
    if d["kind"] == "iscsi":
        after += " iscsid.service open-iscsi.service"
        wants += " open-iscsi.service"
    source = device if d["kind"] == "iscsi" else what(d)
    return "\n".join([
        f"{MARK} {d['name']}, written from {STORE} (drives.py).",
        "# Changes here are overwritten: use Einstellungen → Netzlaufwerke or akari drive.",
        "[Unit]",
        f"Description=Akari network drive {d['name']} ({what(d)})",
        f"After={after}",
        f"Wants={wants}",
        "",
        "[Mount]",
        f"What={source}",
        f"Where={d['path']}",
        f"Type={ {'smb': 'cifs', 'nfs': 'nfs', 'iscsi': 'auto'}[d['kind']] }",
        f"Options={','.join(_options(d))}",
        "TimeoutSec=30",
        "",
        "[Install]",
        "WantedBy=remote-fs.target",
        "",
    ])


def _ours(p: Path) -> bool:
    with contextlib.suppress(OSError):
        return p.read_text(encoding="utf-8").startswith(MARK)
    return False


HINTS = [  # what mount.cifs and mount.nfs say, in words: (part of the line, what it means)
    ("error(13)", "Benutzer oder Passwort stimmt nicht, oder das Konto darf diese Freigabe nicht"),
    ("error(2)", "Diese Freigabe gibt es auf dem Server nicht"),
    ("error(112)", "Der Server ist nicht erreichbar"), ("error(113)", "Der Server ist nicht erreichbar"),
    ("error(115)", "Der Server antwortet nicht"), ("error(95)", "Der Server spricht diese SMB-Version nicht"),
    ("access denied by server", "Der NFS-Server lässt diesen Rechner nicht zu"),
    ("No such file or directory", "Diesen Export gibt es auf dem Server nicht"),
    ("Connection refused", "Der Server nimmt keine Verbindung an"), ("timed out", "Der Server antwortet nicht"),
    ("wrong fs type", "Auf dem Laufwerk ist kein Dateisystem, das Linux kennt"),
]


def _why(unit: str, fallback: str = "") -> str:
    """Why a mount failed, from the lines it left in the journal: mount.cifs and mount.nfs say it there."""
    r = _run("journalctl", "-u", unit, "-n", "12", "-o", "cat", "--no-pager", timeout=10)
    own = (unit + ":", "Mounting ", "Unmounting ", "Unmounted ", "Failed to mount", "Refer to ", "Mounted ")
    lines = [ln.strip() for ln in r.stdout.splitlines() if ln.strip() and not ln.strip().startswith(own)]
    line = (lines or [fallback.strip() or "?"])[-1]
    hint = next((h for part, h in HINTS if part in line), "")
    return f"{hint} ({line})" if hint else line


# ---------- iSCSI ----------

def _iscsi(*args: str, timeout: float = 30) -> subprocess.CompletedProcess:
    return _run("iscsiadm", *args, timeout=timeout)


def _iscsi_login(d: dict, chap: dict) -> str:
    """Logs in to the target and returns the LUN's device (by-path), with the partition when one is named."""
    t, p = d["remote"], d["server"]
    r = _iscsi("-m", "discovery", "-t", "sendtargets", "-p", p, timeout=20)
    if r.returncode != 0:
        raise DriveError("Der iSCSI-Server antwortet nicht: " + ((r.stderr or r.stdout).strip().splitlines() or ["?"])[-1])
    if t not in r.stdout:
        raise DriveError(f"Dieses Ziel bietet {p} nicht an.")
    node = ("-m", "node", "-T", t, "-p", p)
    settings = [("node.startup", "automatic" if d["on"] else "manual")]
    if chap.get("username"):
        settings += [("node.session.auth.authmethod", "CHAP"), ("node.session.auth.username", chap["username"]),
                     ("node.session.auth.password", chap.get("password", ""))]
    else:
        settings.append(("node.session.auth.authmethod", "None"))
    for k, v in settings:
        _iscsi(*node, "-o", "update", "-n", k, "-v", v)
    r = _iscsi(*node, "--login", timeout=40)
    if r.returncode not in (0, 15):          # 15: the session is there already
        raise DriveError("Anmelden am Ziel ging nicht: " + ((r.stderr or r.stdout).strip().splitlines() or ["?"])[-1])
    pattern = f"/dev/disk/by-path/ip-*-iscsi-{t}-lun-{d['lun']}" + (f"-part{d['part']}" if d["part"] else "")
    for _ in range(30):
        _run("udevadm", "settle", "--timeout=2", timeout=5)
        found = sorted(glob.glob(glob.escape(pattern).replace(glob.escape("*"), "*")))
        if found:
            return found[0]
        time.sleep(0.5)
    raise DriveError(f"Angemeldet, aber LUN {d['lun']}" + (f", Partition {d['part']}" if d["part"] else "") + " ist nicht aufgetaucht.")


def _iscsi_logout(d: dict, forget: bool = False) -> None:
    node = ("-m", "node", "-T", d["remote"], "-p", d["server"])
    _iscsi(*node, "--logout")
    if forget:
        _iscsi(*node, "-o", "delete")
    else:
        _iscsi(*node, "-o", "update", "-n", "node.startup", "-v", "manual")


def _empty(device: str) -> bool:
    """No filesystem, no partition table, nothing wipefs would find: then formatting loses nothing."""
    r = _run("wipefs", "--no-act", "--noheadings", device, timeout=15)
    return r.returncode == 0 and not r.stdout.strip()


def _format(d: dict, device: str) -> None:
    if not _empty(device):
        raise DriveError("Auf diesem Laufwerk ist schon etwas: Akari formatiert es nicht.")
    r = _run("mkfs.ext4", "-q", "-L", d["name"][:16], device, timeout=600)
    if r.returncode != 0:
        raise DriveError("Formatieren ging nicht: " + ((r.stderr or r.stdout).strip().splitlines() or ["?"])[-1])


# ---------- up and down ----------

def _systemctl(*args: str, timeout: float = 60) -> subprocess.CompletedProcess:
    return _run("systemctl", *args, timeout=timeout)


def _members(d: dict) -> None:
    """akari-drives: every account, when a drive is everyone's."""
    from . import accounts
    if not d["shared"]:
        return
    _run("groupadd", "-f", GROUP)
    for a in accounts.all():
        _run("usermod", "-aG", GROUP, a.name)


def _up(d: dict, password: str | None, fmt: bool = False) -> None:
    """Writes the drive's unit and its secret, and mounts it when it is on; raises with the reason when it does not.
    The secret is the SMB account's or iSCSI's CHAP; password None keeps the one it has."""
    if d["user"]:
        pw = password if password is not None else _secret(d["name"]).get("password", "")
        _write_secret(d["name"], d["user"], pw, d["domain"])
    else:
        secret_file(d["name"]).unlink(missing_ok=True)
    _members(d)
    mp = Path(d["path"])
    if mp.exists() and not os.path.ismount(mp) and any(mp.iterdir()):
        raise DriveError(f"Im Ordner {mp} liegen schon Dateien: das Laufwerk würde sie verdecken. Ein leerer Ordner oder ein neuer.")
    device = ""
    fresh = False
    if d["kind"] == "iscsi":
        if not d["on"] and not fmt:
            # off: the unit names the device it had, the session stays closed
            device = _device_of(_unit(d)) or f"/dev/disk/by-path/ip-{d['server']}-iscsi-{d['remote']}-lun-{d['lun']}"
        else:
            device = _iscsi_login(d, _secret(d["name"]))
            if fmt:
                _format(d, device)
                fresh = True
            elif _empty(device):
                raise DriveError("Das Laufwerk ist leer. Mit „Leeres Laufwerk formatieren“ bekommt es ein Dateisystem (ext4).")
    mp.mkdir(parents=True, exist_ok=True)
    unit = _unit(d)
    unit.parent.mkdir(parents=True, exist_ok=True)
    unit.write_text(text(d, device), encoding="utf-8")
    _systemctl("daemon-reload")
    if not d["on"]:
        _systemctl("disable", unit.name)
        return
    _systemctl("enable", unit.name)
    r = _systemctl("restart", unit.name, timeout=45)
    if r.returncode != 0 or not os.path.ismount(mp):
        reason = _why(unit.name, (r.stderr or "").strip())
        raise DriveError(f"{what(d)} lässt sich nicht einhängen: {reason}")
    if fresh:
        import grp
        import pwd
        uid = gid = 0
        with contextlib.suppress(KeyError):
            if d["owner"]:
                pw = pwd.getpwnam(d["owner"])
                uid, gid = pw.pw_uid, pw.pw_gid
            if d["shared"]:
                gid = grp.getgrnam(GROUP).gr_gid
        os.chown(mp, uid, gid)
        os.chmod(mp, 0o2775 if d["shared"] else 0o700)
        with contextlib.suppress(OSError):
            (mp / "lost+found").chmod(0o700)


def _device_of(unit: Path) -> str:
    with contextlib.suppress(OSError):
        for line in unit.read_text(encoding="utf-8").splitlines():
            if line.startswith("What="):
                return line[5:]
    return ""


def _down(d: dict, forget: bool = False) -> None:
    """Unmounts the drive and takes its unit away (forget: its secret and iSCSI record too)."""
    unit = _unit(d)
    _systemctl("stop", unit.name, timeout=45)
    _systemctl("disable", unit.name)
    if _ours(unit):
        unit.unlink(missing_ok=True)
    _systemctl("daemon-reload")
    _systemctl("reset-failed", unit.name)
    if d["kind"] == "iscsi":
        _iscsi_logout(d, forget)
    if forget:
        secret_file(d["name"]).unlink(missing_ok=True)
        with contextlib.suppress(OSError):
            Path(d["path"]).rmdir()           # only when empty: what was in it stays


def save(drive: dict, old_name: str | None = None, password: str | None = None, fmt: bool = False) -> dict:
    """Adds or changes a drive, and keeps it only when it mounts (or is off)."""
    drives = load()
    old = next((x for x in drives if x["name"] == (old_name or drive.get("name"))), None)
    others = [x for x in drives if x is not old]
    d = check(drive, others)
    if not tools()[d["kind"]]:
        raise DriveError(f"Für {d['kind'].upper()} fehlen hier die Werkzeuge: sie kommen mit akari-server (sudo apt install akari-server).")
    if password is not None and not TEXT.match(password):
        raise DriveError("Das Passwort passt so nicht: eine Zeile, bis 128 Zeichen.")
    if password is None:            # keep what it had (under its old name, when renamed)
        password = _secret(old["name"] if old else d["name"]).get("password", "")
    old_unit = _unit(old).read_text(encoding="utf-8") if old and _unit(old).exists() else None
    old_secret = secret_file(old["name"]).read_text(encoding="utf-8") if old and secret_file(old["name"]).exists() else None
    if old:
        _down(old, forget=False)
    try:
        _up(d, password, fmt)
    except Exception:
        _down(d, forget=not old or old["name"] != d["name"])
        if old:
            if old_secret is not None:
                _write_raw(secret_file(old["name"]), old_secret)
            else:
                secret_file(old["name"]).unlink(missing_ok=True)
            if old_unit is not None:
                with contextlib.suppress(Exception):
                    _up(old, None)
        raise
    if old and old["name"] != d["name"]:
        secret_file(old["name"]).unlink(missing_ok=True)
        with contextlib.suppress(OSError):
            if old["path"] != d["path"]:
                Path(old["path"]).rmdir()
    _store(others + [d])
    return d


def _write_raw(f: Path, content: str) -> None:
    SECRETS.mkdir(parents=True, exist_ok=True)
    fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        out.write(content)


def switch(name: str, on: bool) -> dict:
    """Connects or disconnects a drive, for now and for every boot after."""
    drives = load()
    d = next((x for x in drives if x["name"] == name), None)
    if not d:
        raise DriveError("Dieses Netzlaufwerk gibt es nicht.")
    unit = _unit(d)
    if on:
        new = {**d, "on": True}
        try:
            _up(new, None)
        except Exception:
            _systemctl("stop", unit.name, timeout=45)
            _systemctl("disable", unit.name)
            raise
    else:
        r = _systemctl("stop", unit.name, timeout=45)
        if os.path.ismount(d["path"]):
            raise DriveError(f"{d['path']} ist noch in Gebrauch: " + ((r.stderr or "").strip().splitlines() or ["ein Programm hat dort etwas offen."])[-1])
        _systemctl("disable", unit.name)
        if d["kind"] == "iscsi":
            _iscsi_logout(d)
        new = {**d, "on": False}
    _store([new if x is d else x for x in drives])
    return new


def remove(name: str) -> None:
    drives = load()
    d = next((x for x in drives if x["name"] == name), None)
    if not d:
        raise DriveError("Dieses Netzlaufwerk gibt es nicht.")
    _down(d, forget=True)
    if os.path.ismount(d["path"]):
        raise DriveError(f"{d['path']} ist noch in Gebrauch: erst die Programme schließen, die dort etwas offen haben.")
    _store([x for x in drives if x is not d])     # what is on the server stays there


# ---------- asking a server what it has ----------

def scan(kind: str, server: str, user: str = "", password: str = "", domain: str = "") -> list[dict]:
    """The shares, exports or targets a server offers: [{"remote": ..., "note": ...}]."""
    if kind not in KINDS:
        raise DriveError("Die Art: smb, nfs oder iscsi.")
    probe = check({"name": "probe", "kind": kind, "server": server, "path": "/mnt/probe",
                   "remote": {"smb": "x", "nfs": "/", "iscsi": "iqn.2000-01.x"}[kind], "user": user, "domain": domain}, [])
    if not TEXT.match(password or ""):
        raise DriveError("Das Passwort passt so nicht: eine Zeile.")
    if not tools()[f"{kind}_scan"]:
        raise DriveError("Zum Suchen fehlt hier das Werkzeug: es kommt mit akari-server (sudo apt install akari-server).")
    out = []
    if kind == "smb":
        args = ["smbclient", "-g", "-L", f"//{probe['server']}", "-m", "SMB3", "-t", "10"]
        env = None
        if user:
            # the password in smbclient's environment, never on its command line
            args += ["-U", f"{domain + chr(92) if domain else ''}{user}"]
            env = {"PASSWD": password}
        else:
            args.append("-N")
        r = _run(*args, timeout=20, env=env)
        for line in r.stdout.splitlines():
            parts = line.split("|")
            if len(parts) >= 2 and parts[0] == "Disk" and not parts[1].endswith("$"):
                out.append({"remote": parts[1], "note": parts[2] if len(parts) > 2 else ""})
        if r.returncode != 0 and not out:
            raise DriveError("Der Server sagt nichts: " + _last(r))
    elif kind == "nfs":
        r = _run("showmount", "--no-headers", "-e", probe["server"], timeout=20)
        for line in r.stdout.splitlines():
            bits = line.split()
            if bits and bits[0].startswith("/"):
                out.append({"remote": bits[0], "note": " ".join(bits[1:])})
        if r.returncode != 0:
            raise DriveError("Der Server sagt nichts: " + _last(r))
    else:
        r = _iscsi("-m", "discovery", "-t", "sendtargets", "-p", probe["server"], timeout=20)
        for line in r.stdout.splitlines():
            bits = line.split()
            if len(bits) == 2 and IQN.match(bits[1]) and not any(o["remote"] == bits[1] for o in out):
                out.append({"remote": bits[1], "note": bits[0].split(",")[0]})
        if r.returncode != 0:
            raise DriveError("Der Server sagt nichts: " + _last(r))
    return out


def _last(r: subprocess.CompletedProcess) -> str:
    lines = [ln for ln in (r.stderr or r.stdout or "").strip().splitlines() if ln.strip()]
    return lines[-1] if lines else f"Fehler {r.returncode}"


# ---------- for the page ----------

def _usage(path: str) -> dict | None:
    # df in its own process with a timeout: a server that went away must not hang akarid
    r = _run("df", "-B1", "--output=size,used,avail", path, timeout=5)
    rows = r.stdout.split("\n")[1:2]
    with contextlib.suppress(ValueError, IndexError):
        size, used, avail = (int(x) for x in rows[0].split())
        return {"size": size, "used": used, "free": avail}
    return None


def _states(units: list[str]) -> dict[str, tuple[str, str]]:
    if not units:
        return {}
    r = _run("systemctl", "show", "-p", "Id,ActiveState,Result", "--", *units, timeout=15)
    out, cur = {}, {}
    for line in (r.stdout + "\n").splitlines():
        if not line.strip():
            if cur.get("Id"):
                out[cur["Id"]] = (cur.get("ActiveState", "unknown"), cur.get("Result", ""))
            cur = {}
            continue
        k, _, v = line.partition("=")
        cur[k] = v
    return out


def state() -> dict:
    from . import accounts
    drives = load()
    states = _states([unit_name(d["path"]) for d in drives])
    rows = []
    for d in drives:
        unit = unit_name(d["path"])
        active, result = states.get(unit, ("unknown", ""))
        mounted = active == "active" and os.path.ismount(d["path"])
        st = ("on" if mounted else "off" if not d["on"] else "activating" if active == "activating" else "failed")
        row = {**d, "address": what(d), "unit": unit, "state": st, "has_password": bool(_secret(d["name"]).get("password")),
               "usage": _usage(d["path"]) if mounted else None}
        if st == "failed":
            row["error"] = _why(unit, result)
        rows.append(row)
    t = tools()
    return {"installed": any(t[k] for k in KINDS), "tools": t, "drives": rows, "root": str(ROOT), "store": str(STORE),
            "accounts": [{"name": a.name, "fullname": a.fullname} for a in accounts.all()]}
