"""The machine's plan (Bauplan): what Akari sets on it, as one readable file.

Not a second truth: the sources stay where they are (the roles as packages,
the accounts in /etc/passwd, shares.json, firewall.json, Akari's networkd
files, the clock, the keyboard). export() reads them into a plan; steps(plan)
says what applying a plan would change, without changing anything; apply runs
those steps in a fixed order: the machine (name, time zone, keyboard), the
roles, the accounts, the shares, the firewall, the network, the updates.

    [machine]  name, timezone, keyboard
    [roles]    add = [...], remove = [...]       (remove only when written down)
    [[accounts]] name, fullname, admin, ssh_password, ssh_keys = [...]
    [[shares]] name, path, comment, users, read_only, guest
    [firewall] on, ping, ssh, rules = [{port, from, comment}]
    [network.<port>] mode, address, gateway, dns
    [updates]  auto

Rules: applying twice changes nothing the second time; nothing goes because
it is missing from a plan (an account, a share, a rule of the firewall's are
only taken away when the plan's list for them is given, and then it is the
list); no secrets (new accounts get their password when the plan is applied).
Firewall and network wait to be kept, as always (firewall.py, netcfg.py).

TOML: Python reads it (tomllib); write() is a small writer for exactly this."""

from __future__ import annotations

import contextlib
import errno
import json
import os
import pwd
import re
import secrets
import stat
import tomllib
from dataclasses import dataclass, field
from typing import Callable

from . import accounts, firewall, host, netcfg, roles, shares
from .motd import L

SECTIONS = {"machine", "roles", "accounts", "shares", "firewall", "network", "updates"}


class PlanError(ValueError):
    pass


# ---------- reading the machine ----------

@contextlib.contextmanager
def _ssh_dir(p: pwd.struct_passwd, make: bool = False):
    """The account's ~/.ssh as an open folder. Akari is root here and the home is the account's:
    a link put in its place (to /etc, say) is never followed."""
    home = os.open(p.pw_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    fd = -1
    try:
        made = False
        if make:
            with contextlib.suppress(FileExistsError):
                os.mkdir(".ssh", 0o700, dir_fd=home)
                made = True
        fd = os.open(".ssh", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=home)
        if made:
            os.fchown(fd, p.pw_uid, p.pw_gid)
        elif os.fstat(fd).st_uid != p.pw_uid:
            raise PermissionError(errno.EPERM, "~/.ssh")
        yield fd
    finally:
        if fd >= 0:
            os.close(fd)
        os.close(home)


def _read_keys(p: pwd.struct_passwd, folder: int) -> list[str]:
    try:
        fd = os.open("authorized_keys", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=folder)
    except FileNotFoundError:
        return []
    with os.fdopen(fd, encoding="utf-8") as f:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_uid not in (0, p.pw_uid):
            raise PermissionError(errno.EPERM, "authorized_keys")
        return f.read().splitlines()


def _keys(name: str) -> list[str]:
    try:
        p = pwd.getpwnam(name)
        with _ssh_dir(p) as folder:
            lines = _read_keys(p, folder)
    except (KeyError, OSError, ValueError):
        return []
    return [l.strip() for l in lines if l.strip() and not l.lstrip().startswith("#")]


def export() -> dict:
    """The plan of this machine as it is now."""
    c, k, fw, auto = host.clock(), host.keyboard(), firewall.load(), host.auto_updates()
    plan: dict = {
        "machine": {"name": os.uname().nodename, "timezone": c["timezone"], "keyboard": k.get("layout") or ""},
        "roles": {"add": [r["id"] for r in roles.roles() if r["state"] == "installed"]},
        "accounts": [{"name": a.name, "fullname": a.fullname, "admin": a.admin, "ssh_password": a.ssh_password,
                      "ssh_keys": _keys(a.name)} for a in accounts.all()],
        "firewall": {"on": fw["on"], "ping": fw["ping"], "ssh": fw["ssh"], "rules": fw["rules"]},
        "updates": {"auto": bool(auto.get("on"))},
    }
    if shares.installed() or shares.load():
        plan["shares"] = shares.load()
    net = {p["name"]: p["setting"] for p in netcfg.ports() if p.get("setting")}
    if net:
        plan["network"] = net
    return plan


# ---------- the file ----------

def _value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, dict):
        return "{ " + ", ".join(f"{k} = {_value(x)}" for k, x in v.items()) + " }"
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_value(x) for x in v) + "]"
    return json.dumps(str(v), ensure_ascii=False).replace("\x7f", "\\u007f")      # JSON's escapes are TOML's too


def _key(k: str) -> str:
    """A name as TOML's key: a port like eth0.100 needs its quotes."""
    return k if re.fullmatch(r"[A-Za-z0-9_-]+", k) else _value(k)


def write(plan: dict) -> str:
    out = ["# Akari OS: the plan of this machine (akari plan). akari plan apply FILE makes a machine so.", ""]
    for name in ("machine", "roles", "firewall", "updates"):
        if name in plan:
            out.append(f"[{name}]")
            out += [f"{k} = {_value(v)}" for k, v in plan[name].items()]
            out.append("")
    for name in ("accounts", "shares"):
        for item in plan.get(name) or []:
            out.append(f"[[{name}]]")
            out += [f"{k} = {_value(v)}" for k, v in item.items()]
            out.append("")
    for port, s in (plan.get("network") or {}).items():
        out.append(f"[network.{_key(port)}]")
        out += [f"{k} = {_value(v)}" for k, v in s.items()]
        out.append("")
    return "\n".join(out)


def read(text: str) -> dict:
    try:
        plan = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise PlanError(f"Kein gültiges TOML: {e}") from None
    unknown = set(plan) - SECTIONS
    if unknown:
        raise PlanError(f"Unbekannte Abschnitte: {', '.join(sorted(unknown))}.")
    for name in ("accounts", "shares"):
        if name in plan and not isinstance(plan[name], list):
            raise PlanError(f"[[{name}]]: eine Liste von Einträgen.")
    return plan


# ---------- what applying would do ----------

@dataclass
class Step:
    area: str                       # machine, roles, accounts, ...
    what: str                       # one line, as diff shows it
    run: Callable[[], None]
    kind: str = "change"            # add, remove, change
    waits: str | None = None        # "firewall" or "network": wants to be kept
    needs: list[str] = field(default_factory=list)      # what to ask for first (a password)


def steps(plan: dict, ask_password: Callable[[str], str] | None = None) -> list[Step]:
    """Everything applying `plan` would change on this machine, in the order it would."""
    now = export()
    out: list[Step] = []
    m, cur = plan.get("machine") or {}, now["machine"]
    if m.get("name") and m["name"] != cur["name"]:
        out.append(Step("machine", L("Name", "Name") + f": {cur['name']} → {m['name']}", lambda v=m["name"]: host.set_hostname(v)))
    if m.get("timezone") and m["timezone"] != cur["timezone"]:
        out.append(Step("machine", L("Zeitzone", "Time zone") + f": {cur['timezone']} → {m['timezone']}", lambda v=m["timezone"]: host.set_clock(timezone=v)))
    if m.get("keyboard") and m["keyboard"] != cur["keyboard"]:
        out.append(Step("machine", L("Tastatur", "Keyboard") + f": {cur['keyboard']} → {m['keyboard']}", lambda v=m["keyboard"]: host.set_keyboard(v)))

    r = plan.get("roles") or {}
    have = set(now["roles"]["add"])
    for rid in r.get("add") or []:
        if rid not in roles.BY_ID:
            raise PlanError(f"Diese Rolle gibt es nicht: {rid}.")
        if rid not in have:
            out.append(Step("roles", L(f"Rolle {roles.BY_ID[rid]['name']} hinzufügen", f"Add the role {roles.BY_ID[rid]['name']}"), lambda v=rid: _role(v, "add"), "add"))
    for rid in r.get("remove") or []:
        if rid in have:
            out.append(Step("roles", L(f"Rolle {roles.BY_ID[rid]['name']} entfernen", f"Remove the role {roles.BY_ID[rid]['name']}"), lambda v=rid: _role(v, "remove"), "remove"))

    by = {a["name"]: a for a in now["accounts"]}
    for a in plan.get("accounts") or []:
        name = str(a.get("name") or "").strip().lower()
        if not name:
            raise PlanError("[[accounts]]: jedes Konto braucht name.")
        old = by.get(name)
        if not old:
            out.append(Step("accounts", L(f"Konto {name} anlegen", f"Make the account {name}") + (L(" (verwaltet)", " (manages)") if a.get("admin") else ""),
                            lambda a=a, n=name: _new_account(n, a, ask_password), "add", needs=[f"password:{name}"]))
            old = {"admin": bool(a.get("admin")), "fullname": a.get("fullname") or name, "ssh_password": False, "ssh_keys": []}
        else:
            if "admin" in a and bool(a["admin"]) != old["admin"]:
                out.append(Step("accounts", f"{L('Konto', 'Account')} {name}: " + (L("verwaltet", "manages") if a["admin"] else L("verwaltet nicht mehr", "does not manage any more")),
                                lambda n=name, v=bool(a["admin"]): accounts.update(n, admin=v)))
            if a.get("fullname") and a["fullname"] != old["fullname"]:
                out.append(Step("accounts", f"{L('Konto', 'Account')} {name}: {old['fullname']} → {a['fullname']}",
                                lambda n=name, v=a["fullname"]: accounts.update(n, fullname=v)))
        if "ssh_password" in a and bool(a["ssh_password"]) != old["ssh_password"]:
            out.append(Step("accounts", f"{L('Konto', 'Account')} {name}: " + (L("SSH mit Passwort erlaubt", "SSH with a password allowed") if a["ssh_password"] else L("SSH mit Passwort aus", "SSH with a password off")),
                            lambda n=name, v=bool(a["ssh_password"]): _ssh_password(n, v)))
        new_keys = [k for k in a.get("ssh_keys") or [] if k.strip() and k.strip() not in old["ssh_keys"]]
        if new_keys:
            out.append(Step("accounts", f"{L('Konto', 'Account')} {name}: " + L(f"{len(new_keys)} SSH-Schlüssel dazu", f"{len(new_keys)} SSH keys more"), lambda n=name, v=new_keys: _add_keys(n, v), "add"))

    if "shares" in plan:
        current = {s["name"]: s for s in shares.load()}
        for s in plan["shares"]:
            want = shares._clean({**s, "path": s.get("path") or ""})
            if not s.get("path"):
                want["path"] = str(shares.ROOT / want["name"])
            if current.get(want["name"]) != want:
                verb = "ändern" if want["name"] in current else "anlegen"
                out.append(Step("shares", L(f"Freigabe {want['name']} {verb}", f"{'Change' if verb == 'ändern' else 'Make'} the share {want['name']}"), lambda v=want: shares.save(v, v["name"] if v["name"] in current else None),
                                "change" if verb == "ändern" else "add"))

    if "firewall" in plan:
        f, fw = plan["firewall"], now["firewall"]
        want = {"on": f.get("on", fw["on"]), "ping": f.get("ping", fw["ping"]), "ssh": f.get("ssh", fw["ssh"]),
                "rules": [firewall.check_rule(x) for x in f.get("rules", fw["rules"])]}
        if want != {**fw, "rules": [firewall.check_rule(x) for x in fw["rules"]]}:
            parts = [L("an", "on") if want["on"] else L("aus", "off")] + [f"{x['port']} {L('von', 'from')} {x['from']}" for x in want["rules"]]
            out.append(Step("firewall", "Firewall: " + ", ".join(parts), lambda v=want: firewall.change(v), waits="firewall"))

    for port, s in (plan.get("network") or {}).items():
        want = netcfg.check(port, s)
        cur_s = (now.get("network") or {}).get(port)
        if cur_s != want:
            desc = "DHCP" if want["mode"] == "dhcp" else f"{want['address']} {L('über', 'via')} {want['gateway'] or '–'}"
            out.append(Step("network", f"{L('Netzwerk', 'Network')} {port}: {desc}" + (f", DNS {', '.join(want['dns'])}" if want["dns"] else ""),
                            lambda p=port, v=want: netcfg.change(p, v), waits="network"))

    u = plan.get("updates") or {}
    if "auto" in u and bool(u["auto"]) != now["updates"]["auto"]:
        out.append(Step("updates", L("Automatische Updates ", "Automatic updates ") + (L("an", "on") if u["auto"] else L("aus", "off")), lambda v=bool(u["auto"]): _auto(v)))
    return out


# ---------- the changes themselves ----------

def _role(rid: str, action: str) -> None:
    from .manager import _wait_for_apt
    roles.change(rid, action)
    if not _wait_for_apt():
        raise PlanError(f"apt: {roles.BY_ID[rid]['name']} {'hinzufügen' if action == 'add' else 'entfernen'} hat nicht geklappt.")


def _new_account(name: str, a: dict, ask_password: Callable[[str], str] | None) -> None:
    if not ask_password:
        raise PlanError(f"Konto {name} fehlt, und hier fragt niemand nach seinem Passwort: einmal mit einem Terminal anwenden.")
    pw = ask_password(name)
    accounts.create(name, a.get("fullname") or "", pw, bool(a.get("admin")))
    if a.get("ssh_keys"):
        _add_keys(name, a["ssh_keys"])


def _ssh_password(name: str, on: bool) -> None:
    from . import cli
    accounts.set_ssh_password(name, on)
    cli._ssh_reload()


def _add_keys(name: str, keys: list[str]) -> None:
    """Into the account's ~/.ssh/authorized_keys, as it would write them itself (sshd's StrictModes)."""
    if any("\n" in k.strip() or "\r" in k.strip() for k in keys):
        raise PlanError(f"Konto {name}: ein SSH-Schlüssel ist eine Zeile.")
    p = pwd.getpwnam(name)
    try:
        with _ssh_dir(p, make=True) as folder:
            have = _read_keys(p, folder)
            lines = have + [k.strip() for k in keys if k.strip() not in have]
            tmp = f".authorized_keys.{secrets.token_hex(6)}"
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=folder)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write("\n".join(lines) + "\n")
                    f.flush()
                    os.fchown(fd, p.pw_uid, p.pw_gid)
                os.replace(tmp, "authorized_keys", src_dir_fd=folder, dst_dir_fd=folder)
            except BaseException:
                with contextlib.suppress(OSError):
                    os.unlink(tmp, dir_fd=folder)
                raise
    except OSError as e:
        raise PlanError(f"Konto {name}: ~/.ssh/authorized_keys ist keine gewöhnliche Datei des Kontos ({e.strerror}).") from None


def _auto(on: bool) -> None:
    from .manager import _wait_for_apt
    if on and not host.auto_updates().get("installed"):
        host.start("auto")
        _wait_for_apt()
    host.set_auto_updates(on)
