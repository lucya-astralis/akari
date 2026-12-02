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
            if st["docker"]:
                print(f"{motd.DIM}" + L("Docker veröffentlicht Ports an der Firewall vorbei.", "Docker publishes ports past the firewall.") + motd.RESET)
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
            s["rules"] = [r for r in s["rules"] if r["port"] != firewall.check_rule({"port": args.value})["port"]] + [{"port": args.value, "from": args.source, "comment": args.comment or ""}]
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
    """This machine joins LEADER's fleet: it lets the leader's key in, then asks, and both show the code."""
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
    mine = fleet.host_key()
    print(L(f"Leiter: {lead['name']}", f"Leader: {lead['name']}"))
    if not ask(L(f"{lead['name']} darf dann akari auf diesem Rechner ausführen. Beitreten?", f"{lead['name']} may then run akari on this machine. Join?"), args.yes):
        print(L("Nichts geändert.", "Nothing changed."))
        return 1
    fleet.allow(lead["key"])
    addr = args.address or motd.address() or os.uname().nodename
    r = call("/api/fleet/join", {"name": os.uname().nodename, "host": addr, "port": args.port, "host_key": mine})
    here = fleet.code(lead["key"], mine)
    print(L(f"\nCode: {here}", f"\nCode: {here}") + ("" if r.get("code") == here else L("  (der Leiter zeigt einen anderen: nicht annehmen!)", "  (the leader shows another: do not accept!)")))
    print(L(f"Auf {lead['name']} unter Server-Manager → Rechner annehmen, wenn dort derselbe Code steht.",
            f"Accept it on {lead['name']} under Server Manager → Machines, if it shows the same code."))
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
    fl.add_argument("-y", "--yes", action="store_true")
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
    w.add_argument("action", choices=["status", "on", "off", "allow", "deny", "ping", "keep", "revert"], nargs="?", default="status")
    w.add_argument("value", nargs="?", help="25565/tcp, 8000-8010/udp, on|off")
    w.add_argument("--from", dest="source", default="any", help=L("any, lan oder ein Netz wie 192.168.1.0/24", "any, lan or a network like 192.168.1.0/24"))
    w.add_argument("--comment")
    for c in ("reboot", "poweroff"):
        x = sub.add_parser(c, help=L("neu starten" if c == "reboot" else "ausschalten", "restart" if c == "reboot" else "power off"))
        x.add_argument("-y", "--yes", action="store_true")
    return {"user": user, "share": share, "service": service, "update": update, "host": hostcmd, "time": timecmd,
            "keyboard": keyboardcmd, "network": network, "firewall": firewallcmd, "plan": plancmd, "stack": stackcmd, "fleet": fleetcmd, "reboot": power, "poweroff": power}
