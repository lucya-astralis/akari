"""akari's subcommands: the whole administration, also where there is no browser.

Without the Desktop role (akari-web) the console and SSH are the only way in,
so everything the browser manages can be done here too, with the same code
and the same rules: accounts (accounts.py, as akarid), the machine, its
services and updates (host.py, services.py), its roles (roles.py, in
manager.py). Looking is for everyone; changing needs root (sudo akari ...).

    akari user list | add NAME | remove NAME | passwd NAME | admin NAME on|off | ssh-password NAME on|off
    akari service list | status NAME | start|stop|restart|enable|disable NAME | log NAME
    akari update [status] | check | install | auto on|off
    akari host [name NEW] · akari time [--zone ZONE] [--ntp on|off] · akari keyboard [LAYOUT]
    akari vpn [status] | add NAME [--route lan|all] | remove NAME | set [--endpoint E] [--port P] [--dns D]
    akari compose [list] | show|set|up|down|restart|update|check|logs|backup|restore|backups|accept|auto|forget NAME | adopt PROJECT | maint
    akari proxy [list] | add HOST PORT [--tls internal|public] [--access lan|any] | remove HOST | external off|ADDR…
    akari network · akari reboot · akari poweroff

Each prints in the console's language (motd.L) and ends 0 when it did what
was asked, 1 when it could not, 2 when the request was wrong."""

from __future__ import annotations

import asyncio
import getpass
import os
import subprocess
import sys
import time
from pathlib import Path

from . import accounts, config, host, motd, services

L = motd.L


def _t(s: str) -> str:
    from .manager import t                      # the manager's English for fixed texts and errors
    return t(s)


def is_root() -> bool:
    return os.geteuid() == 0


def need_root() -> bool:
    if is_root():
        return True
    print(L("Das braucht Root-Rechte: sudo akari …", "That needs root: sudo akari …"), file=sys.stderr)
    return False


def fail(e: Exception | str) -> int:
    print(_t(str(e)), file=sys.stderr)
    return 1


def ask(question: str, yes: bool) -> bool:
    if yes:
        return True
    try:
        return input(f"{question} {L('[j/N]', '[y/N]')} ").strip().lower() in ("j", "ja", "y", "yes")
    except EOFError:
        return False


def table(rows: list[list[str]], head: list[str] | None = None) -> None:
    rows = ([head] if head else []) + rows
    if not rows:
        return
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    for n, r in enumerate(rows):
        line = "  ".join(c.ljust(widths[i]) for i, c in enumerate(r)).rstrip()
        print(f"{motd.DIM}{line}{motd.RESET}" if head and n == 0 else line)


def on_off(v: str) -> bool:
    return v in ("on", "an", "ja", "yes", "true", "1")


def new_password(name: str) -> str | None:
    """Asked twice, without echo; from stdin when it is not a terminal (one line)."""
    if not sys.stdin.isatty():
        return sys.stdin.readline().rstrip("\n")
    a = getpass.getpass(L(f"Neues Passwort für {name}: ", f"New password for {name}: "))
    b = getpass.getpass(L("Noch einmal: ", "Once more: "))
    if a != b:
        print(L("Die beiden waren nicht gleich. Nichts geändert.", "The two did not match. Nothing changed."), file=sys.stderr)
        return None
    return a


def _ssh_reload() -> None:
    from . import ssh
    try:
        asyncio.run(ssh.reload())
    except Exception:                               # noqa: BLE001  ssh may be off; the account change stands
        pass


# ---------------------------------------------------------------- accounts

def remove_account(name: str) -> None:
    """As akarid does it: its desktop session ends, the account goes with its home, its picture, its SSH line."""
    subprocess.run(["systemctl", "stop", f"akari-session@{name}.service"], capture_output=True)   # if akari-web is there
    accounts.delete(name)
    picture = config.SYSTEM / "avatars" / f"{name}.png"
    if picture.exists():
        picture.unlink()
    _ssh_reload()


def user(args) -> int:
    act = args.action
    if act == "list":
        rows = [[a.name, a.fullname, L("verwaltet", "manages") if a.admin else "",
                 L("SSH mit Passwort", "SSH with password") if a.ssh_password else "",
                 time.strftime("%Y-%m-%d", time.localtime(a.created)) if a.created else ""] for a in accounts.all()]
        table(rows, [L("Konto", "Account"), L("Name", "Name"), "", "", L("seit", "since")])
        if not rows:
            print(L("Noch keine Konten. sudo akari user add NAME legt eins an.", "No accounts yet. sudo akari user add NAME makes one."))
        return 0
    if not args.name:
        print(L("Welches Konto? akari user", "Which account? akari user") + f" {act} NAME", file=sys.stderr)
        return 2
    if not need_root():
        return 1
    try:
        if act == "add":
            pw = new_password(args.name)
            if pw is None:
                return 1
            a = accounts.create(args.name, args.fullname or "", pw, args.admin)
            print(L(f"Konto {a.name} angelegt", f"Account {a.name} made") + (L(", verwaltet.", ", manages.") if a.admin else "."))
        elif act == "remove":
            a = accounts.get(args.name)
            if not a:
                return fail("Dieses Konto gibt es nicht.")
            if not ask(L(f"Konto {a.name} mit seinem Home ({a.home}) löschen?", f"Delete account {a.name} with its home ({a.home})?"), args.yes):
                print(L("Nichts geändert.", "Nothing changed."))
                return 1
            remove_account(a.name)
            print(L(f"Konto {a.name} gelöscht.", f"Account {a.name} deleted."))
        elif act == "passwd":
            if not accounts.get(args.name):
                return fail("Dieses Konto gibt es nicht.")
            pw = new_password(args.name)
            if pw is None:
                return 1
            accounts.update(args.name, password=pw)
            print(L("Passwort geändert.", "Password changed."))
        elif act == "admin":
            if args.value is None:
                return fail(L("an oder aus? akari user admin NAME on|off", "on or off? akari user admin NAME on|off"))
            a = accounts.update(args.name, admin=on_off(args.value))
            print(L(f"{a.name} verwaltet jetzt.", f"{a.name} manages now.") if a.admin else L(f"{a.name} verwaltet nicht mehr.", f"{a.name} does not manage any more."))
        elif act == "ssh-password":
            if args.value is None:
                return fail(L("an oder aus? akari user ssh-password NAME on|off", "on or off? akari user ssh-password NAME on|off"))
            a = accounts.set_ssh_password(args.name, on_off(args.value))
            _ssh_reload()
            print(L(f"{a.name}: SSH mit Passwort ", f"{a.name}: SSH with a password ") + (L("erlaubt.", "allowed.") if a.ssh_password else L("aus (nur mit Schlüssel).", "off (keys only).")))
    except accounts.AccountError as e:
        return fail(e)
    return 0


# ---------------------------------------------------------------- shares (the file server)

def share(args) -> int:
    from . import shares
    if args.action == "list":
        st = shares.state()
        if not st["installed"]:
            print(L("Kein Dateiserver: sudo akari role add files", "No file server: sudo akari role add files"))
            return 0
        table([[s["name"], s["path"], ", ".join(s["users"]) or L("alle Konten", "every account"),
                (L("nur lesen", "read-only") if s["read_only"] else L("lesen und schreiben", "read and write")) + (L(" · Gäste lesen", " · guests read") if s["guest"] else "")]
               for s in st["shares"]], [L("Freigabe", "Share"), L("Ordner", "Folder"), L("Wer", "Who"), L("Rechte", "Rights")])
        missing = [a["name"] for a in st["accounts"] if not a["samba"]]
        if missing:
            print(L("\nNoch ohne Passwort für die Freigaben (einmal im Browser anmelden oder akari user passwd): ",
                    "\nNo password for the shares yet (sign in once in the browser, or akari user passwd): ") + ", ".join(missing))
        print(f"{motd.DIM}{st['store']} → {st['conf']}{motd.RESET}")
        return 0
    if not args.name:
        print(L("Welche Freigabe? akari share", "Which share? akari share") + f" {args.action} NAME", file=sys.stderr)
        return 2
    if not need_root():
        return 1
    try:
        if args.action == "remove":
            if not ask(L(f"Freigabe {args.name} beenden? Der Ordner und seine Dateien bleiben.", f"Stop sharing {args.name}? The folder and its files stay."), args.yes):
                print(L("Nichts geändert.", "Nothing changed."))
                return 1
            shares.remove(args.name)
            print(L(f"{args.name} ist nicht mehr freigegeben.", f"{args.name} is not shared any more."))
            return 0
        old = next((x for x in shares.load() if x["name"] == args.name), None)
        new = {**(old or {"name": args.name}), "name": args.name}
        if args.path:
            new["path"] = args.path
        if args.users is not None:
            new["users"] = [u.strip() for u in args.users.split(",") if u.strip()]
        if args.read_only is not None:
            new["read_only"] = args.read_only == "on"
        if args.guest is not None:
            new["guest"] = args.guest == "on"
        if args.comment is not None:
            new["comment"] = args.comment
        s = shares.save(new, old["name"] if old else None)
        print(L(f"{s['name']} freigegeben: {s['path']}", f"{s['name']} shared: {s['path']}"))
    except shares.ShareError as e:
        return fail(e)
    return 0


# ---------------------------------------------------------------- the VPN (WireGuard)

def vpncmd(args) -> int:
    from . import vpn
    if args.action == "status":
        st = vpn.state()
        if not st["installed"]:
            print(L("Kein VPN: sudo akari role add vpn", "No VPN: sudo akari role add vpn"))
            return 0
        where = st["endpoint"] or L(f"(fehlt, sonst {st['suggest_endpoint']})", f"(missing, else {st['suggest_endpoint']})")
        print(f"{L('Erreichbar unter', 'Reachable at')}: {where}:{st['port']}/udp · {L('Netz', 'network')} {st['subnet']}"
              + (f" · DNS {st['dns']}" if st["dns"] else "") + f" · {L('läuft', 'running') if st['running'] else L('steht', 'stopped')}")
        table([[p["name"], p["address"].replace("/32", ""), L("alles", "all") if p["route"] == "all" else L("Heimnetz", "home"),
                L("verbunden", "connected") if p["online"] else (time.strftime("%d.%m. %H:%M", time.localtime(p["handshake"])) if p["handshake"] else "–")]
               for p in st["peers"]], [L("Gerät", "Device"), L("Adresse", "Address"), L("Wohin", "Route"), L("Zuletzt", "Last")])
        print(f"{motd.DIM}{st['store']} → {st['conf']}{motd.RESET}")
        return 0
    if not need_root():
        return 1
    try:
        if args.action == "set":
            vpn.settings({"endpoint": args.endpoint, "port": args.port, "dns": args.dns, "subnet": args.subnet})
            print(L("Gesichert.", "Saved."))
            return 0
        if not args.name:
            print(L("Welches Gerät? akari vpn", "Which device? akari vpn") + f" {args.action} NAME", file=sys.stderr)
            return 2
        if args.action == "remove":
            if not ask(L(f"Gerät {args.name} entfernen? Es kommt danach nicht mehr ins VPN.", f"Remove device {args.name}? It can no longer get into the VPN."), args.yes):
                print(L("Nichts geändert.", "Nothing changed."))
                return 1
            vpn.remove(args.name)
            print(L(f"{args.name} ist entfernt.", f"{args.name} is removed."))
            return 0
        made = vpn.add(args.name, args.route, os.environ.get("SUDO_USER", "root"))
        if args.conf_only:
            sys.stdout.write(made["conf"])
            return 0
        print(vpn.qr_terminal(made["conf"]) or "")
        print(made["conf"])
        print(L("In der WireGuard-App: Tunnel hinzufügen → QR-Code scannen. Der Schlüssel steht nur hier, Akari behält ihn nicht.",
                "In the WireGuard app: add tunnel → scan QR code. The key is only shown here, Akari does not keep it."))
        if made["endpoint_missing"]:
            print(L("Die Adresse von außen fehlt: sudo akari vpn set --endpoint heim.example.org (danach das Gerät neu hinzufügen).",
                    "The address from outside is missing: sudo akari vpn set --endpoint home.example.org (then add the device again)."))
    except vpn.VpnError as e:
        return fail(e)
    return 0


# ---------------------------------------------------------------- network drives (SMB, NFS, iSCSI)

def _size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1000 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1000
    return str(n)


def _secret_in(prompt: str) -> str:
    """A password: asked at a terminal, or the first line of stdin (echo … | sudo akari drive set …)."""
    if sys.stdin.isatty():
        return getpass.getpass(prompt)
    return sys.stdin.readline().rstrip("\n")


def drive(args) -> int:
    from . import drives
    if args.action == "list":
        st = drives.state()
        if not st["drives"]:
            print(L("Noch keine Netzlaufwerke.", "No network drives yet."))
        word = {"on": L("verbunden", "connected"), "off": L("getrennt", "disconnected"), "failed": L("Fehler", "failed"), "activating": L("verbindet …", "connecting …")}
        table([[d["name"], d["kind"].upper(), d["address"], d["path"], word.get(d["state"], d["state"]) + (f" · {_size(d['usage']['used'])} / {_size(d['usage']['size'])}" if d.get("usage") else "")]
               for d in st["drives"]], [L("Laufwerk", "Drive"), L("Art", "Kind"), L("Auf dem Server", "On the server"), L("Ordner", "Folder"), L("Zustand", "State")])
        for d in st["drives"]:
            if d.get("error"):
                print(f"{d['name']}: {d['error']}")
        missing = [k.upper() for k in drives.KINDS if not st["tools"][k]]
        if missing:
            print(L(f"Ohne Werkzeuge für {', '.join(missing)}: sudo apt install akari-server", f"No tools for {', '.join(missing)}: sudo apt install akari-server"))
        print(f"{motd.DIM}{st['store']}{motd.RESET}")
        return 0
    if args.action == "scan":
        if not args.name or not args.server:
            print(L("akari drive scan smb|nfs|iscsi --server SERVER [--user U]", "akari drive scan smb|nfs|iscsi --server SERVER [--user U]"), file=sys.stderr)
            return 2
        pw = _secret_in(L("Passwort: ", "Password: ")) if args.user else ""
        try:
            found = drives.scan(args.name, args.server, args.user or "", pw, args.domain or "")
        except drives.DriveError as e:
            return fail(e)
        table([[f["remote"], f["note"]] for f in found], [L("Gefunden", "Found"), ""])
        return 0
    if not args.name:
        print(L("Welches Laufwerk? akari drive", "Which drive? akari drive") + f" {args.action} NAME", file=sys.stderr)
        return 2
    if not need_root():
        return 1
    try:
        if args.action == "remove":
            if not ask(L(f"Netzlaufwerk {args.name} trennen und vergessen? Was auf dem Server liegt, bleibt dort.",
                         f"Disconnect and forget the network drive {args.name}? What is on the server stays there."), args.yes):
                print(L("Nichts geändert.", "Nothing changed."))
                return 1
            drives.remove(args.name)
            print(L(f"{args.name} ist getrennt und vergessen.", f"{args.name} is disconnected and forgotten."))
            return 0
        if args.action in ("on", "off"):
            d = drives.switch(args.name, args.action == "on")
            print(L(f"{d['name']} ist verbunden: {d['path']}", f"{d['name']} is connected: {d['path']}") if d["on"]
                  else L(f"{d['name']} ist getrennt.", f"{d['name']} is disconnected."))
            return 0
        old = next((x for x in drives.load() if x["name"] == args.name), None)
        new = {**(old or {"name": args.name}), "name": args.name}
        for key in ("kind", "server", "remote", "path", "user", "domain", "version", "owner", "options"):
            v = getattr(args, key, None)
            if v is not None:
                new[key] = v
        for key in ("lun", "part"):
            if getattr(args, key) is not None:
                new[key] = getattr(args, key)
        for key in ("shared", "read_only"):
            if getattr(args, key) is not None:
                new[key] = getattr(args, key) == "on"
        if not old and not (new.get("server") and new.get("remote")):
            return fail(L("Ein neues Laufwerk braucht --server und --remote (Freigabe, Export oder IQN).",
                          "A new drive needs --server and --remote (share, export or IQN)."))
        pw = None
        if args.password or (not old and new.get("user")):
            pw = _secret_in(L(f"Passwort für {new.get('user')} auf {new.get('server')}: ", f"Password for {new.get('user')} on {new.get('server')}: "))
        if args.format and not ask(L("Das iSCSI-Laufwerk mit ext4 formatieren? Akari tut es nur, wenn nichts darauf ist.",
                                     "Format the iSCSI drive with ext4? Akari only does it when there is nothing on it."), args.yes):
            print(L("Nichts geändert.", "Nothing changed."))
            return 1
        d = drives.save(new, old["name"] if old else None, pw, args.format)
        print(L(f"{d['name']} ist eingehängt: {drives.what(d)} → {d['path']}", f"{d['name']} is mounted: {drives.what(d)} → {d['path']}") if d["on"]
              else L(f"{d['name']} gespeichert, getrennt.", f"{d['name']} saved, disconnected."))
    except drives.DriveError as e:
        return fail(e)
    return 0


# ---------------------------------------------------------------- services

def service(args) -> int:
    from .manager import state
    act = args.action
    try:
        if act == "list":
            us = services.units()
            if args.failed:
                us = [u for u in us if u["active"] == "failed"]
            table([[u["name"].removesuffix(".service"), state(u["sub"] or u["active"]),
                    L("beim Start", "at boot") if u.get("enabled") == "enabled" else "", u.get("description") or ""] for u in us],
                  [L("Dienst", "Service"), L("Zustand", "State"), "", L("Beschreibung", "Description")])
            return 0
        if not args.name:
            print(L("Welcher Dienst? akari service", "Which service? akari service") + f" {act} NAME", file=sys.stderr)
            return 2
        name = args.name if args.name.endswith(".service") else f"{args.name}.service"
        if act == "status":
            d = services.detail(name)
            rows = [[L("Zustand", "State"), f"{state(d['active'])} ({state(d['sub'])})"],
                    [L("Beim Start", "At boot"), d.get("enabled") or "–"],
                    ["PID", str(d.get("pid") or "–")],
                    [L("Speicher", "Memory"), motd.num(f"{d['memory'] / 1e6:.1f}") + " MB" if d.get("memory") else "–"],
                    [L("Seit", "Since"), d.get("since") or "–"], [L("Datei", "File"), d.get("path") or "–"]]
            print(f"{d['name']}  {motd.DIM}{d.get('description') or ''}{motd.RESET}")
            table(rows)
            return 0
        if act == "log":
            for e in services.log(name, args.lines):
                colour = "\033[38;5;203m" if e["p"] <= 3 else motd.WARN if e["p"] == 4 else ""
                stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(e["t"]))
                print(f"{motd.DIM}{stamp}{motd.RESET} {colour}{e['msg']}{motd.RESET if colour else ''}")
            return 0
        if not need_root():
            return 1
        d = services.act(name, act)
        print(f"{d['name']}: {state(d['active'])}")
    except services.ServiceError as e:
        return fail(e)
    return 0


# ---------------------------------------------------------------- updates

def update(args) -> int:
    from .manager import _wait_for_apt, ago, job_name
    act = args.action or "status"
    if act == "status":
        u = host.updates()
        auto = host.auto_updates()
        if u.get("running"):
            print(f"{job_name(u['running'])} …")
        n = len(u.get("packages") or [])
        print(L(f"{n} Updates verfügbar", f"{n} updates available") if n else L("Alles aktuell", "All up to date"),
              f"{motd.DIM}· {L('zuletzt geprüft', 'last checked')} {ago(u.get('checked'))}{motd.RESET}")
        print(L("Automatisch: ", "Automatic: ") + (L("an", "on") if auto.get("on") else L("aus", "off") if auto.get("installed") else L("nicht eingerichtet", "not set up")))
        table([[p["name"], p["from"], "→", p["to"]] for p in u.get("packages") or []])
        return 0
    if not need_root():
        return 1
    try:
        if act == "auto":
            if args.value is None:
                return fail(L("an oder aus? akari update auto on|off", "on or off? akari update auto on|off"))
            if on_off(args.value) and not host.auto_updates().get("installed"):
                host.start("auto")
                if not _wait_for_apt():
                    return 1
            a = host.set_auto_updates(on_off(args.value))
            print(L("Automatische Updates ", "Automatic updates ") + (L("an.", "on.") if a.get("on") else L("aus.", "off.")))
            return 0
        if act == "install" and not args.yes:
            n = len(host.upgradable())
            if not n:
                print(L("Alles aktuell.", "All up to date."))
                return 0
            if not ask(L(f"{n} Pakete auf den neuesten Stand bringen?", f"Bring {n} packages up to date?"), False):
                print(L("Nichts geändert.", "Nothing changed."))
                return 1
        host.start("check" if act == "check" else "install")
    except host.HostError as e:
        return fail(e)
    ok = _wait_for_apt()
    if act == "check" and ok:
        n = len(host.upgradable())
        print(L(f"{n} Updates verfügbar.", f"{n} updates available.") if n else L("Alles aktuell.", "All up to date."))
    else:
        print(L("Fertig.", "Done.") if ok else L("Das hat nicht geklappt. Das Protokoll steht oben.", "That did not work. apt's log is above."))
    return 0 if ok else 1


# ---------------------------------------------------------------- the machine

def hostcmd(args) -> int:
    if args.action == "name":
        if not args.value:
            print(os.uname().nodename)
            return 0
        if not need_root():
            return 1
        try:
            print(L("Der Rechner heißt jetzt ", "The machine is called ") + host.set_hostname(args.value) + ".")
        except host.HostError as e:
            return fail(e)
        return 0
    i = host.info()
    s = host.summary()
    c = host.clock()
    rows = [[L("Rechner", "Machine"), os.uname().nodename], ["System", f"{config.os_name()} · {config.base()}"],
            ["Kernel", os.uname().release], [L("Prozessor", "Processor"), f"{(i.get('cpu') or {}).get('model') or '–'} · {s.get('cores')} " + L("Kerne", "cores")],
            [L("Speicher", "Memory"), f"{motd.memory()}"], [L("Platte", "Disk"), motd.disk("/")],
            [L("Läuft seit", "Up for"), motd.uptime()], [L("Zeitzone", "Time zone"), c["timezone"] + (L(" · Zeit aus dem Netz", " · time from the network") if c["ntp"] else "")]]
    table(rows)
    return 0


def timecmd(args) -> int:
    if args.zone is None and args.ntp is None:
        c = host.clock()
        print(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {c['timezone']}")
        print(L("Zeit aus dem Netz (NTP): ", "Time from the network (NTP): ") + (L("an", "on") if c["ntp"] else L("aus", "off"))
              + (L(", abgeglichen", ", in sync") if c["synced"] else ""))
        return 0
    if not need_root():
        return 1
    try:
        host.set_clock(timezone=args.zone, ntp=None if args.ntp is None else on_off(args.ntp))
    except host.HostError as e:
        return fail(e)
    return timecmd(type("A", (), {"zone": None, "ntp": None})())


def keyboardcmd(args) -> int:
    k = host.keyboard()
    if not args.layout:
        print(L("Tastatur: ", "Keyboard: ") + str(k.get("layout") or "–"))
        table([[code, name] for code, name in host.LAYOUTS])
        return 0
    if not need_root():
        return 1
    try:
        host.set_keyboard(args.layout)
    except host.HostError as e:
        return fail(e)
    print(L("Tastatur: ", "Keyboard: ") + args.layout)
    return 0


def network(args) -> int:
    from . import netcfg
    act = getattr(args, "action", None) or "show"
    if act in ("set", "keep", "revert", "drop"):
        if not need_root():
            return 1
        try:
            if act == "keep":
                netcfg.keep()
                print(L("Behalten.", "Kept."))
                return 0
            if act == "revert":
                netcfg.revert()
                print(L("Zurück wie vorher.", "Back as before."))
                return 0
            if not args.port:
                print(L("Welcher Anschluss? akari network set ANSCHLUSS …", "Which port? akari network set PORT …"), file=sys.stderr)
                return 2
            if act == "drop":
                netcfg.drop(args.port)
                print(L(f"{args.port}: wieder wie ohne Akari.", f"{args.port}: as without Akari again."))
                return 0
            setting = {"mode": "dhcp" if args.dhcp else "static", "address": args.address or "", "gateway": args.gateway or "",
                       "dns": [d for d in (args.dns or "").split(",") if d.strip()]}
            p = netcfg.change(args.port, setting)
        except netcfg.NetError as e:
            return fail(e)
        print(L(f"Geändert. Ohne Bestätigung geht es in {p.get('left', netcfg.WAIT)} Sekunden zurück.",
                f"Changed. Without a yes it goes back in {p.get('left', netcfg.WAIT)} seconds."))
        return keep_or_revert(netcfg)
    n = host.network()
    shown = [i for i in n["interfaces"] if not i["name"].startswith("veth")]     # a container's end of its cable, not a port of this machine
    rows = [[i["name"], L("verbunden", "up") if i["up"] else L("getrennt", "down"), ", ".join(i["addresses"]) or "–", i.get("mac") or ""] for i in shown]
    table(rows, [L("Anschluss", "Interface"), L("Zustand", "State"), L("Adressen", "Addresses"), "MAC"])
    print(f"\n{L('Gateway', 'Gateway')}: {n.get('gateway') or '–'}   DNS: {', '.join(n.get('dns') or []) or '–'}")
    return 0


def firewallcmd(args) -> int:
    from . import firewall
    act = args.action or "status"
    if act == "status":
        st = firewall.state()
        print(L("Firewall: ", "Firewall: ") + (L("an", "on") if st["on"] else L("aus (alles darf herein)", "off (everything may come in)")))
        if st["on"]:
            where = {"any": L("überall", "everywhere"), "lan": L("lokales Netz", "local network")}
            table([[r["port"], where.get(r["from"], r["from"]), _t(r.get("comment") or ""), L("Rolle", "role") if r.get("role") not in (None, "ssh") else ""]
                   for r in st["open"]], [L("Offen", "Open"), L("Von", "From"), "", ""])
            print(L("Ping: ", "Ping: ") + (L("ja", "yes") if st["ping"] else L("nein", "no")))
            if st["container_ports"]:
                who = {"any": L("überall", "everywhere"), "lan": L("lokales Netz", "local network"), "proxy": "Reverse Proxy", "closed": L("gesperrt", "closed")}
                table([[p["port"], who.get(p["from"], p["from"]) + ("" if p["own"] else L(" (Standard)", " (default)")), p["container"]]
                       for p in st["container_ports"]], [L("Container-Port", "Container port"), L("Von", "From"), "Container"])
        if st["pending"]:
            print(L(f"Eine Änderung wartet noch {st['pending']['left']} s: akari firewall keep", f"A change waits {st['pending']['left']} s more: akari firewall keep"))
        return 0
    if not need_root():
        return 1
    try:
        if act == "keep":
            firewall.keep()
            print(L("Behalten.", "Kept."))
            return 0
        if act == "revert":
            firewall.revert()
            print(L("Zurück wie vorher.", "Back as before."))
            return 0
        s = firewall.load()
        if act in ("on", "off"):
            s["on"] = act == "on"
        elif act == "ping":
            s["ping"] = on_off(args.value or "on")
        elif act == "allow":
            if not args.value:
                return fail(L("Welcher Port? akari firewall allow 25565/tcp [--from lan]", "Which port? akari firewall allow 25565/tcp [--from lan]"))
            s["rules"] = [r for r in s["rules"] if r["port"] != firewall.check_rule({"port": args.value})["port"]] + [{"port": args.value, "from": args.source or "any", "comment": args.comment or ""}]
        elif act == "container":
            if not args.value or not args.source:
                return fail(L("akari firewall container 8080/tcp --from any|lan|proxy|closed|NETZ  ·  container default lan",
                              "akari firewall container 8080/tcp --from any|lan|proxy|closed|NET  ·  container default lan"))
            c = dict(s["containers"], ports=dict(s["containers"]["ports"]))
            if args.value == "default":
                c["default"] = args.source
            elif args.source == "default":
                c["ports"].pop(args.value if "/" in args.value else args.value + "/tcp", None)
            else:
                c["ports"][args.value if "/" in args.value else args.value + "/tcp"] = args.source
            s["containers"] = firewall.check_containers(c)
        elif act == "deny":
            port = firewall.check_rule({"port": args.value or ""})["port"]
            if not any(r["port"] == port for r in s["rules"]):
                return fail(L("Diese Regel gibt es nicht (Ports von Rollen folgen ihrer Rolle).", "There is no such rule (roles' ports follow their role)."))
            s["rules"] = [r for r in s["rules"] if r["port"] != port]
        firewall.change(s)
    except firewall.FirewallError as e:
        return fail(e)
    print(L("Geändert.", "Changed."))
    return keep_or_revert(firewall, "firewall")


def plancmd(args) -> int:
    from . import firewall, netcfg, plan
    act = args.action or "show"
    if act == "show":
        try:
            text = plan.write(plan.export())
        except Exception as e:                       # noqa: BLE001  e.g. not readable without root
            return fail(e)
        if args.file and args.file != "-":
            Path(args.file).write_text(text, encoding="utf-8")
            print(L(f"Geschrieben: {args.file}", f"Written: {args.file}"))
        else:
            print(text, end="")
        if not is_root():
            print(L("# (ohne Root fehlen die SSH-Schlüssel der Konten)", "# (without root the accounts' SSH keys are missing)"), file=sys.stderr)
        return 0
    if not args.file:
        print(L("Welcher Bauplan? akari plan", "Which plan? akari plan") + f" {act} DATEI", file=sys.stderr)
        return 2
    try:
        text = sys.stdin.read() if args.file == "-" else Path(args.file).read_text(encoding="utf-8")
        want = plan.read(text)
        ask_pw = (lambda name: new_password(name) or (_ for _ in ()).throw(plan.PlanError(L("Nichts geändert.", "Nothing changed.")))) if sys.stdin.isatty() else None
        todo = plan.steps(want, ask_pw)
    except (OSError, plan.PlanError, netcfg.NetError, firewall.FirewallError, ValueError) as e:
        return fail(e)
    if not todo:
        print(L("Nichts zu tun: der Rechner ist schon so.", "Nothing to do: the machine is so already."))
        return 0
    mark = {"add": "+", "remove": "-", "change": "~"}
    for st in todo:
        print(f"  {mark[st.kind]} {_t(st.what)}" + (f"{motd.DIM}  ({L('wartet auf Behalten', 'waits to be kept')}){motd.RESET}" if st.waits else ""))
    if act == "diff":
        return 0
    if not need_root():
        return 1
    if not ask(L(f"{len(todo)} Schritte anwenden?", f"Apply {len(todo)} steps?"), args.yes):
        print(L("Nichts geändert.", "Nothing changed."))
        return 1
    failed = 0
    for st in todo:
        print(f"{motd.KEY}›{motd.RESET} {_t(st.what)}")
        try:
            st.run()
        except Exception as e:                       # noqa: BLE001  one step that fails does not stop the others
            failed += 1
            print(f"  {_t(str(e))}", file=sys.stderr)
            continue
        if st.waits:
            if keep_or_revert(firewall if st.waits == "firewall" else netcfg, st.waits) != 0:
                failed += 1
    print(L("Fertig.", "Done.") if not failed else L(f"Fertig, {failed} Schritte nicht.", f"Done, {failed} steps not."))
    return 0 if not failed else 1


def stackcmd(args) -> int:
    """Several machines from one file: each gets its plan over SSH and applies it there (stack.py)."""
    from . import plan, stack
    try:
        st = stack.read(args.file)
        names = stack.machines(st, [n.strip() for n in args.only.split(",")] if args.only else None)
        plans = {n: stack.machine_plan(st, n) for n in names}
    except (stack.StackError, plan.PlanError) as e:
        return fail(e)
    if args.action == "show":
        for n in names:
            m = st["machines"][n]
            print(f"{motd.KEY}── {n}{motd.RESET} {motd.DIM}{m['host']}{motd.RESET}")
            print(plan.write(plans[n]))
        return 0
    results = []
    for n in names:
        m = st["machines"][n]
        print(f"\n{motd.KEY}── {n}{motd.RESET} {motd.DIM}{m['host']}{motd.RESET}", flush=True)
        try:
            path = stack.send(m, plan.write(plans[n]))
        except stack.StackError as e:
            print(f"  {_t(str(e))}", file=sys.stderr)
            results.append((n, None))
            continue
        results.append((n, stack.run(m, args.action, path, args.yes)))
    print()
    word = {None: L("nicht erreicht", "not reached"), 0: L("in Ordnung", "fine")}
    table([[n, st["machines"][n]["host"], word.get(code, L("mit Fehlern", "with errors"))] for n, code in results],
          [L("Rechner", "Machine"), "Host", L("Ergebnis", "Result")])
    return 0 if all(code == 0 for _, code in results) else 1


def fleetcmd(args) -> int:
    """The fleet: this machine's machines (leader), or this machine joining one (member). fleet.py."""
    from . import fleet
    act = args.action or "list"
    try:
        if act == "list":
            ms = fleet.overview() if is_root() else [{"name": m["name"], "host": m["host"], "reachable": None} for m in fleet.members()]
            if not ms:
                print(L("Noch keine Rechner. Auf einem neuen: sudo akari fleet join ", "No machines yet. On a new one: sudo akari fleet join ") + os.uname().nodename)
            word = {True: L("erreichbar", "reachable"), False: L("nicht erreichbar", "not reachable"), None: "?"}
            table([[m["name"], m["host"], word[m.get("reachable")], m.get("version") or "",
                    (L(f"{m['updates']} Updates", f"{m['updates']} updates") if m.get("updates") else "") if m.get("reachable") else _t(m.get("error") or "")]
                   for m in ms], [L("Rechner", "Machine"), "Host", L("Zustand", "State"), "Akari", ""])
            for r in fleet.requests() if is_root() else []:
                print(L(f"Möchte beitreten: {r['name']} ({r['host']}), Code {r['code']}: akari fleet accept {r['code'].replace(' ', '')}",
                        f"Wants to join: {r['name']} ({r['host']}), code {r['code']}: akari fleet accept {r['code'].replace(' ', '')}"))
            return 0
        if not need_root():
            return 1
        if act == "accept":
            m = fleet.accept(args.target or "")
            print(L(f"{m['name']} gehört jetzt zur Flotte.", f"{m['name']} is in the fleet now."))
        elif act == "reject":
            fleet.reject(args.target or "")
            print(L("Abgelehnt.", "Rejected."))
        elif act == "remove":
            fleet.remove(args.target or "")
            print(L(f"{args.target} gehört nicht mehr zur Flotte. Dort: sudo akari fleet leave", f"{args.target} is not in the fleet any more. There: sudo akari fleet leave"))
        elif act == "leave":
            fleet.leave()
            print(L("Kein Leiter kommt mehr herein (akari-fleet ist weg).", "No leader gets in any more (akari-fleet is gone)."))
        elif act == "join":
            return _join(fleet, args)
    except fleet.FleetError as e:
        return fail(e)
    return 0


def _join(fleet, args) -> int:
    """This machine joins LEADER's fleet: it asks, both show the code, and only when a person has
    compared them does it let the leader's key in."""
    import json
    import ssl
    import urllib.request
    if not args.target:
        return fail(L("Welcher Leiter? sudo akari fleet join LEITER", "Which leader? sudo akari fleet join LEADER"))
    base = args.target if args.target.startswith("https://") else f"https://{args.target}"
    ctx = ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE        # Akari's own certificate: the code below is the check
    def call(path, body=None):
        req = urllib.request.Request(base.rstrip("/") + path, data=json.dumps(body).encode() if body else None,
                                     headers={"Content-Type": "application/json"}, method="POST" if body else "GET")
        try:
            with urllib.request.urlopen(req, context=ctx, timeout=15) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            raise fleet.FleetError(json.loads(e.read() or b"{}").get("detail") or str(e)) from None
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise fleet.FleetError(L(f"{base} antwortet nicht: {e}", f"{base} does not answer: {e}")) from None
    lead = call("/api/fleet/key")
    lead = {"key": str(lead.get("key") or "").strip(), "name": "".join(c for c in str(lead.get("name") or "?") if c.isprintable())[:63]}
    if not fleet.LEADER_KEY.fullmatch(lead["key"]):
        return fail("Der Schlüssel des Leiters ist kein ed25519-Schlüssel.")
    mine = fleet.host_key()
    print(L(f"Leiter: {lead['name']}", f"Leader: {lead['name']}"))
    if not ask(L(f"{lead['name']} darf dann akari auf diesem Rechner ausführen. Beitreten?", f"{lead['name']} may then run akari on this machine. Join?"), args.yes):
        print(L("Nichts geändert.", "Nothing changed."))
        return 1
    addr = args.address or motd.address() or os.uname().nodename
    r = call("/api/fleet/join", {"name": os.uname().nodename, "host": addr, "port": args.port, "host_key": mine})
    here = fleet.code(lead["key"], mine)
    print(L(f"\nCode: {here}", f"\nCode: {here}"))
    if not fleet.same_code(r.get("code"), here):
        print(L("Der Leiter zeigt einen anderen Code. Nicht beigetreten: dort die Anfrage ablehnen und beide auf denselben Stand von Akari bringen.",
                "The leader shows another code. Not joined: reject the request there and bring both to the same version of Akari."), file=sys.stderr)
        return 1
    # that both answers agree says nothing: whoever sits in between gives both. The person looking at the leader decides.
    if not ask(L(f"Auf {lead['name']} den Server-Manager → Rechner öffnen. Steht dort derselbe Code?",
                 f"Open Server Manager → Machines on {lead['name']}. Does it show the same code?"), args.yes):
        print(L("Nichts geändert. Die Anfrage beim Leiter ablehnen.", "Nothing changed. Reject the request on the leader."))
        return 1
    fleet.allow(lead["key"])
    print(L(f"Beigetreten. Jetzt auf {lead['name']} annehmen.", f"Joined. Now accept it on {lead['name']}."))
    return 0


def keep_or_revert(netcfg, cmd: str = "network") -> int:
    """Ask, here, whether the change stays; no answer in time (or the connection gone) and the timer takes it back."""
    import select
    if not sys.stdin.isatty():
        print(L(f"akari {cmd} keep, sonst geht es von selbst zurück.", f"akari {cmd} keep, or it goes back by itself."))
        return 0
    print(L("Noch erreichbar? Behalten? [j/N] ", "Still reachable? Keep it? [y/N] "), end="", flush=True)
    left = (netcfg.pending() or {}).get("left", 0)
    ready, _, _ = select.select([sys.stdin], [], [], max(1, left - 2))
    answer = sys.stdin.readline().strip().lower() if ready else ""
    if answer in ("j", "ja", "y", "yes"):
        netcfg.keep()
        print(L("Behalten.", "Kept."))
        return 0
    netcfg.revert()
    print(L("\nZurück wie vorher.", "\nBack as before."))
    return 1


def power(args) -> int:
    if not need_root():
        return 1
    what = L("neu starten", "restart") if args.cmd == "reboot" else L("ausschalten", "power off")
    if not ask(L(f"Den Rechner jetzt {what}?", f"{what.capitalize()} the machine now?"), args.yes):
        print(L("Nichts geändert.", "Nothing changed."))
        return 1
    try:
        host.power(args.cmd)
    except host.HostError as e:
        return fail(e)
    print(L("In zwei Sekunden.", "In two seconds."))
    return 0


# ---------------------------------------------------------------- Compose stacks (stacks.py)

def _findings(found: list[dict]) -> None:
    for f in found:
        mark = {"danger": "!!", "warn": " !"}.get(f.get("level"), "  ")
        print(f"  {mark} {f.get('service') or '–'}: {_t(f.get('text') or '')}")


def composecmd(args) -> int:
    from . import stacks
    act = args.action or "list"
    try:
        if act == "list":
            ov = stacks.overview()
            if not ov["installed"]:
                print(L("Kein Docker Compose: sudo akari role add container", "No Docker Compose: sudo akari role add container"))
                return 0
            state = {"running": L("läuft", "running"), "stopped": L("steht", "stopped"), "partial": L("teils", "partly"), "empty": L("leer", "empty")}
            table([[x["name"], state[x["state"]] + (f" ({x['running']}/{x['total']})" if x["total"] else ""),
                    ", ".join(x["updates"]) and L("Update: ", "update: ") + ", ".join(x["updates"]) or "",
                    ("auto " if x["auto_update"] else "") + (L("Sicherung", "backup") if x["backup"] else ""), x["job"] or "", x["dir"]]
                   for x in ov["stacks"]], ["Stack", L("Zustand", "State"), "", "", L("Aufgabe", "Job"), L("Ordner", "Folder")])
            if ov["foreign"]:
                print(L("Von Hand gestartet (akari compose adopt NAME übernimmt):", "Started by hand (akari compose adopt NAME takes it over):"))
                for x in ov["foreign"]:
                    print(f"  {x['name']}  {x['running']}/{x['total']}  {x['dir'] or ''}")
            return 0
        if act == "maint":
            if not need_root():
                return 1
            if args.here:                      # the timer's unit: run here, not in a unit of its own
                return stacks.maint()
            stacks.start_maint(os.environ.get("SUDO_USER", "root"))
            print(L("Prüft im Hintergrund: akari compose list", "Checking in the background: akari compose list"))
            return 0
        if not args.name:
            print(L("Welcher Stack? akari compose", "Which stack? akari compose") + f" {act} NAME", file=sys.stderr)
            return 2
        name = args.name
        if act == "show":
            r = stacks.read(name)
            print(f"{motd.DIM}{r['dir']}/{r['file']}{motd.RESET}")
            sys.stdout.write(r["compose"])
            found = stacks.check(name, r["compose"], r["env"], r["dir"])["findings"]
            if found:
                print(L("Hinweise:", "Findings:"))
                _findings(found)
            return 0
        if act == "backups":
            for b in stacks.backups(name):
                print(f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(b['at']))}  {b['size'] // 1048576} MB  {b['file']}")
            return 0
        if act == "logs":
            sys.stdout.write(stacks.log(name, args.lines))
            return 0
        if not need_root():
            return 1
        by = os.environ.get("SUDO_USER", "root")
        if act == "adopt":
            stacks.adopt(name, by)
            print(L(f"{name} ist jetzt ein Stack; seine Dateien bleiben, wo sie sind.", f"{name} is a stack now; its files stay where they are."))
            return 0
        if act == "set":
            if not args.file:
                return fail(L("Welche Datei? akari compose set NAME compose.yaml [--env .env]", "Which file? akari compose set NAME compose.yaml [--env .env]"))
            compose = sys.stdin.read() if args.file == "-" else Path(args.file).read_text(encoding="utf-8")
            env = Path(args.env).read_text(encoding="utf-8") if args.env else (stacks.read(name)["env"] if name in stacks.load()["stacks"] else "")
            new = name not in stacks.load()["stacks"]
            try:
                r = stacks.save(name, compose, env, by=by, accept=args.accept, new=new)
            except stacks.StackRisk as e:
                print(_t(str(e)), file=sys.stderr)
                _findings(e.findings)
                print(L(f"Wenn das so sein soll: dasselbe noch einmal mit --accept {e.fingerprint}",
                        f"If that is meant: the same again with --accept {e.fingerprint}"), file=sys.stderr)
                return 1
            if r["findings"]:
                _findings(r["findings"])
            print(L(f"Gesichert. Starten: sudo akari compose up {name}", f"Saved. Start: sudo akari compose up {name}"))
            return 0
        if act == "accept":
            r = stacks.read(name)
            found = stacks.check(name, r["compose"], r["env"], r["dir"])
            if not stacks.risky(found["findings"]):
                print(L("Nichts zu erlauben.", "Nothing to allow."))
                return 0
            _findings(stacks.risky(found["findings"]))
            if args.accept != found["fingerprint"]:
                print(L(f"Das gibt diesem Stack Rechte über den ganzen Rechner. Erlauben: akari compose accept {name} --accept {found['fingerprint']}",
                        f"That gives this stack power over the whole machine. Allow: akari compose accept {name} --accept {found['fingerprint']}"))
                return 1
            stacks.accept(name, args.accept, by)
            print(L("Erlaubt, bis sich die Datei ändert.", "Allowed, until the file changes."))
            return 0
        if act == "auto":
            what = args.file or ""
            if what not in ("update", "backup") or args.value not in ("on", "off"):
                return fail(L("akari compose auto NAME update|backup on|off", "akari compose auto NAME update|backup on|off"))
            stacks.settings(name, **{("auto_update" if what == "update" else "backup"): args.value == "on"})
            print(L("Gesichert.", "Saved."))
            return 0
        if act == "forget":
            q = (L(f"Stack {name} anhalten und samt Ordner und Volumes LÖSCHEN? Das geht nicht rückgängig.",
                   f"Stop stack {name} and DELETE its folder and volumes? This cannot be undone.") if args.delete
                 else L(f"Stack {name} anhalten und von der Liste nehmen? Dateien und Volumes bleiben.",
                        f"Stop stack {name} and take it off the list? Files and volumes stay."))
            if not ask(q, args.yes and not args.delete):
                print(L("Nichts geändert.", "Nothing changed."))
                return 1
            stacks.forget(name, delete=args.delete)
            print(L("Erledigt.", "Done."))
            return 0
        if act == "restore" and not ask(L(f"{name} anhalten und aus {args.file} zurückholen? Was jetzt im Ordner und in den Volumes ist, wird ersetzt.",
                                          f"Stop {name} and bring it back from {args.file}? What is in its folder and volumes now is replaced."), args.yes):
            print(L("Nichts geändert.", "Nothing changed."))
            return 1
        try:
            stacks.start(name, act, args.file or "", by)
        except stacks.StackRisk as e:
            print(_t(str(e)), file=sys.stderr)
            _findings(e.findings)
            print(L(f"Erlauben: sudo akari compose accept {name}", f"Allow: sudo akari compose accept {name}"), file=sys.stderr)
            return 1
        print(L(f"Läuft im Hintergrund: journalctl -fu akari-stack-{name}", f"Running in the background: journalctl -fu akari-stack-{name}"))
    except (stacks.StackError, OSError) as e:
        return fail(e)
    return 0


# ---------------------------------------------------------------- web addresses (proxy.py)

def proxycmd(args) -> int:
    from . import proxy
    act = args.action or "list"
    try:
        if act == "list":
            st = proxy.state()
            table([[x["url"], str(x["port"]), x["tls"], L("lokal", "local") if x["access"] == "lan" else L("alle", "all"),
                    (x["target"] or {}).get("container") or L("(kein Container)", "(no container)")]
                   for x in st["sites"]], [L("Adresse", "Address"), "Port", L("Zertifikat", "Certificate"), L("Wer", "Who"), "Container"])
            ext = st["external"]
            print(L("Anderer Reverse Proxy: ", "Other reverse proxy: ") + (", ".join(ext["addresses"]) if ext["on"] else L("keiner", "none")))
            return 0
        if not need_root():
            return 1
        if act == "add":
            if not args.host or not args.port:
                return fail(L("akari proxy add cloud.example.org 8080", "akari proxy add cloud.example.org 8080"))
            x = proxy.set_site({"host": args.host, "port": args.port, "tls": args.tls, "access": args.access})
            print(f"https://{x['host']} → 127.0.0.1:{x['port']}")
            return 0
        if act == "remove":
            proxy.remove_site(args.host or "")
            print(L("Entfernt.", "Removed."))
            return 0
        if act == "external":
            addrs = [a for a in [args.host, args.port, *args.more] if a]
            if addrs == ["off"]:
                proxy.set_external({"on": False, "addresses": proxy.load()["external"]["addresses"]})
            else:
                proxy.set_external({"on": True, "addresses": addrs})
            print(L("Gesichert.", "Saved."))
            return 0
    except proxy.ProxyError as e:
        return fail(e)
    return 0


# ---------------------------------------------------------------- the parser

def register(sub) -> dict:
    """The subcommands, on manager.main's parser; returns which function each runs."""
    u = sub.add_parser("user", help=L("Konten: list, add, remove, passwd, admin, ssh-password", "accounts: list, add, remove, passwd, admin, ssh-password"))
    u.add_argument("action", choices=["list", "add", "remove", "passwd", "admin", "ssh-password"], nargs="?", default="list")
    u.add_argument("name", nargs="?")
    u.add_argument("value", nargs="?", help="on|off")
    u.add_argument("--fullname", help=L("der ganze Name", "the full name"))
    u.add_argument("--admin", action="store_true", help=L("darf verwalten", "may manage"))
    u.add_argument("-y", "--yes", action="store_true")
    f = sub.add_parser("share", help=L("Freigaben des Dateiservers: list, set, remove", "the file server's shares: list, set, remove"))
    f.add_argument("action", choices=["list", "set", "remove"], nargs="?", default="list")
    f.add_argument("name", nargs="?")
    f.add_argument("--path", help="/srv/shares/NAME")
    f.add_argument("--users", help=L("Konten mit Komma, leer: alle", "accounts with commas, empty: every one"))
    f.add_argument("--read-only", choices=["on", "off"])
    f.add_argument("--guest", choices=["on", "off"])
    f.add_argument("--comment")
    f.add_argument("-y", "--yes", action="store_true")
    dr = sub.add_parser("drive", help=L("Netzlaufwerke (SMB, NFS, iSCSI): list, set, on, off, remove, scan", "network drives (SMB, NFS, iSCSI): list, set, on, off, remove, scan"))
    dr.add_argument("action", choices=["list", "set", "on", "off", "remove", "scan"], nargs="?", default="list")
    dr.add_argument("name", nargs="?", help=L("das Laufwerk; bei scan: smb, nfs oder iscsi", "the drive; for scan: smb, nfs or iscsi"))
    dr.add_argument("--type", dest="kind", choices=["smb", "nfs", "iscsi"])
    dr.add_argument("--server", help="nas.local, 192.168.1.20, iSCSI: nas.local:3260")
    dr.add_argument("--remote", help=L("Freigabe (Fotos), Export (/srv/nfs/fotos) oder IQN", "share (Photos), export (/srv/nfs/photos) or IQN"))
    dr.add_argument("--path", help="/mnt/NAME")
    dr.add_argument("--user", help=L("Konto auf dem Server (SMB) oder CHAP (iSCSI); leer: Gast", "account on the server (SMB) or CHAP (iSCSI); empty: guest"))
    dr.add_argument("--password", action="store_true", help=L("nach einem neuen Passwort fragen", "ask for a new password"))
    dr.add_argument("--domain")
    dr.add_argument("--version", help="SMB: 3.1.1, 3.0, 2.1, 2.0, 1.0 · NFS: 4.2, 4.1, 4, 3")
    dr.add_argument("--owner", help=L("SMB: wem die Dateien hier gehören", "SMB: whose the files are here"))
    dr.add_argument("--shared", choices=["on", "off"], help=L("alle Konten dürfen", "every account may"))
    dr.add_argument("--read-only", choices=["on", "off"])
    dr.add_argument("--lun", type=int)
    dr.add_argument("--part", type=int, help=L("iSCSI: Partition, 0 die ganze Platte", "iSCSI: partition, 0 the whole disk"))
    dr.add_argument("--options", help="noatime,soft")
    dr.add_argument("--format", action="store_true", help=L("iSCSI: ein leeres Laufwerk mit ext4 formatieren", "iSCSI: format an empty drive with ext4"))
    dr.add_argument("-y", "--yes", action="store_true")
    v = sub.add_parser("vpn", help=L("das VPN (WireGuard): status, add, remove, set", "the VPN (WireGuard): status, add, remove, set"))
    v.add_argument("action", choices=["status", "add", "remove", "set"], nargs="?", default="status")
    v.add_argument("name", nargs="?", help=L("das Gerät", "the device"))
    v.add_argument("--route", choices=["lan", "all"], default="lan", help=L("lan: nur das Heimnetz, all: alles", "lan: the home network only, all: everything"))
    v.add_argument("--conf-only", action="store_true", help=L("nur die Datei ausgeben (für > handy.conf)", "print only the file (for > phone.conf)"))
    v.add_argument("--endpoint", help="heim.example.org")
    v.add_argument("--port", type=int)
    v.add_argument("--dns", help="192.168.1.1")
    v.add_argument("--subnet", help="10.8.0.0/24")
    v.add_argument("-y", "--yes", action="store_true")
    c = sub.add_parser("compose", help=L("Docker-Stacks: list, show, set, up, down, update, backup, restore, adopt …", "Docker stacks: list, show, set, up, down, update, backup, restore, adopt …"))
    c.add_argument("action", choices=["list", "show", "set", "up", "down", "restart", "update", "check", "logs", "backup", "backups",
                                      "restore", "accept", "auto", "forget", "adopt", "maint"], nargs="?", default="list")
    c.add_argument("name", nargs="?", help=L("der Stack", "the stack"))
    c.add_argument("file", nargs="?", help=L("set: compose.yaml (- für stdin); restore: die Sicherung; auto: update|backup", "set: compose.yaml (- for stdin); restore: the backup; auto: update|backup"))
    c.add_argument("value", nargs="?", help="on|off")
    c.add_argument("--env", help=L("set: die .env-Datei", "set: the .env file"))
    c.add_argument("--accept", help=L("erlaubt genau die gezeigten Hinweise (ihr Fingerabdruck)", "allows exactly the findings shown (their fingerprint)"))
    c.add_argument("--delete", action="store_true", help=L("forget: auch Ordner und Volumes löschen", "forget: also delete folder and volumes"))
    c.add_argument("--here", action="store_true", help=__import__('argparse').SUPPRESS)
    c.add_argument("-n", "--lines", type=int, default=200)
    c.add_argument("-y", "--yes", action="store_true")
    x = sub.add_parser("proxy", help=L("Webadressen für Container: list, add, remove, external", "web addresses for containers: list, add, remove, external"))
    x.add_argument("action", choices=["list", "add", "remove", "external"], nargs="?", default="list")
    x.add_argument("host", nargs="?", help="cloud.example.org")
    x.add_argument("port", nargs="?")
    x.add_argument("more", nargs="*")
    x.add_argument("--tls", choices=["internal", "public"])
    x.add_argument("--access", choices=["lan", "any"], default="lan")
    s = sub.add_parser("service", help=L("Dienste: list, status, start, stop, restart, enable, disable, log", "services: list, status, start, stop, restart, enable, disable, log"))
    s.add_argument("action", choices=["list", "status", "start", "stop", "restart", "enable", "disable", "log"], nargs="?", default="list")
    s.add_argument("name", nargs="?")
    s.add_argument("--failed", action="store_true", help=L("nur fehlgeschlagene", "only failed ones"))
    s.add_argument("-n", "--lines", type=int, default=50)
    p = sub.add_parser("update", help=L("Updates: status, check, install, auto on|off", "updates: status, check, install, auto on|off"))
    p.add_argument("action", choices=["status", "check", "install", "auto"], nargs="?", default="status")
    p.add_argument("value", nargs="?", help="on|off")
    p.add_argument("-y", "--yes", action="store_true")
    h = sub.add_parser("host", help=L("der Rechner; host name NEU benennt ihn", "the machine; host name NEW renames it"))
    h.add_argument("action", choices=["info", "name"], nargs="?", default="info")
    h.add_argument("value", nargs="?")
    t = sub.add_parser("time", help=L("Uhrzeit, Zeitzone, NTP", "time, time zone, NTP"))
    t.add_argument("--zone", help="Europe/Berlin …")
    t.add_argument("--ntp", choices=["on", "off"])
    k = sub.add_parser("keyboard", help=L("die Tastaturbelegung", "the keyboard layout"))
    k.add_argument("layout", nargs="?")
    n = sub.add_parser("network", help=L("Anschlüsse, Adressen, Gateway, DNS; set ändert, mit Weg zurück", "interfaces, addresses, gateway, DNS; set changes, with a way back"))
    n.add_argument("action", choices=["show", "set", "keep", "revert", "drop"], nargs="?", default="show")
    n.add_argument("port", nargs="?")
    n.add_argument("--dhcp", action="store_true", help=L("Adresse vom Router", "address from the router"))
    n.add_argument("--address", help="192.168.1.10/24")
    n.add_argument("--gateway", help="192.168.1.1")
    n.add_argument("--dns", help="1.1.1.1,9.9.9.9")
    fl = sub.add_parser("fleet", help=L("die Flotte: list, accept, reject, remove; hier: join LEITER, leave", "the fleet: list, accept, reject, remove; here: join LEADER, leave"))
    fl.add_argument("action", choices=["list", "join", "accept", "reject", "remove", "leave"], nargs="?", default="list")
    fl.add_argument("target", nargs="?", help=L("Leiter, Code oder Rechner", "leader, code or machine"))
    fl.add_argument("--address", help=L("unter welcher Adresse der Leiter diesen Rechner erreicht", "the address the leader reaches this machine at"))
    fl.add_argument("--port", type=int, default=22, help=L("SSH-Port dieses Rechners", "this machine's SSH port"))
    fl.add_argument("-y", "--yes", action="store_true", help=L("nicht fragen; der Code wird dann nicht verglichen", "do not ask; the code is then not compared"))
    k = sub.add_parser("stack", help=L("mehrere Rechner aus einer Datei: show, diff, apply STACK.toml", "several machines from one file: show, diff, apply STACK.toml"))
    k.add_argument("action", choices=["show", "diff", "apply"])
    k.add_argument("file")
    k.add_argument("--only", help=L("nur diese Rechner, mit Komma", "only these machines, with commas"))
    k.add_argument("-y", "--yes", action="store_true")
    b = sub.add_parser("plan", help=L("der Bauplan des Rechners: show, diff DATEI, apply DATEI", "the machine's plan: show, diff FILE, apply FILE"))
    b.add_argument("action", choices=["show", "diff", "apply"], nargs="?", default="show")
    b.add_argument("file", nargs="?", help=L("eine .toml-Datei, - für stdin", "a .toml file, - for stdin"))
    b.add_argument("-y", "--yes", action="store_true")
    w = sub.add_parser("firewall", help=L("Firewall: status, on, off, allow PORT, deny PORT, ping on|off", "firewall: status, on, off, allow PORT, deny PORT, ping on|off"))
    w.add_argument("action", choices=["status", "on", "off", "allow", "deny", "ping", "container", "keep", "revert"], nargs="?", default="status")
    w.add_argument("value", nargs="?", help="25565/tcp, 8000-8010/udp, on|off")
    w.add_argument("--from", dest="source", default=None, help=L("any, lan oder ein Netz wie 192.168.1.0/24", "any, lan or a network like 192.168.1.0/24"))
    w.add_argument("--comment")
    for c in ("reboot", "poweroff"):
        x = sub.add_parser(c, help=L("neu starten" if c == "reboot" else "ausschalten", "restart" if c == "reboot" else "power off"))
        x.add_argument("-y", "--yes", action="store_true")
    return {"user": user, "share": share, "vpn": vpncmd, "compose": composecmd, "proxy": proxycmd, "drive": drive, "service": service, "update": update, "host": hostcmd, "time": timecmd,
            "keyboard": keyboardcmd, "network": network, "firewall": firewallcmd, "plan": plancmd, "stack": stackcmd, "fleet": fleetcmd, "reboot": power, "poweroff": power}
