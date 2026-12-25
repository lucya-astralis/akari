"""akari: the Server-Manager at the console, and its commands.

The same machine the Server-Manager in the browser shows, for the console on
the machine itself and for SSH: what it is, its roles, its services, its
updates. It is no second implementation: roles, apt jobs and services are
roles.py, host.py and services.py, as akarid uses them, so an apt job started
here shows in the browser and the other way round.

    akari                         the manager, full screen (curses)
    akari roles                   the roles and whether each is here
    akari role add|remove ID      add or take away a role, apt's log follows
    akari status                  the machine at a glance

In English, or in German where the system speaks German (motd.german()):
fixed texts are German here and translated as they are drawn (t, EN); texts
with values in them say both (L).

Everyone may look; changing needs root. The manager asks, when a change is
wanted, whether to start again with sudo.

Only the standard library: curses draws, a thread fetches (systemctl, apt and
dpkg can take a moment, the screen does not wait for them)."""

from __future__ import annotations

import argparse
import contextlib
import curses
import locale
import os
import shutil
import sys
import textwrap
import threading
import time

from . import accounts, config, host, motd, roles, services

L = motd.L

# the fixed texts in English: the manager's own, the roles' (roles.py) and the errors it shows (roles, host, services)
EN = {
    "Übersicht": "Overview", "Rollen": "Roles", "Dienste": "Services", "Updates": "Updates",
    "Das Fenster ist zu klein für den Manager (mindestens 64 × 18).": "The window is too small for the manager (64 × 18 at least).",
    "q beendet.": "q quits.", "Verwalten": "Managing", "Nur lesen · sudo akari": "Read-only · sudo akari",
    "Bereich": "page", "wählen": "select", "Hilfe": "help", "Ende": "quit", "hinzufügen/entfernen": "add/remove",
    "Protokoll": "log", "Start/Stopp/Neu": "start/stop/restart", "suchen": "search", "prüfen": "check",
    "installieren": "install", "automatisch": "automatic",
    "Einen Moment …": "One moment …", "Dieser Rechner": "This machine", "Im Browser": "In a browser",
    "Läuft seit": "Up for", "Last": "Load", "Speicher": "Memory", "Platte": "Disk", "keine Netzwerkadresse": "no network address",
    "Noch keine. ": "None yet. ", "zeigt, was sich hinzufügen lässt.": "shows what can be added.", "Zustand": "Health",
    "4 zeigt sie": "4 shows them", "aktuell": "up to date", "noch nicht geprüft": "not checked yet", "alle in Ordnung": "all well",
    "Auf diesem Rechner": "On this machine", "Hinzufügen": "Add", "Bald": "Soon", "übernommen": "adopted", "da": "here",
    "bald": "soon", "wird hinzugefügt": "being added", "wird entfernt": "being removed", "Kommt noch.": "Still to come.",
    "Ports": "Ports", "Pakete": "Packages", "Im Browser: ": "In a browser: ", "Nichts gefunden.": "Nothing found.",
    "apt wird gefragt …": "Asking apt …", "Läuft auch weiter, wenn der Manager zu ist.": "Goes on when the manager is closed.",
    "Alles aktuell": "All up to date", "Tasten": "Keys", "Bereich wechseln (auch Tab, ← →)": "switch page (also Tab, ← →)",
    "Bild ↑ ↓": "PgUp PgDn", "seitenweise": "a page at a time",
    "Rolle hinzufügen oder entfernen, Protokoll eines Dienstes": "add or remove a role, a service's log",
    "Dienst starten, stoppen, neu starten": "start, stop, restart a service", "Dienste durchsuchen, Esc leert": "search the services, Esc clears",
    "Updates prüfen, installieren": "check for updates, install them", "automatische Updates an oder aus": "automatic updates on or off",
    "Maus": "Mouse", "Bereiche und Zeilen lassen sich anklicken": "click pages, rows, buttons and the keys below; the wheel scrolls",
    "beenden": "quit", "Ändern dürfen Konten, die verwalten: sudo akari.": "Accounts that manage may change things: sudo akari.",
    "Mit Root-Rechten: Änderungen gehen sofort an apt und systemd.": "As root: changes go straight to apt and systemd.",
    "Ändern braucht Root-Rechte. Den Manager mit sudo neu starten? sudo fragt nach deinem Passwort.":
        "Changing needs root. Start the manager again with sudo? sudo asks for your password.",
    "Mit sudo": "With sudo", "Das hat nicht geklappt.": "That did not work.", "Diese Rolle kommt noch.": "This role is still to come.",
    "apt arbeitet gerade. Danach geht es weiter.": "apt is busy. Try again when it is done.", "apt arbeitet gerade.": "apt is busy.",
    "Entfernen": "Remove", "Installieren": "Install", "Updates installieren?": "Install the updates?",
    "Die Pakete der Rolle werden entfernt. Daten bleiben.": "The role's packages are removed. Data stays.",
    "Diesen Dienst braucht Akari selbst. Er lässt sich hier nicht anhalten.": "Akari needs this service itself. It cannot be stopped here.",
    "Nur lesen. Zum Ändern: sudo akari (oder einfach eine Änderung wählen).": "Read-only. To change things: sudo akari (or just pick a change).",
    "Esc schließt": "Esc closes", "Noch nichts.": "Nothing yet.", "Schon von Hand eingerichtet: als Rolle übernommen.": "Set up by hand before: taken over as a role.",
    "Konten": "Accounts", "System": "System", "neu": "new", "Passwort": "Password", "verwalten": "manage",
    "SSH-Passwort": "SSH password", "löschen": "delete", "Passwort ändern": "password", "ändern": "change", "verwaltet": "manages",
    "Noch keine Konten.": "No accounts yet.", "Rechnername": "Machine name", "Zeitzone": "Time zone",
    "Zeit aus dem Netz": "Time from the network", "Tastatur": "Keyboard", "Neu starten": "Restart", "Ausschalten": "Power off",
    "Netzwerk": "Network", "Gateway": "Gateway", "Neues Konto": "New account", "Name": "Name", "Ganzer Name": "Full name",
    "Noch einmal": "Once more", "Darf verwalten": "May manage", "Anlegen": "Make", "Speichern": "Save",
    "Die beiden Passwörter sind nicht gleich.": "The two passwords do not match.", "Umbenennen": "Rename",
    "Der Rechner startet in zwei Sekunden neu.": "The machine restarts in two seconds.",
    "Der Rechner schaltet sich in zwei Sekunden aus.": "The machine powers off in two seconds.",
    "Tab: nächstes Feld · Leertaste: anhaken · Enter: los · Esc: abbrechen": "Tab: next field · Space: tick · Enter: go · Esc: cancel",
    "n  ⏎  a  s  x": "n  ⏎  a  s  x", "Konto anlegen, Passwort, verwalten, SSH mit Passwort, löschen": "new account, password, manage, SSH with password, delete",
    "Zahlen": "Codes", "Das eigene Konto löscht man hier nicht.": "Your own account is not deleted here.",
    # roles.py
    "Die Oberfläche im Browser: Fenster, Apps und die ganze Verwaltung. Ohne sie verwaltet akari in der Konsole.":
        "The interface in the browser: windows, apps and all of the administration. Without it, akari manages at the console.",
    "Die Oberfläche im Browser verschwindet, auch diese hier, sobald apt fertig ist. Danach: an der Konsole oder per SSH anmelden und akari eingeben. Konten und Dateien bleiben.":
        "The interface in the browser goes away, this one too, once apt is done. Then: sign in at the console or over SSH and type akari. Accounts and files stay.",
    "App Docker": "the Docker app", "Einstellungen → Dateifreigabe": "Settings → File sharing",
    "Container-Host": "Container host", "Dateiserver": "File server", "Spieleserver": "Game servers", "Medienserver": "Media server",
    "Docker und Compose: Dienste in Containern, neben dem Desktop.": "Docker and Compose: services in containers, next to the desktop.",
    "Samba: Ordner im Netz freigeben, für Windows, macOS und Linux.": "Samba: share folders on the network, for Windows, macOS and Linux.",
    "Spieleserver mit einem bewährten Panel (Pelican, Crafty), in Containern.": "Game servers with a proven panel (Pelican, Crafty), in containers.",
    "Sunshine und Steam: spielen per Moonlight auf jedem Gerät. Begleitete Einrichtung je nach GPU.":
        "Sunshine and Steam: play with Moonlight on any device. A guided setup for each kind of GPU.",
    "Jellyfin: Filme, Serien und Musik für alle Geräte im Haus.": "Jellyfin: films, series and music for every device in the house.",
    "WireGuard: von unterwegs ins eigene Netz, das Handy per QR-Code.": "WireGuard: into your own network from anywhere, the phone by QR code.",
    "Docker hält an, alle Container stoppen. Images, Volumes und Container bleiben in /var/lib/docker.":
        "Docker stops, and every container with it. Images, volumes and containers stay in /var/lib/docker.",
    "Freigaben sind danach nicht mehr erreichbar. Die Ordner und /etc/samba bleiben.": "Shares are out of reach afterwards. The folders and /etc/samba stay.",
    "Diese Rolle gibt es nicht.": "There is no such role.", "Unbekannte Aktion.": "Unknown action.",
    "apt arbeitet schon.": "apt is busy already.", "Unbekannte Aufgabe.": "Unknown job.",
    "Diesen Dienst gibt es nicht.": "There is no such service.",
    "unattended-upgrades fehlt. Erst installieren.": "unattended-upgrades is missing. Install it first.",
}


def t(s: str) -> str:
    """A fixed German text as the console speaks: itself, or its English."""
    return s if motd.german() else EN.get(s, s)

PAGES = [("overview", "Übersicht"), ("roles", "Rollen"), ("services", "Dienste"), ("updates", "Updates"),
         ("accounts", "Konten"), ("system", "System")]
NAV_W = 18
SPIN = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
STATES = {"active": ("läuft", "running"), "running": ("läuft", "running"), "inactive": ("aus", "off"), "dead": ("aus", "off"),
          "failed": ("fehlgeschlagen", "failed"), "exited": ("erledigt", "done"), "activating": ("startet", "starting"),
          "deactivating": ("hält an", "stopping"), "reloading": ("lädt neu", "reloading"), "start": ("startet", "starting"),
          "waiting": ("wartet", "waiting"), "auto-restart": ("startet neu", "restarting"), "unknown": ("?", "?")}
JOB_NAMES = {"check": ("Updates prüfen", "Checking for updates"), "install": ("Updates installieren", "Installing updates"),
             "auto": ("Automatische Updates einrichten", "Setting up automatic updates"), "docker": ("Docker einrichten", "Setting up Docker")}


def state(s: str | None) -> str:
    return L(*STATES[s]) if s in STATES else (s or "")


def job_name(job: str | None) -> str:
    if not job:
        return ""
    if job.startswith("role:"):
        _, rid, act = (job.split(":") + ["", ""])[:3]
        name = t(roles.BY_ID.get(rid, {}).get("name", rid))
        return L(f"{name} {'hinzufügen' if act == 'add' else 'entfernen'}", f"{'Adding' if act == 'add' else 'Removing'} {name}")
    return L(*JOB_NAMES[job]) if job in JOB_NAMES else job


def is_root() -> bool:
    return os.geteuid() == 0


def human_bytes(n: float | None) -> str:
    if n is None:
        return "–"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1000 or unit == "TB":
            s = f"{n:.0f}" if unit in ("B", "KB") else f"{n:.1f}"
            return motd.num(s) + f" {unit}"
        n /= 1000
    return ""


def ago(when: float | None) -> str:
    if not when:
        return L("noch nie", "never")
    s = max(0, int(time.time() - when))
    if s < 90:
        return L("gerade eben", "just now")
    if s < 5400:
        return L(f"vor {s // 60} Min.", f"{s // 60} min ago")
    if s < 86400 * 2:
        return L(f"vor {s // 3600} Std.", f"{s // 3600} h ago")
    return L(f"vor {s // 86400} Tagen", f"{s // 86400} days ago")


def apt_log(lines: int = 400) -> list[str]:
    """What apt wrote in the current or last job (the journal of host.py's unit)."""
    since = host._state().get("started")
    if not since:
        return []
    return host._run("journalctl", f"_SYSTEMD_UNIT={host.UNIT}.service", f"--since=@{int(since)}", "-n", str(lines),
                     "-o", "cat", "--no-pager", timeout=10).splitlines()


# ---------------------------------------------------------------- the commands

def _wait_for_apt() -> bool:
    """Follow apt's log until the job ends; whether it went well."""
    shown = 0
    while True:
        running = host.running()
        log = apt_log(2000)
        for line in log[shown:]:
            print(f"  {line}")
        shown = len(log)
        if not running:
            break
        time.sleep(1)
    last = host.updates().get("last") or {}
    return bool(last.get("ok", True))


def cmd_roles(_args) -> int:
    for r in roles.roles():
        mark = {"installed": "●", "absent": "○", "adding": "…", "removing": "…", "soon": "·"}[r["state"]]
        word = {"installed": L("da", "here") + (L(" (übernommen)", " (adopted)") if r.get("adopted") else ""), "absent": "–",
                "adding": t("wird hinzugefügt"), "removing": t("wird entfernt"), "soon": t("bald")}[r["state"]]
        print(f"{mark} {r['id']:<12} {t(r['name']):<16} {word}")
    return 0


def cmd_role(args) -> int:
    try:
        r = roles._role(args.id)
    except roles.RoleError as e:
        print(t(str(e)), file=sys.stderr)
        return 2
    if not is_root():
        print(L("Rollen ändern braucht Root-Rechte: sudo akari role …", "Changing roles needs root: sudo akari role …"), file=sys.stderr)
        return 1
    if not args.yes:
        what = L("apt installiert", "apt installs") + f": {', '.join(r['packages'])}." if args.action == "add" else t(r.get("remove_note", "Die Pakete der Rolle werden entfernt. Daten bleiben."))
        name = t(r["name"])
        q = L(f"{name} {'hinzufügen' if args.action == 'add' else 'entfernen'}? {what} [j/N] ",
              f"{'Add' if args.action == 'add' else 'Remove'} {name}? {what} [y/N] ")
        if input(q).strip().lower() not in ("j", "ja", "y", "yes"):
            print(L("Nichts geändert.", "Nothing changed."))
            return 1
    try:
        roles.change(args.id, args.action)
    except (roles.RoleError, host.HostError) as e:
        print(t(str(e)), file=sys.stderr)
        return 1
    ok = _wait_for_apt()
    print(L("Fertig.", "Done.") if ok else L("Das hat nicht geklappt. Das Protokoll steht oben.", "That did not work. apt's log is above."))
    return 0 if ok else 1


def status_json() -> dict:
    """What the fleet's leader shows of this machine (fleet.status)."""
    s = host.summary()
    rs = roles.roles()
    return {"version": config.installed_version(), "base": config.base(), "hostname": os.uname().nodename,
            "load": s.get("load"), "cores": s.get("cores"), "mem": s.get("mem"), "disk": s.get("disk"), "uptime": s.get("uptime"),
            "updates": s.get("updates"), "failed": s.get("failed") or [], "running": host.running(),
            "roles": [{"id": r["id"], "name": r["name"], "ok": all(x["active"] == "active" for x in r.get("services", []))}
                      for r in rs if r["state"] == "installed"]}


def cmd_status(args) -> int:
    if getattr(args, "json", False):
        import json
        print(json.dumps(status_json()))
        return 0
    print("\n".join(motd.lines()))
    here = [t(r["name"]) for r in roles.roles() if r["state"] == "installed"]
    print(f"  {t('Rollen'):<14} {', '.join(here) if here else L('keine', 'none')}\n")
    return 0


# ---------------------------------------------------------------- the manager

class Data:
    """What the screen shows, fetched in threads; each value with when it came."""

    def __init__(self):
        self.lock = threading.Lock()
        self.values: dict[str, object] = {}
        self.errors: dict[str, str] = {}
        self.stamps: dict[str, float] = {}
        self.busy: set[str] = set()

    def get(self, key, default=None):
        with self.lock:
            return self.values.get(key, default)

    def error(self, key):
        with self.lock:
            return self.errors.get(key)

    def want(self, key: str, fn, every: float) -> None:
        with self.lock:
            if key in self.busy or time.time() - self.stamps.get(key, 0) < every:
                return
            self.busy.add(key)
        threading.Thread(target=self._fetch, args=(key, fn), daemon=True).start()

    def _fetch(self, key, fn):
        try:
            v, err = fn(), None
        except Exception as e:                      # noqa: BLE001  shown, not raised: the screen stays
            v, err = None, str(e) or e.__class__.__name__
        with self.lock:
            if err is None:
                self.values[key] = v
                self.errors.pop(key, None)
            else:
                self.errors[key] = err
            self.stamps[key] = time.time()
            self.busy.discard(key)

    def poke(self, *keys):
        with self.lock:
            for k in keys:
                self.stamps[k] = 0


class Reexec(Exception):
    """Leave curses and start again with sudo, on this page."""

    def __init__(self, page):
        self.page = page


def _summary() -> dict:
    s = host.summary()
    s["ip"] = motd.address()
    s["web"] = motd.AKARID.exists()
    s["uptime_text"] = motd.uptime()
    return s


def _system() -> dict:
    return {"hostname": os.uname().nodename, "clock": host.clock(), "keyboard": host.keyboard(), "network": host.network()}


def _apt() -> dict:
    u = host.updates()
    u["auto"] = host.auto_updates()
    return u


class Manager:
    def __init__(self, scr, page: str = "overview"):
        self.scr = scr
        self.page = page if page in dict(PAGES) else "overview"
        self.data = Data()
        self.sel = {p: 0 for p, _ in PAGES}
        self.top = {p: 0 for p, _ in PAGES}
        self.msg: tuple[str, str, float] | None = None      # text, kind (ok, warn, err), until
        self.modal: dict | None = None
        self.form: dict | None = None                       # a few fields to fill in: title, fields, which, ok, act
        self.view: dict | None = None                       # a log over the page: title, lines, top
        self.help = False
        self.filter = ""
        self.filtering = False
        self.root = is_root()
        self.hits: list[tuple[int, int, int, int, object]] = []
        self.utf = "utf" in (locale.getpreferredencoding(False) or "").lower()
        self.was_running = None

    # ---- colours and glyphs

    def colours(self):
        curses.start_color()
        with contextlib.suppress(curses.error):
            curses.use_default_colors()
        rich = curses.COLORS >= 256
        pick = lambda c256, c8: c256 if rich else c8        # noqa: E731
        pairs = {
            "acc": (pick(141, curses.COLOR_MAGENTA), -1), "dim": (pick(245, curses.COLOR_WHITE), -1),
            "ok": (pick(114, curses.COLOR_GREEN), -1), "warn": (pick(221, curses.COLOR_YELLOW), -1),
            "err": (pick(203, curses.COLOR_RED), -1), "sel": (-1, pick(236, curses.COLOR_BLACK)),
            "nav": (pick(234, curses.COLOR_BLACK), pick(141, curses.COLOR_MAGENTA)),
            "line": (pick(238, curses.COLOR_WHITE), -1), "box": (-1, pick(235, curses.COLOR_BLACK)),
            "btn": (pick(234, curses.COLOR_BLACK), pick(141, curses.COLOR_MAGENTA)),
            "btnerr": (pick(234, curses.COLOR_BLACK), pick(203, curses.COLOR_RED)),
            "seldim": (pick(245, curses.COLOR_WHITE), pick(236, curses.COLOR_BLACK)),
        }
        sel_bg, box_bg = pairs["sel"][1], pairs["box"][1]
        for name in ("acc", "dim", "ok", "warn", "err", "line"):
            pairs[f"s_{name}"] = (pairs[name][0], sel_bg)
            pairs[f"b_{name}"] = (pairs[name][0], box_bg)
        self.c = {}
        for i, (name, (fg, bg)) in enumerate(pairs.items(), start=1):
            try:
                curses.init_pair(i, fg, bg)
            except curses.error:
                curses.init_pair(i, curses.COLOR_WHITE, curses.COLOR_BLACK)
            self.c[name] = curses.color_pair(i)
        if not rich:                                        # eight colours: the dim grey is plain, the line too
            self.c["dim"] = curses.color_pair(list(pairs).index("dim") + 1) | curses.A_DIM
            for k in [k for k in self.c if k.startswith("s_")] + ["sel", "seldim"]:
                self.c[k] = curses.A_REVERSE

    def on(self, name: str, sel: bool):
        return self.c.get(f"s_{name}", self.c[name]) if sel else self.c[name]

    def cut(self, text: str, w: int) -> str:
        if w <= 0:
            return ""
        text = t(text)
        return text if len(text) <= w else text[: max(0, w - 1)].rstrip() + self.g("…", "~")

    def g(self, utf: str, ascii_: str) -> str:
        return utf if self.utf else ascii_

    # ---- drawing helpers

    def put(self, y, x, s, attr=0, w=None):
        H, W = self.scr.getmaxyx()
        if y < 0 or y >= H or x >= W or x < 0:
            return 0
        room = W - x - (1 if y == H - 1 else 0)
        if w is not None:
            room = min(room, w)
        if room <= 0:
            return 0
        s = t(s)[:room]
        with contextlib.suppress(curses.error):
            self.scr.addstr(y, x, s, attr)
        return len(s)

    def fill(self, y, x, w, attr):
        self.put(y, x, " " * max(0, w), attr)

    def hint(self, y, x, keys, w):
        for key, label in keys:
            label = t(label)
            if x + len(key) + len(label) + 3 > w:
                break
            x0 = x
            x += self.put(y, x, key, self.c["acc"] | curses.A_BOLD)
            x += self.put(y, x, f" {label}   ", self.c["dim"])
            self.hits.append((y, x0, y, x - 2, ("key", key)))        # a hint is a button too
        return x

    def bar(self, y, x, frac, w):
        frac = max(0.0, min(1.0, frac or 0))
        kind = "ok" if frac < .75 else "warn" if frac < .9 else "err"
        full = round(frac * w)
        self.put(y, x, self.g("━", "=") * full, self.c[kind])
        self.put(y, x + full, self.g("━", "-") * (w - full), self.c["line"])

    def dot(self, state, sel=False):
        kind = {"active": "ok", "failed": "err", "inactive": "line"}.get(state, "warn")
        return self.g("●", "*"), self.on(kind, sel)

    def section(self, y, x, label, w):
        self.put(y, x, t(label).upper(), self.c["dim"] | curses.A_BOLD, w)

    def say(self, text, kind="ok", secs=5):
        self.msg = (t(text), kind, time.time() + secs)

    # ---- data

    def refresh(self):
        fast = bool(self.data.get("running"))
        self.data.want("sum", _summary, 3)
        self.data.want("roles", roles.roles, 2 if fast else 8)
        self.data.want("running", host.running, 1 if fast else 3)
        if self.page == "updates" or fast or self.data.get("apt") is None:
            self.data.want("apt", _apt, 1.5 if fast else 30)
        if self.page == "services":
            self.data.want("units", services.units, 8)
        if self.page == "accounts":
            self.data.want("accounts", accounts.all, 8)
        if self.page == "system":
            self.data.want("sys", _system, 8)
        now = self.data.get("running")
        if self.was_running and not now:                   # a job has just ended: everything again
            self.data.poke("apt", "roles", "sum", "units")
            last = (_safe(host.updates) or {}).get("last") or {}
            self.say(f"{job_name(self.was_running)}: " + L("fertig.", "done.") if last.get("ok", True) else
                     f"{job_name(self.was_running)}: " + L("hat nicht geklappt. Das Protokoll steht unter Updates.", "did not work. apt's log is under Updates."),
                     "ok" if last.get("ok", True) else "err", 8)
        self.was_running = now

    # ---- the frame

    def draw(self):
        self.scr.erase()
        self.hits = []
        H, W = self.scr.getmaxyx()
        if W < 64 or H < 18:
            self.put(0, 0, "Das Fenster ist zu klein für den Manager (mindestens 64 × 18).", self.c["warn"])
            self.put(1, 0, "q beendet.", self.c["dim"])
            return
        s = self.data.get("sum") or {}
        # head: the mark, the name, the version and the machine; right the address and the time
        x = self.put(0, 1, self.g(" ▄█▀ ", " /// "), self.c["acc"] | curses.A_BOLD) + 1
        x += self.put(0, x, "Akari OS", curses.A_BOLD)
        x += self.put(0, x, f" {config.installed_version()}", self.c["dim"])
        x += self.put(0, x, "  ·  ", self.c["line"])
        self.put(0, x, config.HOSTNAME if hasattr(config, "HOSTNAME") else os.uname().nodename, curses.A_BOLD)
        where = (f"https://{s['ip']}/" if s.get("web", True) else s["ip"]) if s.get("ip") else L("kein Netz", "no network")
        right = f"{where}   {time.strftime('%H:%M')} "
        self.put(0, W - len(right) - 1, right, self.c["dim"])
        self.put(1, 0, self.g("─", "-") * W, self.c["line"])
        # the pages
        for i, (pid, label) in enumerate(PAGES):
            y = 3 + i * 2
            on = pid == self.page
            if on:
                self.fill(y, 2, NAV_W - 2, self.c["nav"])
            self.put(y, 3, f"{i + 1}", (self.c["nav"] if on else self.c["acc"]) | curses.A_BOLD)
            self.put(y, 6, label, (self.c["nav"] | curses.A_BOLD) if on else 0)
            if pid == "services" and s.get("failed"):
                self.put(y, NAV_W - 3, str(len(s["failed"])), self.c["nav"] if on else self.c["err"])
            if pid == "updates" and s.get("updates"):
                self.put(y, NAV_W - 3, str(s["updates"]), self.c["nav"] if on else self.c["warn"])
            self.hits.append((y, 2, y, NAV_W, ("page", pid)))
        running = self.data.get("running")
        if running:
            spin = SPIN[int(time.time() * 8) % len(SPIN)] if self.utf else "*"
            self.put(3 + len(PAGES) * 2 + 1, 3, f"{spin} " + L("apt arbeitet", "apt is busy"), self.c["acc"])
            for i, line in enumerate(textwrap.wrap(job_name(running), NAV_W - 5)[:3]):
                self.put(3 + len(PAGES) * 2 + 2 + i, 5, line, self.c["dim"])
        for y in range(2, H - 2):
            self.put(y, NAV_W + 1, self.g("│", "|"), self.c["line"])
        # the page
        x0, y0 = NAV_W + 4, 3
        area = (y0, x0, H - 3 - y0, W - x0 - 2)
        getattr(self, f"page_{self.page}")(*area)
        # foot
        self.put(H - 2, 0, self.g("─", "-") * W, self.c["line"])
        if self.msg and self.msg[2] > time.time():
            self.put(H - 1, 2, self.msg[0], self.c[self.msg[1]] | curses.A_BOLD, W - 4)
        else:
            self.msg = None
            keys = [(f"1-{len(PAGES)}", "Bereich"), (self.g("↑↓", "j/k"), "wählen")] + self.page_keys() + [("?", "Hilfe"), ("q", "Ende")]
            self.hint(H - 1, 2, keys, W - 26)
        who = t("Verwalten" if self.root else "Nur lesen · sudo akari")
        self.put(H - 1, W - len(who) - 2, who, self.c["ok"] if self.root else self.c["warn"])
        if self.view:
            self.draw_view()
        if self.help:
            self.draw_help()
        if self.form:
            self.draw_form()
        if self.modal:
            self.draw_modal()

    def page_keys(self):
        return {
            "overview": [],
            "roles": [("⏎", "hinzufügen/entfernen")],
            "services": [("⏎", "Protokoll"), ("s/t/r", "Start/Stopp/Neu"), ("/", "suchen")],
            "updates": [("c", "prüfen"), ("i", "installieren"), ("a", "automatisch")],
            "accounts": [("n", "neu"), ("⏎", "Passwort ändern"), ("a", "verwalten"), ("s", "SSH-Passwort"), ("x", "löschen")],
            "system": [("⏎", "ändern")],
        }[self.page]

    # ---- Übersicht

    def page_overview(self, y, x, h, w):
        s = self.data.get("sum")
        if s is None:
            self.put(y, x, "Einen Moment …", self.c["dim"])
            return
        kw = 14
        self.section(y, x, "Dieser Rechner", w)
        y += 2
        if s.get("web", True):
            rows = [("Im Browser", f"https://{s['ip']}/" if s.get("ip") else "keine Netzwerkadresse", 0 if s.get("ip") else self.c["warn"])]
        else:
            rows = [("SSH", f"ssh {s['ip']}" if s.get("ip") else "keine Netzwerkadresse", 0 if s.get("ip") else self.c["warn"])]
        rows.append(("Läuft seit", s.get("uptime_text") or "–", 0))
        for k, v, a in rows:
            self.put(y, x, k, self.c["dim"])
            self.put(y, x + kw, v, a | curses.A_BOLD, w - kw)
            y += 1
        bw = max(10, min(32, w - kw - 30))
        cores = s.get("cores") or 1
        meters = []
        if s.get("load"):
            meters.append(("Last", s["load"][0] / cores, motd.num(f"{s['load'][0]:.2f}"), f"{cores} " + L('Kern' if cores == 1 else 'Kerne', 'core' if cores == 1 else 'cores')))
        if s.get("mem"):
            m = s["mem"]
            meters.append(("Speicher", m["used"] / m["total"], f"{round(m['used'] / m['total'] * 100)} %", f"{human_bytes(m['used'])} {L('von', 'of')} {human_bytes(m['total'])}"))
        if s.get("disk"):
            d = s["disk"]
            meters.append(("Platte", d["used"] / d["total"], f"{round(d['used'] / d['total'] * 100)} %", f"{human_bytes(d['used'])} {L('von', 'of')} {human_bytes(d['total'])}"))
        for k, frac, val, note in meters:
            self.put(y, x, k, self.c["dim"])
            self.put(y, x + kw, f"{val:>6}", curses.A_BOLD)
            self.bar(y, x + kw + 8, frac, bw)
            self.put(y, x + kw + 10 + bw, note, self.c["dim"], w - kw - 10 - bw)
            y += 1
        y += 1
        self.section(y, x, "Rollen", w)
        y += 2
        rs = self.data.get("roles") or []
        here = [r for r in rs if r["state"] in ("installed", "removing", "adding")]
        if not here:
            nx = x + self.put(y, x, "Noch keine. ", self.c["dim"])
            self.put(y, nx, "2", self.c["acc"] | curses.A_BOLD)
            self.put(y, nx + 2, "zeigt, was sich hinzufügen lässt.", self.c["dim"], w - (nx + 2 - x))
            y += 1
        for r in here[: max(1, h - (y - 3) - 6)]:
            g, a = self.dot("active" if r["state"] == "installed" else "activating")
            self.put(y, x, g, a)
            self.put(y, x + 2, r["name"], curses.A_BOLD, kw + 6)
            cx = x + kw + 8
            for sv in r.get("services", []):
                name = sv["name"].removesuffix(".service")
                if cx + len(name) + 3 > x + w:
                    break
                dg, da = self.dot(sv["active"])
                self.put(y, cx, dg, da)
                cx += 2 + self.put(y, cx + 2, name, self.c["dim"]) + 1
            y += 1
        y += 1
        self.section(y, x, "Zustand", w)
        y += 2
        n = s.get("updates")
        self.put(y, x, "Updates", self.c["dim"])
        if n:
            avail = f"{n} " + L("verfügbar", "available")
            self.put(y, x + kw, avail, self.c["warn"] | curses.A_BOLD)
            self.put(y, x + kw + len(avail) + 2, "4 zeigt sie", self.c["dim"])
        else:
            self.put(y, x + kw, "aktuell" if n == 0 else "noch nicht geprüft", self.c["ok"] if n == 0 else self.c["dim"])
        y += 1
        failed = s.get("failed") or []
        self.put(y, x, "Dienste", self.c["dim"])
        if failed:
            self.put(y, x + kw, f"{len(failed)} " + L("fehlgeschlagen", "failed") + ": " + ", ".join(f.removesuffix(".service") for f in failed), self.c["err"], w - kw)
        else:
            self.put(y, x + kw, "alle in Ordnung", self.c["ok"])

    # ---- Rollen

    def role_rows(self):
        rs = self.data.get("roles") or []
        groups = [("Auf diesem Rechner", [r for r in rs if r["state"] in ("installed", "removing")]),
                  ("Hinzufügen", [r for r in rs if r["state"] in ("absent", "adding")]),
                  ("Bald", [r for r in rs if r["state"] == "soon"])]
        return [(label, g) for label, g in groups if g]

    def roles_flat(self):
        return [r for _, g in self.role_rows() for r in g]

    def page_roles(self, y, x, h, w):
        if self.data.get("roles") is None:
            self.put(y, x, self.data.error("roles") or "Einen Moment …", self.c["err"] if self.data.error("roles") else self.c["dim"])
            return
        flat = self.roles_flat()
        self.sel["roles"] = max(0, min(self.sel["roles"], len(flat) - 1))
        cur = flat[self.sel["roles"]] if flat else None
        wide = w >= 96
        lw = min(54, w) if wide else w
        running = self.data.get("running") or ""
        log_h = 9 if running.startswith("role:") else 0
        yy, i = y, 0
        for label, group in self.role_rows():
            if yy >= y + h - log_h - 1:
                break
            self.section(yy, x, f"{t(label)} · {len(group)}", lw)
            yy += 1
            for r in group:
                if yy + 1 >= y + h - log_h:
                    break
                on = r is cur
                soon = r["state"] == "soon"
                if on:
                    self.fill(yy, x, lw, self.c["sel"])
                    self.fill(yy + 1, x, lw, self.c["sel"])
                    self.put(yy, x, self.g("▌", ">"), self.c["acc"] | curses.A_BOLD)
                    self.put(yy + 1, x, self.g("▌", " "), self.c["acc"])
                base = self.c["sel"] if on else 0
                mark, ma = {"installed": self.dot("active", on), "removing": self.dot("activating", on), "adding": self.dot("activating", on),
                            "absent": (self.g("○", "o"), self.on("dim", on)), "soon": (self.g("·", "."), self.on("dim", on))}[r["state"]]
                self.put(yy, x + 2, mark, ma)
                self.put(yy, x + 4, r["name"], self.on("dim", on) if soon else base | curses.A_BOLD, lw - 20)
                tag = t({"installed": "übernommen" if r.get("adopted") else "da", "absent": "", "soon": "bald",
                         "adding": "wird hinzugefügt", "removing": "wird entfernt"}[r["state"]])
                if tag:
                    ta = self.on("acc" if r["state"] in ("adding", "removing") else "dim", on)
                    self.put(yy, x + lw - len(tag) - 1, tag, ta)
                self.put(yy + 1, x + 4, self.cut(r["summary"], lw - 5), self.on("dim", on))
                self.hits.append((yy, x, yy + 1, x + lw, ("role", i)))
                yy += 3
                i += 1
            yy += 0
        if cur:
            if wide:
                self.role_detail(cur, y, x + lw + 3, h - log_h, w - lw - 3)
            elif yy < y + h - log_h - 4:
                self.role_detail(cur, yy, x, y + h - log_h - yy, w, brief=True)
        if log_h:
            self.log_box(y + h - log_h, x, log_h, w, f"{job_name(running)} · apt")

    def role_detail(self, r, y, x, h, w, brief=False):
        end = y + h
        if not brief:
            self.put(y, x, r["name"], curses.A_BOLD | self.c["acc"], w)
            y += 1
            for line in textwrap.wrap(t(r["summary"]), w)[:3]:
                self.put(y, x, line, self.c["dim"])
                y += 1
            y += 1
        if r["state"] == "soon":
            self.put(y, x, "Kommt noch.", self.c["dim"])
            return
        if r.get("services") and r["state"] == "installed" and y < end - 2:
            self.section(y, x, "Dienste", w)
            y += 1
            for sv in r["services"]:
                if y >= end - 1:
                    break
                g, a = self.dot(sv["active"])
                self.put(y, x, g, a)
                self.put(y, x + 2, sv["name"].removesuffix(".service"), 0, w - 16)
                self.put(y, x + w - 16, state(sv["active"]), self.c["dim"], 16)
                y += 1
            y += 1
        if r.get("ports") and y < end - 2:
            self.section(y, x, "Ports", w)
            y += 1
            self.put(y, x, "  ".join(r["ports"]), 0, w)
            y += 2
        if not brief and y < end - 2:
            self.section(y, x, "Pakete", w)
            y += 1
            for line in textwrap.wrap(", ".join(r["packages"]), w)[:2]:
                self.put(y, x, line, self.c["dim"])
                y += 1
            y += 1
        if r.get("adopted") and y < end - 2:
            for line in textwrap.wrap(t("Schon von Hand eingerichtet: als Rolle übernommen."), w)[:2]:
                self.put(y, x, line, self.c["dim"])
                y += 1
            y += 1
        if r.get("where") and r["state"] in ("installed", "absent") and y < end - 1:
            ax = self.put(y, x, L("Im Browser: ", "In the browser: "), self.c["dim"])
            self.put(y, x + ax, t(r["where"]), 0, w - ax)
            y += 2
        if y < end:
            act = ("⏎ " + t("Entfernen")) if r["state"] == "installed" else ("⏎ " + t("Hinzufügen")) if r["state"] == "absent" else ""
            if act:
                self.put(y, x, self.g(act, act.replace("⏎", "Enter:")), self.c["acc"] | curses.A_BOLD)

    def log_box(self, y, x, h, w, title):
        self.put(y, x, self.g("─", "-") * w, self.c["line"])
        self.put(y, x + 2, f" {title} ", self.c["acc"])
        lines = (self.data.get("apt") or {}).get("log") or []
        for i, line in enumerate(lines[-(h - 1):]):
            self.put(y + 1 + i, x, line, self.c["dim"], w)

    # ---- Dienste

    def units(self):
        us = self.data.get("units") or []
        f = self.filter.lower()
        return [u for u in us if f in u["name"].lower() or f in (u.get("description") or "").lower()] if f else us

    def page_services(self, y, x, h, w):
        if self.data.get("units") is None:
            self.put(y, x, self.data.error("units") or "Einen Moment …", self.c["dim"])
            return
        us = self.units()
        all_ = self.data.get("units") or []
        failed = sum(1 for u in all_ if u["active"] == "failed")
        running = sum(1 for u in all_ if u["active"] == "active")
        run_s = f"{running} " + L("laufen", "running")
        self.put(y, x, run_s, curses.A_BOLD)
        self.put(y, x + len(run_s) + 2, f"{failed} " + L("fehlgeschlagen", "failed"), self.c["err"] if failed else self.c["dim"])
        fl = f"/ {self.filter}" + ("_" if self.filtering else "") if (self.filter or self.filtering) else "/ " + t("suchen")
        self.hits.append((y, x + w - len(fl), y, x + w, ("key", "/")))
        self.put(y, x + w - len(fl), fl, self.c["acc"] if self.filtering else self.c["dim"])
        y += 2
        rows = h - 2
        sel = self.sel["services"] = max(0, min(self.sel["services"], len(us) - 1))
        top = self.top["services"]
        if sel < top:
            top = sel
        if sel >= top + rows:
            top = sel - rows + 1
        self.top["services"] = top
        nw = min(34, max(18, w // 3))
        for i, u in enumerate(us[top: top + rows]):
            yy, on = y + i, top + i == sel
            if on:
                self.fill(yy, x, w, self.c["sel"])
            g, a = self.dot(u["active"], on)
            self.put(yy, x + 1, g, a)
            self.put(yy, x + 3, self.cut(u["name"].removesuffix(".service"), nw), (self.c["sel"] | curses.A_BOLD) if on else 0)
            self.put(yy, x + 4 + nw, self.cut(u.get("description") or "", w - nw - 28), self.on("dim", on))
            st = state(u["sub"] or u["active"]) + (L(" · beim Start", " · at boot") if u.get("enabled") == "enabled" else "")
            self.put(yy, x + w - 22, st, self.on("dim", on), 22)
            self.hits.append((yy, x, yy, x + w, ("unit", top + i)))
        if not us:
            self.put(y, x, "Nichts gefunden.", self.c["dim"])

    # ---- Updates

    def page_updates(self, y, x, h, w):
        apt = self.data.get("apt")
        if apt is None:
            self.put(y, x, self.data.error("apt") or "apt wird gefragt …", self.c["dim"])
            return
        running = apt.get("running")
        last = apt.get("last") or {}
        if running:
            spin = SPIN[int(time.time() * 8) % len(SPIN)] if self.utf else "*"
            self.put(y, x, f"{spin} {job_name(running)} …", self.c["acc"] | curses.A_BOLD)
            self.put(y + 1, x, "Läuft auch weiter, wenn der Manager zu ist.", self.c["dim"])
        else:
            n = len(apt.get("packages") or [])
            self.put(y, x, f"{n} Update{'s' if n != 1 else ''} " + L("verfügbar", "available") if n else "Alles aktuell", (self.c["warn"] if n else self.c["ok"]) | curses.A_BOLD)
            self.put(y + 1, x, L("Zuletzt geprüft", "Last checked") + f" {ago(apt.get('checked'))}", self.c["dim"])
        auto = apt.get("auto") or {}
        at = L("automatisch", "automatic") + ": " + (L("an", "on") if auto.get("on") else L("aus", "off") if auto.get("installed") else L("nicht eingerichtet", "not set up"))
        self.put(y, x + w - len(at), at, self.c["ok"] if auto.get("on") else self.c["dim"])
        y += 3
        failed = last and not last.get("ok", True) and not running
        if failed:
            self.put(y, x, f"{job_name(last.get('job'))}: " + L("hat nicht geklappt", "did not work") + f" ({ago(last.get('at'))}).", self.c["err"] | curses.A_BOLD)
            y += 2
        log_h = 10 if (running or failed) else 0
        pk = [] if running else (apt.get("packages") or [])
        rows = h - (y - 3) - log_h - 1
        if pk:
            self.section(y, x, "Pakete", w)
            y += 1
            sel = self.sel["updates"] = max(0, min(self.sel["updates"], len(pk) - 1))
            top = self.top["updates"]
            top = min(top, sel)
            if sel >= top + rows - 1:
                top = sel - rows + 2
            self.top["updates"] = max(0, top)
            nw = min(36, w // 2)
            for i, p in enumerate(pk[self.top["updates"]: self.top["updates"] + rows - 1]):
                on = self.top["updates"] + i == sel
                if on:
                    self.fill(y + i, x, w, self.c["sel"])
                self.put(y + i, x + 1, p["name"], self.c["sel"] if on else 0, nw)
                self.hits.append((y + i, x, y + i, x + w, ("pkg", self.top["updates"] + i)))
                self.put(y + i, x + 2 + nw, p["from"], self.c["seldim"] if on else self.c["dim"], (w - nw) // 2 - 3)
                self.put(y + i, x + 2 + nw + (w - nw) // 2 - 2, self.g("→ ", "> ") + p["to"], self.on("ok", on), (w - nw) // 2)
        if log_h:
            self.log_box(3 + h - log_h, x, log_h, w, "apt")

    # ---- Konten

    def page_accounts(self, y, x, h, w):
        accs = self.data.get("accounts")
        if accs is None:
            self.put(y, x, self.data.error("accounts") or "Einen Moment …", self.c["dim"])
            return
        admins = sum(1 for a in accs if a.admin)
        self.put(y, x, f"{len(accs)} " + L("Konten", "accounts") + f"  ·  {admins} " + L("verwalten", "manage"), curses.A_BOLD)
        y += 2
        if not accs:
            self.put(y, x, "Noch keine Konten.", self.c["dim"])
            return
        sel = self.sel["accounts"] = max(0, min(self.sel["accounts"], len(accs) - 1))
        nw = min(20, max(10, w // 5))
        for i, a in enumerate(accs[: h - 2]):
            yy, on = y + i, i == sel
            if on:
                self.fill(yy, x, w, self.c["sel"])
                self.put(yy, x, self.g("▌", ">"), self.c["acc"] | curses.A_BOLD)
            self.put(yy, x + 2, a.name, (self.c["sel"] if on else 0) | curses.A_BOLD, nw)
            self.put(yy, x + 3 + nw, self.cut(a.fullname, w - nw - 40), self.on("dim", on))
            tags = [t("verwaltet")] if a.admin else []
            if a.ssh_password:
                tags.append(t("SSH-Passwort"))
            tag = "  ·  ".join(tags)
            self.put(yy, x + w - 34, tag, self.on("acc", on), 22)
            if a.created:
                self.put(yy, x + w - 10, time.strftime("%Y-%m-%d", time.localtime(a.created)), self.on("dim", on), 10)
            self.hits.append((yy, x, yy, x + w, ("acct", i)))

    def account(self):
        accs = self.data.get("accounts") or []
        return accs[self.sel["accounts"]] if accs else None

    def account_action(self, k):
        if k == "n":
            if not self.need_root():
                return
            return self.ask_form("Neues Konto", [("Name", "", "text"), ("Ganzer Name", "", "text"), ("Passwort", "", "secret"),
                                                 ("Noch einmal", "", "secret"), ("Darf verwalten", False, "toggle")], "Anlegen", self.make_account)
        a = self.account()
        if not a:
            return
        if not self.need_root():
            return
        if k in ("\n", "\r", curses.KEY_ENTER, "p"):
            return self.ask_form(L(f"Passwort für {a.name}", f"Password for {a.name}"), [("Passwort", "", "secret"), ("Noch einmal", "", "secret")],
                                 "Speichern", lambda v: self.set_password(a.name, v))
        if k == "a":
            go = lambda: self.background(L(f"{a.name} verwaltet jetzt.", f"{a.name} manages now.") if not a.admin else L(f"{a.name} verwaltet nicht mehr.", f"{a.name} does not manage any more."),  # noqa: E731
                                         lambda: accounts.update(a.name, admin=not a.admin), ("accounts",))
            return self.ask(L(f"{a.name} verwalten lassen?", f"Let {a.name} manage?") if not a.admin else L(f"{a.name} nicht mehr verwalten lassen?", f"Stop {a.name} managing?"),
                            L("Konten, die verwalten, dürfen sudo und alles in akari.", "Accounts that manage may use sudo and everything in akari."), "Speichern", go)
        if k == "s":
            from . import cli
            def flip():
                accounts.set_ssh_password(a.name, not a.ssh_password)
                cli._ssh_reload()
            return self.background(L(f"{a.name}: SSH mit Passwort ", f"{a.name}: SSH with a password ") + (L("aus.", "off.") if a.ssh_password else L("erlaubt.", "allowed.")), flip, ("accounts",))
        if k in ("x", curses.KEY_DC):
            if a.name == os.environ.get("SUDO_USER"):
                return self.say("Das eigene Konto löscht man hier nicht.", "warn")
            from . import cli
            return self.ask(L(f"Konto {a.name} löschen?", f"Delete account {a.name}?"),
                            L(f"Mit seinem Home ({a.home}). Das lässt sich nicht rückgängig machen.", f"With its home ({a.home}). This cannot be undone."),
                            "löschen", lambda: self.background(L(f"Konto {a.name} gelöscht.", f"Account {a.name} deleted."), lambda: cli.remove_account(a.name), ("accounts", "sum")), danger=True)

    def make_account(self, v):
        name, full, pw, again, admin = v
        if pw != again:
            return self.say("Die beiden Passwörter sind nicht gleich.", "err")
        self.background(L(f"Konto {name.strip().lower()} angelegt.", f"Account {name.strip().lower()} made."),
                        lambda: accounts.create(name, full, pw, bool(admin)), ("accounts",))

    def set_password(self, name, v):
        if v[0] != v[1]:
            return self.say("Die beiden Passwörter sind nicht gleich.", "err")
        self.background(L("Passwort geändert.", "Password changed."), lambda: accounts.update(name, password=v[0]))

    # ---- System

    def system_rows(self):
        d = self.data.get("sys") or {}
        c, k = d.get("clock") or {}, d.get("keyboard") or {}
        names = dict(host.LAYOUTS)
        return [("Rechnername", d.get("hostname") or "–", "name"), ("Zeitzone", c.get("timezone") or "–", "zone"),
                ("Zeit aus dem Netz", L("an", "on") if c.get("ntp") else L("aus", "off"), "ntp"),
                ("Tastatur", f"{names.get(k.get('layout'), k.get('layout') or '–')}", "keyboard"),
                ("Neu starten", "", "reboot"), ("Ausschalten", "", "poweroff")]

    def page_system(self, y, x, h, w):
        d = self.data.get("sys")
        if d is None:
            self.put(y, x, self.data.error("sys") or "Einen Moment …", self.c["dim"])
            return
        rows = self.system_rows()
        sel = self.sel["system"] = max(0, min(self.sel["system"], len(rows) - 1))
        kw = 24
        for i, (label, value, _) in enumerate(rows):
            yy, on = y + i + (1 if i >= 4 else 0), i == sel
            if on:
                self.fill(yy, x, min(w, 70), self.c["sel"])
                self.put(yy, x, self.g("▌", ">"), self.c["acc"] | curses.A_BOLD)
            self.put(yy, x + 2, label, (self.c["sel"] if on else 0) | (curses.A_BOLD if i < 4 else 0))
            self.put(yy, x + 2 + kw, value, self.on("dim", on), min(w, 70) - kw - 3)
            self.hits.append((yy, x, yy, x + min(w, 70), ("sysrow", i)))
        y += len(rows) + 2
        n = d.get("network") or {}
        self.section(y, x, "Netzwerk", w)
        y += 2
        for i in [i for i in n.get("interfaces") or [] if not i["name"].startswith("veth")][: max(0, h - (y - 3) - 3)]:
            g, a = self.dot("active" if i["up"] else "inactive")
            self.put(y, x, g, a)
            self.put(y, x + 2, i["name"], curses.A_BOLD, 14)
            self.put(y, x + 18, ", ".join(i["addresses"]) or "–", 0, w - 40)
            self.put(y, x + w - 18, i.get("mac") or "", self.c["dim"], 18)
            y += 1
        self.put(y + 1, x, t("Gateway"), self.c["dim"])
        self.put(y + 1, x + 10, n.get("gateway") or "–", 0)
        self.put(y + 1, x + 30, "DNS", self.c["dim"])
        self.put(y + 1, x + 35, ", ".join(n.get("dns") or []) or "–", 0, w - 35)

    def system_action(self):
        rows = self.system_rows()
        if not rows:
            return
        label, value, what = rows[self.sel["system"]]
        if not self.need_root():
            return
        d = self.data.get("sys") or {}
        if what == "name":
            return self.ask_form("Rechnername", [("Name", d.get("hostname") or "", "text")], "Umbenennen",
                                 lambda v: self.background(L("Umbenannt.", "Renamed."), lambda: host.set_hostname(v[0]), ("sys", "sum")))
        if what == "zone":
            return self.ask_form("Zeitzone", [("Zeitzone", value, "text")], "Speichern",
                                 lambda v: self.background(L("Zeitzone gesetzt.", "Time zone set."), lambda: host.set_clock(timezone=v[0].strip()), ("sys",)))
        if what == "ntp":
            on = (d.get("clock") or {}).get("ntp")
            return self.background(L("Zeit aus dem Netz ", "Time from the network ") + (L("aus.", "off.") if on else L("an.", "on.")),
                                   lambda: host.set_clock(ntp=not on), ("sys",))
        if what == "keyboard":
            codes = "  ".join(code for code, _ in host.LAYOUTS)
            return self.ask_form(L(f"Tastatur ({codes})", f"Keyboard ({codes})"), [("Tastatur", (d.get("keyboard") or {}).get("layout") or "", "text")], "Speichern",
                                 lambda v: self.background(L("Tastatur gesetzt.", "Keyboard set."), lambda: host.set_keyboard(v[0].strip()), ("sys",)))
        if what in ("reboot", "poweroff"):
            msg = "Der Rechner startet in zwei Sekunden neu." if what == "reboot" else "Der Rechner schaltet sich in zwei Sekunden aus."
            return self.ask(L(f"{t(label)}?", f"{t(label)}?"), L("Alle Sitzungen und Dienste enden.", "Every session and service ends."), label,
                            lambda: (host.power(what), self.say(msg, "warn", 10)), danger=True)

    # ---- overlays

    def ask_form(self, title, fields, ok, act):
        self.form = {"title": t(title), "fields": [[t(l), v, kind] for l, v, kind in fields], "i": 0, "ok": t(ok), "act": act}

    def draw_form(self):
        f = self.form
        y, x, h, w = self.box(len(f["fields"]) * 2 + 7, 70, f["title"])
        for i, (label, value, kind) in enumerate(f["fields"]):
            yy, on = y + 2 + i * 2, i == f["i"]
            self.put(yy, x + 3, label, self.c["b_dim"])
            if kind == "toggle":
                shown = self.g("☑ ", "[x] ") if value else self.g("☐ ", "[ ] ")
            else:
                shown = ("•" * len(value) if self.utf else "*" * len(value)) if kind == "secret" else value
                shown = shown[-(w - 26):] + ("_" if on else "")
            self.fill(yy, x + 20, w - 23, self.c["sel"] if on else self.c["box"])
            self.put(yy, x + 21, shown, (self.c["sel"] | curses.A_BOLD) if on else self.c["box"], w - 25)
            self.hits.append((yy, x, yy, x + w, ("field", i)))
        self.put(y + h - 3, x + 3, t("Tab: nächstes Feld · Leertaste: anhaken · Enter: los · Esc: abbrechen"), self.c["b_dim"], w - 6)
        ok = f"  {f['ok']}  "
        self.put(y + h - 2, x + w - len(ok) - 3, ok, self.c["btn"] | curses.A_BOLD)
        self.hits.append((y + h - 2, x + w - len(ok) - 3, y + h - 2, x + w - 3, ("formok", 0)))

    def form_key(self, k):
        f = self.form
        fld = f["fields"][f["i"]]
        last = f["i"] == len(f["fields"]) - 1
        if k == "\x1b":
            self.form = None
        elif k in ("\t", curses.KEY_DOWN):
            f["i"] = (f["i"] + 1) % len(f["fields"])
        elif k in (curses.KEY_BTAB, curses.KEY_UP):
            f["i"] = (f["i"] - 1) % len(f["fields"])
        elif k in ("\n", "\r", curses.KEY_ENTER):
            if last:
                self.form = None
                f["act"]([v for _, v, _ in f["fields"]])
            else:
                f["i"] += 1
        elif fld[2] == "toggle":
            if k == " ":
                fld[1] = not fld[1]
        elif k in (curses.KEY_BACKSPACE, "\x7f", "\b"):
            fld[1] = fld[1][:-1]
        elif isinstance(k, str) and k.isprintable():
            fld[1] += k
        return None

    def box(self, h, w, title, danger=False):
        H, W = self.scr.getmaxyx()
        w = min(w, W - 4)
        h = min(h, H - 2)
        y, x = (H - h) // 2, (W - w) // 2
        for i in range(h):
            self.fill(y + i, x, w, self.c["box"])
        self.put(y + 1, x + 3, title, self.c["b_err" if danger else "b_acc"] | curses.A_BOLD)
        return y + 1, x, h - 1, w

    def draw_modal(self):
        m = self.modal
        lines = []
        for para in m["text"].split("\n"):
            lines += textwrap.wrap(para, 54) or [""]
        y, x, h, w = self.box(len(lines) + 7, 62, m["title"], m.get("danger"))
        for i, line in enumerate(lines):
            self.put(y + 2 + i, x + 3, line, self.c["box"])
        by = y + h - 2
        ok_label = f"  {m['ok']}  "
        cancel = f"  {L('Abbrechen', 'Cancel')}  "
        ox = x + w - len(ok_label) - 3
        cx = ox - len(cancel) - 2
        focus = m.get("focus", "ok")
        self.put(by, cx, cancel, (self.c["sel"] | curses.A_BOLD) if focus == "cancel" else self.c["box"])
        self.put(by, ox, ok_label, (self.c["btnerr" if m.get("danger") else "btn"] | curses.A_BOLD) if focus == "ok" else self.c["box"] | curses.A_UNDERLINE)
        self.hits.append((by, cx, by, cx + len(cancel), ("modal", "cancel")))
        self.hits.append((by, ox, by, ox + len(ok_label), ("modal", "ok")))

    def draw_view(self):
        v = self.view
        H, W = self.scr.getmaxyx()
        y, x, h, w = 2, NAV_W + 2, H - 4, W - NAV_W - 3
        for i in range(h):
            self.fill(y + i, x, w, self.c["box"])
        self.put(y, x + 2, f" {v['title']} ", self.c["b_acc"] | curses.A_BOLD)
        self.put(y, x + w - 16, "Esc schließt", self.c["b_dim"])
        rows = h - 2
        lines = v["lines"]
        if v.get("stick", True):
            v["top"] = max(0, len(lines) - rows)
        for i, (line, kind) in enumerate(lines[v["top"]: v["top"] + rows]):
            self.put(y + 1 + i, x + 2, line, self.c[f"b_{kind}"] if kind else self.c["box"], w - 4)

    def draw_help(self):
        keys = [(f"1 – {len(PAGES)}", "Bereich wechseln (auch Tab, ← →)"), ("↑ ↓  j k", "wählen"), ("Bild ↑ ↓", "seitenweise"),
                ("⏎", "Rolle hinzufügen oder entfernen, Protokoll eines Dienstes"),
                ("s  t  r", "Dienst starten, stoppen, neu starten"), ("/", "Dienste durchsuchen, Esc leert"),
                ("c  i", "Updates prüfen, installieren"), ("a", "automatische Updates an oder aus"),
                ("n  ⏎  a  s  x", "Konto anlegen, Passwort, verwalten, SSH mit Passwort, löschen"),
                ("Maus", "Bereiche und Zeilen lassen sich anklicken"), ("q", "beenden")]
        y, x, h, w = self.box(len(keys) + 5, 72, "Tasten")
        for i, (k, d) in enumerate(keys):
            self.put(y + 2 + i, x + 3, k, self.c["b_acc"] | curses.A_BOLD)
            self.put(y + 2 + i, x + 16, d, self.c["box"], w - 19)
        self.put(y + h - 2, x + 3, "Ändern dürfen Konten, die verwalten: sudo akari." if not self.root else "Mit Root-Rechten: Änderungen gehen sofort an apt und systemd.", self.c["b_dim"], w - 6)

    # ---- actions

    def ask(self, title, text, ok, act, danger=False):
        self.modal = {"title": t(title), "text": t(text), "ok": t(ok), "act": act, "danger": danger, "focus": "cancel" if danger else "ok"}

    def need_root(self) -> bool:
        if self.root:
            return True
        page = self.page
        self.ask("Verwalten", "Ändern braucht Root-Rechte. Den Manager mit sudo neu starten? sudo fragt nach deinem Passwort.",
                 "Mit sudo", lambda: (_ for _ in ()).throw(Reexec(page)))
        return False

    def background(self, what, fn, keys=()):
        def run():
            try:
                fn()
                self.say(what)
            except Exception as e:                       # noqa: BLE001
                self.say(t(str(e)) or "Das hat nicht geklappt.", "err", 8)
            self.data.poke(*keys)
        threading.Thread(target=run, daemon=True).start()

    def role_action(self):
        flat = self.roles_flat()
        if not flat:
            return
        r = flat[self.sel["roles"]]
        if r["state"] == "soon":
            return self.say("Diese Rolle kommt noch.", "warn")
        if r["state"] in ("adding", "removing") or self.data.get("running"):
            return self.say("apt arbeitet gerade. Danach geht es weiter.", "warn")
        if not self.need_root():
            return
        if r["state"] == "absent":
            name = t(r["name"])
            self.ask(L(f"{name} hinzufügen?", f"Add {name}?"), L("apt installiert", "apt installs") + f": {', '.join(r['packages'])}.", "Hinzufügen",
                     lambda: self.start_role(r, "add"))
        else:
            name = t(r["name"])
            self.ask(L(f"{name} entfernen?", f"Remove {name}?"), r.get("remove_note") or "Die Pakete der Rolle werden entfernt. Daten bleiben.",
                     "Entfernen", lambda: self.start_role(r, "remove"), danger=True)

    def start_role(self, r, action):
        try:
            roles.change(r["id"], action)
        except (roles.RoleError, host.HostError) as e:
            return self.say(str(e), "err")
        self.say(f"{t(r['name'])}: " + L("apt läuft. Das Protokoll steht unten.", "apt is at work. Its log is below."), "ok")
        self.data.poke("running", "roles", "apt")

    def apt_job(self, job):
        if self.data.get("running"):
            return self.say("apt arbeitet gerade.", "warn")
        if not self.need_root():
            return
        def go():
            try:
                host.start(job)
            except host.HostError as e:
                return self.say(str(e), "err")
            self.data.poke("running", "apt")
        if job == "install":
            n = len((self.data.get("apt") or {}).get("packages") or [])
            self.ask("Updates installieren?", L(f"apt bringt {n} Paket{'e' if n != 1 else ''} auf den neuesten Stand. Dienste können dabei kurz neu starten.",
                                                f"apt brings {n} package{'s' if n != 1 else ''} up to date. Services may restart for a moment."),
                     "Installieren", go)
        else:
            go()

    def unit_action(self, action):
        us = self.units()
        if not us:
            return
        u = us[self.sel["services"]]
        if action in ("stop", "restart") and u.get("protected"):
            return self.say("Diesen Dienst braucht Akari selbst. Er lässt sich hier nicht anhalten.", "warn")
        if not self.need_root():
            return
        verb, done, en_verb, en_done = {"start": ("starten", "gestartet", "Start", "started"), "stop": ("stoppen", "gestoppt", "Stop", "stopped"),
                                         "restart": ("neu starten", "neu gestartet", "Restart", "restarted")}[action]
        name = u["name"].removesuffix(".service")
        go = lambda: self.background(L(f"{name}: {done}.", f"{name}: {en_done}."),  # noqa: E731
                                     lambda: services.act(u["name"], action), ("units", "sum", "roles"))
        if action == "start":
            go()
        else:
            self.ask(L(f"{name} {verb}?", f"{en_verb} {name}?"), u.get("description") or u["name"], L(verb.capitalize(), en_verb), go, danger=action == "stop")

    def open_log(self):
        us = self.units()
        if not us:
            return
        u = us[self.sel["services"]]
        self.view = {"title": f"{u['name'].removesuffix('.service')} · {t('Protokoll').capitalize()}", "lines": [(t("Einen Moment …"), "dim")], "top": 0, "stick": True}
        def load():
            try:
                es = services.log(u["name"], 500)
                fmt = L("%d.%m. %H:%M:%S", "%b %d %H:%M:%S")
                lines = [(f"{time.strftime(fmt, time.localtime(e['t']))}  {e['msg']}",
                          "err" if e["p"] <= 3 else "warn" if e["p"] == 4 else None) for e in es]
                if self.view:
                    self.view["lines"] = lines or [(L("Keine Einträge (oder keine Rechte, sie zu lesen: sudo akari).", "No entries (or no right to read them: sudo akari)."), "dim")]
            except Exception as e:                       # noqa: BLE001
                if self.view:
                    self.view["lines"] = [(str(e), "err")]
        threading.Thread(target=load, daemon=True).start()

    def toggle_auto(self):
        auto = (self.data.get("apt") or {}).get("auto") or {}
        if not self.need_root():
            return
        if not auto.get("installed"):
            return self.apt_job("auto")
        self.background(L("Automatische Updates ", "Automatic updates ") + (L("aus.", "off.") if auto.get("on") else L("an.", "on.")), lambda: host.set_auto_updates(not auto.get("on")), ("apt",))

    # ---- keys

    def move(self, d):
        n = {"roles": len(self.roles_flat()), "services": len(self.units()),
             "updates": len((self.data.get("apt") or {}).get("packages") or []),
             "accounts": len(self.data.get("accounts") or []), "system": len(self.system_rows())}.get(self.page, 0)
        if n:
            self.sel[self.page] = max(0, min(n - 1, self.sel[self.page] + d))

    def go(self, page):
        self.page = page
        self.filtering = False

    KEY_OF_HINT = {"⏎": "\n", "/": "/", "c": "c", "i": "i", "a": "a", "?": "?", "q": "q"}

    def click(self, my, mx, double=False):
        if self.help:
            self.help = False
            return None
        for y0, x0, y1, x1, what in reversed(self.hits):
            if y0 <= my <= y1 and x0 <= mx < x1:
                kind, val = what
                if kind == "modal":
                    return self.key("\n" if val == "ok" else "\x1b")
                if kind == "field" and self.form:
                    self.form["i"] = val
                    return None
                if kind == "formok" and self.form:
                    f, self.form = self.form, None
                    return f["act"]([v for _, v, _ in f["fields"]])
                if self.form:
                    return None
                if self.modal:
                    return None
                if kind == "page":
                    return self.go(val)
                if kind == "key":
                    return self.key(self.KEY_OF_HINT[val]) if val in self.KEY_OF_HINT else None
                if kind == "pkg":
                    self.sel["updates"] = val
                    return None
                if kind in ("acct", "sysrow"):
                    self.sel[self.page] = val
                    if double:
                        return self.key("\n")
                    return None
                if kind in ("role", "unit"):
                    self.sel[self.page] = val
                    if double:
                        return self.key("\n")
                return None
        return None

    def key(self, k):
        if k == curses.KEY_RESIZE:
            return None
        if k == curses.KEY_MOUSE:
            with contextlib.suppress(curses.error):
                _, mx, my, _, b = curses.getmouse()
                if b & (curses.BUTTON1_CLICKED | curses.BUTTON1_PRESSED | curses.BUTTON1_DOUBLE_CLICKED):
                    return self.click(my, mx, bool(b & curses.BUTTON1_DOUBLE_CLICKED))
                if b & curses.BUTTON4_PRESSED:
                    return self.key(curses.KEY_UP)
                if b & getattr(curses, "BUTTON5_PRESSED", 0x200000):
                    return self.key(curses.KEY_DOWN)
            return None
        if self.form and not self.modal:
            return self.form_key(k)
        if self.modal:
            m = self.modal
            if k in ("\x1b", "n", "N", "q"):
                self.modal = None
            elif k in ("\t", curses.KEY_LEFT, curses.KEY_RIGHT, "h", "l", curses.KEY_BTAB):
                m["focus"] = "cancel" if m["focus"] == "ok" else "ok"
            elif k in ("\n", "\r", curses.KEY_ENTER, " ", "j", "J", "y", "Y"):
                self.modal = None
                if m["focus"] == "ok" or k in ("j", "J", "y", "Y"):
                    m["act"]()
            return None
        if self.help:
            self.help = False
            return None
        if self.view:
            v = self.view
            H, _ = self.scr.getmaxyx()
            rows = H - 6
            step = {curses.KEY_UP: -1, "k": -1, curses.KEY_DOWN: 1, "j": 1, curses.KEY_PPAGE: -rows, curses.KEY_NPAGE: rows,
                    curses.KEY_HOME: -10**6, "g": -10**6, curses.KEY_END: 10**6, "G": 10**6}.get(k)
            if step:
                v["top"] = max(0, min(max(0, len(v["lines"]) - rows), v["top"] + step))
                v["stick"] = v["top"] >= len(v["lines"]) - rows
            elif k in ("\x1b", "q", "\n", curses.KEY_BACKSPACE, "\x7f"):
                self.view = None
            return None
        if self.filtering:
            if k in ("\n", "\r", curses.KEY_ENTER, curses.KEY_DOWN):
                self.filtering = False
            elif k == "\x1b":
                self.filtering, self.filter = False, ""
            elif k in (curses.KEY_BACKSPACE, "\x7f", "\b"):
                self.filter = self.filter[:-1]
            elif isinstance(k, str) and k.isprintable():
                self.filter += k
                self.sel["services"] = 0
            return None
        if k in ("q", "Q"):
            return False
        if isinstance(k, str) and k.isdigit() and 1 <= int(k) <= len(PAGES):
            return self.go(PAGES[int(k) - 1][0])
        ids = [p for p, _ in PAGES]
        if k in ("\t", curses.KEY_RIGHT):
            return self.go(ids[(ids.index(self.page) + 1) % len(ids)])
        if k in (curses.KEY_BTAB, curses.KEY_LEFT):
            return self.go(ids[(ids.index(self.page) - 1) % len(ids)])
        if k in (curses.KEY_UP, "k"):
            return self.move(-1)
        if k in (curses.KEY_DOWN, "j"):
            return self.move(1)
        if k == curses.KEY_PPAGE:
            return self.move(-10)
        if k == curses.KEY_NPAGE:
            return self.move(10)
        if k == "?":
            self.help = True
            return None
        if k in ("\x0c",):                                  # Ctrl+L: everything again
            self.data.poke("sum", "roles", "apt", "units", "running")
            self.scr.clear()
            return None
        if self.page == "roles" and k in ("\n", "\r", curses.KEY_ENTER, " "):
            return self.role_action()
        if self.page == "accounts" and k in ("n", "a", "s", "x", "p", "\n", "\r", curses.KEY_ENTER, curses.KEY_DC):
            return self.account_action(k)
        if self.page == "system" and k in ("\n", "\r", curses.KEY_ENTER, " "):
            return self.system_action()
        if self.page == "services":
            if k == "/":
                self.filtering = True
            elif k == "\x1b":
                self.filter = ""
            elif k in ("\n", "\r", curses.KEY_ENTER):
                self.open_log()
            elif k in ("s", "t", "r"):
                self.unit_action({"s": "start", "t": "stop", "r": "restart"}[k])
            return None
        if self.page == "updates":
            if k == "c":
                self.apt_job("check")
            elif k == "i":
                self.apt_job("install")
            elif k == "a":
                self.toggle_auto()
            elif k == "l":
                self.view = {"title": f"apt · {t('Protokoll').capitalize()}", "lines": [(line, None) for line in apt_log()] or [(t("Noch nichts."), "dim")], "top": 0, "stick": True}
        return None

    # ---- the loop

    def run(self):
        with contextlib.suppress(curses.error):
            curses.curs_set(0)
        self.colours()
        self.scr.keypad(True)
        self.scr.timeout(200)
        curses.mousemask(curses.ALL_MOUSE_EVENTS)        # clicks and the wheel, not every move
        curses.mouseinterval(250)
        # xterm's terminfo reads the mouse in SGR form (kmous=\E[<) but ncurses only asks for X10's (?1000);
        # kmscon then answers in X10 and no click arrives. Ask for SGR as well, and leave it off again.
        sys.stdout.write("\x1b[?1000h\x1b[?1006h")
        sys.stdout.flush()
        try:
            self.loop()
        finally:
            sys.stdout.write("\x1b[?1006l\x1b[?1000l")
            sys.stdout.flush()

    def loop(self):
        if not self.root:
            self.say("Nur lesen. Zum Ändern: sudo akari (oder einfach eine Änderung wählen).", "warn", 6)
        while True:
            self.refresh()
            self.draw()
            self.scr.refresh()
            try:
                k = self.scr.get_wch()
            except curses.error:
                continue
            except KeyboardInterrupt:
                return
            if self.key(k) is False:
                return


def _safe(fn):
    with contextlib.suppress(Exception):
        return fn()
    return None


def _known_terminal() -> bool:
    """Newer terminals (Ghostty, Kitty, Alacritty …) name themselves over SSH with a TERM this
    machine has no description of, and curses ends on that. They all understand xterm.
    initscr goes by $TERM, so what is found is left there."""
    for name in (os.environ.get("TERM"), "xterm-256color", "xterm", "linux"):
        if not name:
            continue
        try:
            curses.setupterm(term=name, fd=sys.__stdout__.fileno())
        except curses.error:
            continue
        # no colours (vt220 on a serial console): the emulator behind it knows them all the same
        os.environ["TERM"] = name if curses.tigetnum("colors") >= 8 else "xterm-256color"
        return True
    return False


def run_manager(page: str = "overview") -> int:
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print(L("Der Manager braucht ein Terminal. Ohne: akari roles, akari status.", "The manager needs a terminal. Without one: akari roles, akari status."), file=sys.stderr)
        return 2
    locale.setlocale(locale.LC_ALL, "")
    os.environ.setdefault("ESCDELAY", "25")
    if not _known_terminal():
        print(L("Dieses Terminal ist hier unbekannt. Es hilft: sudo apt install ncurses-base", "This terminal is not known here. This helps: sudo apt install ncurses-base"), file=sys.stderr)
        return 2
    try:
        curses.wrapper(lambda scr: Manager(scr, page).run())
    except Reexec as r:
        exe = shutil.which("akari") or "/usr/bin/akari"
        os.execvp("sudo", ["sudo", exe, "--page", r.page])
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="akari", description=L("Der Server-Manager von Akari OS, in der Konsole. Ohne Befehl: der Manager im Vollbild.",
                                                            "Akari OS's Server-Manager, at the console. Without a command: the manager, full screen."))
    p.add_argument("--version", action="version", version=f"{config.os_name()} · {config.base()}")
    p.add_argument("--page", choices=[pid for pid, _ in PAGES], default="overview", help=argparse.SUPPRESS)
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("roles", help=L("die Rollen und ob sie da sind", "the roles and whether each is here"))
    r = sub.add_parser("role", help=L("eine Rolle hinzufügen oder entfernen", "add or remove a role"))
    r.add_argument("action", choices=["add", "remove"])
    r.add_argument("id")
    r.add_argument("-y", "--yes", action="store_true", help=L("nicht nachfragen", "do not ask"))
    st = sub.add_parser("status", help=L("der Rechner auf einen Blick", "the machine at a glance"))
    st.add_argument("--json", action="store_true", help=L("für die Flotte", "for the fleet"))
    from . import cli
    more = cli.register(sub)
    args = p.parse_args(argv)
    if args.cmd in more:
        return more[args.cmd](args)
    if args.cmd == "roles":
        return cmd_roles(args)
    if args.cmd == "role":
        return cmd_role(args)
    if args.cmd == "status":
        return cmd_status(args)
    return run_manager(args.page)


if __name__ == "__main__":
    sys.exit(main())
