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

from . import config, host, motd, roles, services

PAGES = [("overview", "Übersicht"), ("roles", "Rollen"), ("services", "Dienste"), ("updates", "Updates")]
NAV_W = 18
SPIN = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
STATES = {"active": "läuft", "running": "läuft", "inactive": "aus", "dead": "aus", "failed": "fehlgeschlagen",
          "exited": "erledigt", "activating": "startet", "deactivating": "hält an", "reloading": "lädt neu",
          "start": "startet", "waiting": "wartet", "auto-restart": "startet neu", "unknown": "?"}
JOB_NAMES = {"check": "Updates prüfen", "install": "Updates installieren", "auto": "Automatische Updates einrichten",
             "docker": "Docker einrichten"}


def job_name(job: str | None) -> str:
    if not job:
        return ""
    if job.startswith("role:"):
        _, rid, act = (job.split(":") + ["", ""])[:3]
        name = roles.BY_ID.get(rid, {}).get("name", rid)
        return f"{name} {'hinzufügen' if act == 'add' else 'entfernen'}"
    return JOB_NAMES.get(job, job)


def is_root() -> bool:
    return os.geteuid() == 0


def human_bytes(n: float | None) -> str:
    if n is None:
        return "–"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1000 or unit == "TB":
            s = f"{n:.0f}" if unit in ("B", "KB") else f"{n:.1f}"
            return s.replace(".", ",") + f" {unit}"
        n /= 1000
    return ""


def ago(t: float | None) -> str:
    if not t:
        return "noch nie"
    s = max(0, int(time.time() - t))
    if s < 90:
        return "gerade eben"
    if s < 5400:
        return f"vor {s // 60} Min."
    if s < 86400 * 2:
        return f"vor {s // 3600} Std."
    return f"vor {s // 86400} Tagen"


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
        state = {"installed": "da" + (" (übernommen)" if r.get("adopted") else ""), "absent": "–",
                 "adding": "wird hinzugefügt", "removing": "wird entfernt", "soon": "bald"}[r["state"]]
        print(f"{mark} {r['id']:<12} {r['name']:<16} {state}")
    return 0


def cmd_role(args) -> int:
    try:
        r = roles._role(args.id)
    except roles.RoleError as e:
        print(e, file=sys.stderr)
        return 2
    if not is_root():
        print("Rollen ändern braucht Root-Rechte: sudo akari role …", file=sys.stderr)
        return 1
    if not args.yes:
        what = f"apt installiert: {', '.join(r['packages'])}." if args.action == "add" else r.get("remove_note", "Daten bleiben.")
        q = f"{r['name']} {'hinzufügen' if args.action == 'add' else 'entfernen'}? {what} [j/N] "
        if input(q).strip().lower() not in ("j", "ja", "y", "yes"):
            print("Nichts geändert.")
            return 1
    try:
        roles.change(args.id, args.action)
    except (roles.RoleError, host.HostError) as e:
        print(e, file=sys.stderr)
        return 1
    ok = _wait_for_apt()
    print("Fertig." if ok else "Das hat nicht geklappt. Das Protokoll steht oben.")
    return 0 if ok else 1


def cmd_status(_args) -> int:
    print("\n".join(motd.lines()))
    here = [r["name"] for r in roles.roles() if r["state"] == "installed"]
    print(f"  Rollen      {', '.join(here) if here else 'keine'}\n")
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
    s["uptime_text"] = motd.uptime()
    return s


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
        s = s[:room]
        with contextlib.suppress(curses.error):
            self.scr.addstr(y, x, s, attr)
        return len(s)

    def fill(self, y, x, w, attr):
        self.put(y, x, " " * max(0, w), attr)

    def hint(self, y, x, keys, w):
        for key, label in keys:
            if x + len(key) + len(label) + 3 > w:
                break
            x += self.put(y, x, key, self.c["acc"] | curses.A_BOLD)
            x += self.put(y, x, f" {label}   ", self.c["dim"])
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
        self.put(y, x, label.upper(), self.c["dim"] | curses.A_BOLD, w)

    def say(self, text, kind="ok", secs=5):
        self.msg = (text, kind, time.time() + secs)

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
        now = self.data.get("running")
        if self.was_running and not now:                   # a job has just ended: everything again
            self.data.poke("apt", "roles", "sum", "units")
            last = (_safe(host.updates) or {}).get("last") or {}
            self.say(f"{job_name(self.was_running)}: fertig." if last.get("ok", True) else
                     f"{job_name(self.was_running)}: hat nicht geklappt. Das Protokoll steht unter Updates.",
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
        x += self.put(0, x, f" {config.VERSION}", self.c["dim"])
        x += self.put(0, x, "  ·  ", self.c["line"])
        self.put(0, x, config.HOSTNAME if hasattr(config, "HOSTNAME") else os.uname().nodename, curses.A_BOLD)
        right = f"{('https://' + s['ip'] + '/') if s.get('ip') else 'kein Netz'}   {time.strftime('%H:%M')} "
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
            self.put(3 + len(PAGES) * 2 + 1, 3, f"{spin} apt arbeitet", self.c["acc"])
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
            keys = [("1-4", "Bereich"), (self.g("↑↓", "j/k"), "wählen")] + self.page_keys() + [("?", "Hilfe"), ("q", "Ende")]
            self.hint(H - 1, 2, keys, W - 26)
        who = "Verwalten" if self.root else "Nur lesen · sudo akari"
        self.put(H - 1, W - len(who) - 2, who, self.c["ok"] if self.root else self.c["warn"])
        if self.view:
            self.draw_view()
        if self.help:
            self.draw_help()
        if self.modal:
            self.draw_modal()

    def page_keys(self):
        return {
            "overview": [],
            "roles": [("⏎", "hinzufügen/entfernen")],
            "services": [("⏎", "Protokoll"), ("s/t/r", "Start/Stopp/Neu"), ("/", "suchen")],
            "updates": [("c", "prüfen"), ("i", "installieren"), ("a", "automatisch")],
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
        rows = [("Im Browser", f"https://{s['ip']}/" if s.get("ip") else "keine Netzwerkadresse", 0 if s.get("ip") else self.c["warn"])]
        rows.append(("Läuft seit", s.get("uptime_text") or "–", 0))
        for k, v, a in rows:
            self.put(y, x, k, self.c["dim"])
            self.put(y, x + kw, v, a | curses.A_BOLD, w - kw)
            y += 1
        bw = max(10, min(32, w - kw - 30))
        cores = s.get("cores") or 1
        meters = []
        if s.get("load"):
            meters.append(("Last", s["load"][0] / cores, f"{s['load'][0]:.2f}".replace(".", ","), f"{cores} {'Kern' if cores == 1 else 'Kerne'}"))
        if s.get("mem"):
            m = s["mem"]
            meters.append(("Speicher", m["used"] / m["total"], f"{round(m['used'] / m['total'] * 100)} %", f"{human_bytes(m['used'])} von {human_bytes(m['total'])}"))
        if s.get("disk"):
            d = s["disk"]
            meters.append(("Platte", d["used"] / d["total"], f"{round(d['used'] / d['total'] * 100)} %", f"{human_bytes(d['used'])} von {human_bytes(d['total'])}"))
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
            self.put(y, x, "Noch keine. ", self.c["dim"])
            self.put(y, x + 12, "2", self.c["acc"] | curses.A_BOLD)
            self.put(y, x + 14, "zeigt, was sich hinzufügen lässt.", self.c["dim"], w - 14)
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
            self.put(y, x + kw, f"{n} verfügbar", self.c["warn"] | curses.A_BOLD)
            self.put(y, x + kw + len(f"{n} verfügbar") + 2, "4 zeigt sie", self.c["dim"])
        else:
            self.put(y, x + kw, "aktuell" if n == 0 else "noch nicht geprüft", self.c["ok"] if n == 0 else self.c["dim"])
        y += 1
        failed = s.get("failed") or []
        self.put(y, x, "Dienste", self.c["dim"])
        if failed:
            self.put(y, x + kw, f"{len(failed)} fehlgeschlagen: " + ", ".join(f.removesuffix(".service") for f in failed), self.c["err"], w - kw)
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
            self.section(yy, x, f"{label} · {len(group)}", lw)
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
                tag = {"installed": "übernommen" if r.get("adopted") else "da", "absent": "", "soon": "bald",
                       "adding": "wird hinzugefügt", "removing": "wird entfernt"}[r["state"]]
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
            for line in textwrap.wrap(r["summary"], w)[:3]:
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
                self.put(y, x + w - 16, STATES.get(sv["active"], sv["active"]), self.c["dim"], 16)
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
            for line in textwrap.wrap("Schon von Hand eingerichtet: als Rolle übernommen.", w)[:2]:
                self.put(y, x, line, self.c["dim"])
                y += 1
            y += 1
        if r.get("app") and r["state"] == "installed" and y < end - 1:
            self.put(y, x, "Im Browser: ", self.c["dim"])
            self.put(y, x + 12, f"App {r['app'].capitalize()}", 0, w - 12)
            y += 2
        if y < end:
            act = "⏎ Entfernen" if r["state"] == "installed" else "⏎ Hinzufügen" if r["state"] == "absent" else ""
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
        self.put(y, x, f"{running} laufen", curses.A_BOLD)
        self.put(y, x + len(f"{running} laufen") + 2, f"{failed} fehlgeschlagen", self.c["err"] if failed else self.c["dim"])
        fl = f"/ {self.filter}" + ("_" if self.filtering else "") if (self.filter or self.filtering) else "/ suchen"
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
            sub = u["sub"] or u["active"]
            st = f"{STATES.get(sub, sub)}{' · beim Start' if u.get('enabled') == 'enabled' else ''}"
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
            self.put(y, x, f"{n} Update{'s' if n != 1 else ''} verfügbar" if n else "Alles aktuell", (self.c["warn"] if n else self.c["ok"]) | curses.A_BOLD)
            self.put(y + 1, x, f"Zuletzt geprüft {ago(apt.get('checked'))}", self.c["dim"])
        auto = apt.get("auto") or {}
        at = "automatisch: an" if auto.get("on") else "automatisch: aus" if auto.get("installed") else "automatisch: nicht eingerichtet"
        self.put(y, x + w - len(at), at, self.c["ok"] if auto.get("on") else self.c["dim"])
        y += 3
        failed = last and not last.get("ok", True) and not running
        if failed:
            self.put(y, x, f"{job_name(last.get('job'))} hat nicht geklappt ({ago(last.get('at'))}).", self.c["err"] | curses.A_BOLD)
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
                self.put(y + i, x + 2 + nw, p["from"], self.c["seldim"] if on else self.c["dim"], (w - nw) // 2 - 3)
                self.put(y + i, x + 2 + nw + (w - nw) // 2 - 2, self.g("→ ", "> ") + p["to"], self.on("ok", on), (w - nw) // 2)
        if log_h:
            self.log_box(3 + h - log_h, x, log_h, w, "apt")

    # ---- overlays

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
        cancel = "  Abbrechen  "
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
        keys = [("1 – 4", "Bereich wechseln (auch Tab, ← →)"), ("↑ ↓  j k", "wählen"), ("Bild ↑ ↓", "seitenweise"),
                ("⏎", "Rolle hinzufügen oder entfernen, Protokoll eines Dienstes"),
                ("s  t  r", "Dienst starten, stoppen, neu starten"), ("/", "Dienste durchsuchen, Esc leert"),
                ("c  i", "Updates prüfen, installieren"), ("a", "automatische Updates an oder aus"),
                ("Maus", "Bereiche und Zeilen lassen sich anklicken"), ("q", "beenden")]
        y, x, h, w = self.box(len(keys) + 5, 72, "Tasten")
        for i, (k, d) in enumerate(keys):
            self.put(y + 2 + i, x + 3, k, self.c["b_acc"] | curses.A_BOLD)
            self.put(y + 2 + i, x + 16, d, self.c["box"], w - 19)
        self.put(y + h - 2, x + 3, "Ändern dürfen Konten, die verwalten: sudo akari." if not self.root else "Mit Root-Rechten: Änderungen gehen sofort an apt und systemd.", self.c["b_dim"], w - 6)

    # ---- actions

    def ask(self, title, text, ok, act, danger=False):
        self.modal = {"title": title, "text": text, "ok": ok, "act": act, "danger": danger, "focus": "cancel" if danger else "ok"}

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
                self.say(str(e) or "Das hat nicht geklappt.", "err", 8)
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
            self.ask(f"{r['name']} hinzufügen?", f"apt installiert: {', '.join(r['packages'])}.", "Hinzufügen",
                     lambda: self.start_role(r, "add"))
        else:
            self.ask(f"{r['name']} entfernen?", r.get("remove_note") or "Die Pakete der Rolle werden entfernt. Daten bleiben.",
                     "Entfernen", lambda: self.start_role(r, "remove"), danger=True)

    def start_role(self, r, action):
        try:
            roles.change(r["id"], action)
        except (roles.RoleError, host.HostError) as e:
            return self.say(str(e), "err")
        self.say(f"{r['name']}: apt läuft. Das Protokoll steht unten.", "ok")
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
            self.ask("Updates installieren?", f"apt bringt {n} Paket{'e' if n != 1 else ''} auf den neuesten Stand. Dienste können dabei kurz neu starten.",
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
        verb = {"start": "starten", "stop": "stoppen", "restart": "neu starten"}[action]
        name = u["name"].removesuffix(".service")
        go = lambda: self.background(f"{name}: {verb.replace('neu starten', 'neu gestartet').replace('starten', 'gestartet').replace('stoppen', 'gestoppt')}.",  # noqa: E731
                                     lambda: services.act(u["name"], action), ("units", "sum", "roles"))
        if action == "start":
            go()
        else:
            self.ask(f"{name} {verb}?", u.get("description") or u["name"], verb.capitalize(), go, danger=action == "stop")

    def open_log(self):
        us = self.units()
        if not us:
            return
        u = us[self.sel["services"]]
        self.view = {"title": f"{u['name'].removesuffix('.service')} · Protokoll", "lines": [("Einen Moment …", "dim")], "top": 0, "stick": True}
        def load():
            try:
                es = services.log(u["name"], 500)
                lines = [(f"{time.strftime('%d.%m. %H:%M:%S', time.localtime(e['t']))}  {e['msg']}",
                          "err" if e["p"] <= 3 else "warn" if e["p"] == 4 else None) for e in es]
                if self.view:
                    self.view["lines"] = lines or [("Keine Einträge (oder keine Rechte, sie zu lesen: sudo akari).", "dim")]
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
        self.background("Automatische Updates " + ("aus." if auto.get("on") else "an."), lambda: host.set_auto_updates(not auto.get("on")), ("apt",))

    # ---- keys

    def move(self, d):
        n = {"roles": len(self.roles_flat()), "services": len(self.units()),
             "updates": len((self.data.get("apt") or {}).get("packages") or [])}.get(self.page, 0)
        if n:
            self.sel[self.page] = max(0, min(n - 1, self.sel[self.page] + d))

    def go(self, page):
        self.page = page
        self.filtering = False

    def click(self, my, mx, double=False):
        for y0, x0, y1, x1, what in reversed(self.hits):
            if y0 <= my <= y1 and x0 <= mx < x1:
                kind, val = what
                if kind == "modal":
                    return self.key("\n" if val == "ok" else "\x1b")
                if self.modal:
                    return None
                if kind == "page":
                    return self.go(val)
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
        if k in ("1", "2", "3", "4"):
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
                self.view = {"title": "apt · Protokoll", "lines": [(line, None) for line in apt_log()] or [("Noch nichts.", "dim")], "top": 0, "stick": True}
        return None

    # ---- the loop

    def run(self):
        with contextlib.suppress(curses.error):
            curses.curs_set(0)
        self.colours()
        self.scr.keypad(True)
        self.scr.timeout(200)
        curses.mousemask(curses.ALL_MOUSE_EVENTS | curses.REPORT_MOUSE_POSITION)
        curses.mouseinterval(250)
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


def run_manager(page: str = "overview") -> int:
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print("Der Manager braucht ein Terminal. Ohne: akari roles, akari status.", file=sys.stderr)
        return 2
    locale.setlocale(locale.LC_ALL, "")
    os.environ.setdefault("ESCDELAY", "25")
    try:
        curses.wrapper(lambda scr: Manager(scr, page).run())
    except Reexec as r:
        exe = shutil.which("akari") or "/usr/bin/akari"
        os.execvp("sudo", ["sudo", exe, "--page", r.page])
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="akari", description="Der Server-Manager von Akari OS, in der Konsole.")
    p.add_argument("--version", action="version", version=f"Akari OS {config.VERSION}")
    p.add_argument("--page", choices=[pid for pid, _ in PAGES], default="overview", help=argparse.SUPPRESS)
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("roles", help="die Rollen und ob sie da sind")
    r = sub.add_parser("role", help="eine Rolle hinzufügen oder entfernen")
    r.add_argument("action", choices=["add", "remove"])
    r.add_argument("id")
    r.add_argument("-y", "--yes", action="store_true", help="nicht nachfragen")
    sub.add_parser("status", help="der Rechner auf einen Blick")
    args = p.parse_args(argv)
    if args.cmd == "roles":
        return cmd_roles(args)
    if args.cmd == "role":
        return cmd_role(args)
    if args.cmd == "status":
        return cmd_status(args)
    return run_manager(args.page)


if __name__ == "__main__":
    sys.exit(main())
