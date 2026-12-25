"""The Server-Manager at the console (manager.py): its commands, and its keys on a screen that is not there."""
import collections
import curses

import pytest

from akari import accounts, host, manager, roles


def test_job_names_say_what_apt_does():
    assert manager.job_name("role:files:add") == "Dateiserver hinzufügen"
    assert manager.job_name("role:container:remove") == "Container-Host entfernen"
    assert manager.job_name("check") == "Updates prüfen"
    assert manager.job_name(None) == ""


def test_sizes_and_times_read_as_german():
    assert manager.human_bytes(1_500_000_000) == "1,5 GB"
    assert manager.human_bytes(None) == "–"
    assert manager.ago(None) == "noch nie"


def test_roles_are_listed(monkeypatch, capsys):
    monkeypatch.setattr(roles, "roles", lambda: [
        {"id": "container", "name": "Container-Host", "state": "installed", "adopted": True},
        {"id": "files", "name": "Dateiserver", "state": "absent"},
        {"id": "vpn", "name": "VPN", "state": "soon"}])
    assert manager.main(["roles"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("● container") and "übernommen" in out[0]
    assert out[1].startswith("○ files") and out[2].endswith("bald")


def test_changing_a_role_needs_root_and_a_real_role(monkeypatch, capsys):
    monkeypatch.setattr(manager, "is_root", lambda: False)
    assert manager.main(["role", "add", "files"]) == 1
    assert "sudo" in capsys.readouterr().err
    assert manager.main(["role", "add", "gaming"]) == 2        # still to come: refused before anything else


def test_a_role_change_starts_apt_and_follows_it(monkeypatch, capsys):
    monkeypatch.setattr(manager, "is_root", lambda: True)
    started = []
    monkeypatch.setattr(roles, "change", lambda rid, act: started.append((rid, act)))
    monkeypatch.setattr(manager, "_wait_for_apt", lambda: True)
    assert manager.main(["role", "remove", "files", "-y"]) == 0
    assert started == [("files", "remove")]
    assert "Fertig" in capsys.readouterr().out


class Screen:
    """Enough of a curses window for drawing and keys, without a terminal."""

    def __init__(self, h=40, w=120):
        self.h, self.w, self.text = h, w, {}

    def getmaxyx(self):
        return self.h, self.w

    def addstr(self, y, x, s, attr=0):
        if x + len(s) > self.w:
            raise curses.error
        self.text[(y, x)] = s

    def erase(self):
        self.text = {}

    def screen(self):
        return "\n".join(" ".join(s for (yy, _), s in sorted(self.text.items()) if yy == y) for y in range(self.h))


@pytest.fixture()
def mgr(monkeypatch):
    monkeypatch.setattr(manager, "is_root", lambda: False)
    m = manager.Manager(Screen())
    m.c = collections.defaultdict(int)
    m.data.values.update({
        "sum": {"cores": 2, "load": [0.5, 0.4, 0.3], "mem": {"total": 4e9, "used": 1e9}, "disk": {"total": 1e11, "used": 2.5e10},
                "updates": 3, "failed": [], "ip": "10.0.0.5", "uptime_text": "2 Std."},
        "roles": [{"id": "container", "name": "Container-Host", "state": "installed", "summary": "Docker.", "packages": ["docker.io"],
                   "services": [{"name": "docker.service", "active": "active"}], "ports": [], "app": "docker", "adopted": False},
                  {"id": "files", "name": "Dateiserver", "state": "absent", "summary": "Samba.", "packages": ["samba", "wsdd2"],
                   "services": [], "ports": ["445/tcp"], "app": None},
                  {"id": "vpn", "name": "VPN", "state": "soon", "summary": "WireGuard."}],
        "running": None,
    })
    return m


def test_every_page_draws(mgr):
    for pid, label in manager.PAGES:
        mgr.go(pid)
        mgr.draw()
        assert label in mgr.scr.screen()
    mgr.go("overview")
    mgr.draw()
    s = mgr.scr.screen()
    assert "https://10.0.0.5/" in s and "Container-Host" in s and "3 verfügbar" in s and "Nur lesen" in s


def test_a_change_without_root_offers_sudo(mgr):
    mgr.key("2")
    assert mgr.page == "roles"
    mgr.key(curses.KEY_DOWN)                         # the file server, which can be added
    mgr.key("\n")
    assert mgr.modal and mgr.modal["ok"] == "Mit sudo"
    with pytest.raises(manager.Reexec) as e:
        mgr.key("\n")
    assert e.value.page == "roles"


def test_adding_a_role_as_root_asks_then_starts(mgr, monkeypatch):
    mgr.root = True
    started = []
    monkeypatch.setattr(roles, "change", lambda rid, act: started.append((rid, act)))
    mgr.go("roles")
    mgr.key(curses.KEY_DOWN)
    mgr.key("\n")
    assert mgr.modal["title"] == "Dateiserver hinzufügen?" and "samba" in mgr.modal["text"]
    mgr.key("\n")
    assert started == [("files", "add")] and mgr.modal is None


def test_taking_away_starts_on_cancel(mgr, monkeypatch):
    mgr.root = True
    monkeypatch.setattr(roles, "change", lambda *a: pytest.fail("not asked for"))
    mgr.go("roles")
    mgr.key("\n")                                    # the container host: remove, the safe button first
    assert mgr.modal["danger"] and mgr.modal["focus"] == "cancel"
    mgr.key("\n")
    assert mgr.modal is None


def test_nothing_starts_while_apt_works(mgr, monkeypatch):
    mgr.root = True
    mgr.data.values["running"] = "check"
    monkeypatch.setattr(host, "start", lambda *a: pytest.fail("apt is busy"))
    mgr.go("updates")
    mgr.key("c")
    assert mgr.modal is None and "apt arbeitet" in mgr.msg[0]


def test_q_ends_and_tab_goes_round(mgr):
    mgr.key("\t")
    assert mgr.page == "roles"
    mgr.key(curses.KEY_BTAB)
    mgr.key(curses.KEY_BTAB)
    assert mgr.page == "system"
    assert mgr.key("q") is False


def test_too_small_says_so(mgr):
    mgr.scr.w = 40
    mgr.draw()
    assert "zu klein" in mgr.scr.screen()


def test_in_english_where_the_system_speaks_english(mgr, monkeypatch, capsys):
    monkeypatch.setenv("AKARI_LANG", "en")
    mgr.draw()
    s = mgr.scr.screen()
    assert "Overview" in s and "THIS MACHINE" in s and "Container host" in s and "3 available" in s and "Read-only" in s
    mgr.go("roles")
    mgr.root = True
    mgr.key(curses.KEY_DOWN)
    mgr.key("\n")
    assert mgr.modal["title"] == "Add File server?" and mgr.modal["ok"] == "Add"
    assert manager.job_name("role:files:remove") == "Removing File server"
    assert manager.main(["role", "add", "nope"]) == 2
    assert capsys.readouterr().err.strip() == "There is no such role."


def test_the_mouse_switches_pages_and_presses_the_hints(mgr, monkeypatch):
    mgr.draw()
    services_row = 3 + 2 * 2
    monkeypatch.setattr(curses, "getmouse", lambda: (0, 6, services_row, 0, curses.BUTTON1_CLICKED))
    mgr.key(curses.KEY_MOUSE)
    assert mgr.page == "services"
    mgr.go("updates")
    mgr.draw()
    y, x0, _, _, _ = next(h for h in mgr.hits if h[4] == ("key", "?"))
    monkeypatch.setattr(curses, "getmouse", lambda: (0, x0, y, 0, curses.BUTTON1_CLICKED))
    mgr.key(curses.KEY_MOUSE)
    assert mgr.help



class Acct:
    def __init__(self, name, admin=False, ssh=False):
        self.name, self.fullname, self.admin, self.ssh_password, self.created, self.home = name, name.title(), admin, ssh, 0, f"/home/{name}"


def test_a_new_account_from_the_form(mgr, monkeypatch):
    mgr.root = True
    made = []
    monkeypatch.setattr(accounts, "create", lambda *a: made.append(a))
    monkeypatch.setattr(manager.threading, "Thread", lambda target, daemon: type("T", (), {"start": lambda self: target()})())
    mgr.data.values["accounts"] = [Acct("lucy", admin=True)]
    mgr.go("accounts")
    mgr.draw()
    assert "lucy" in mgr.scr.screen() and "verwaltet" in mgr.scr.screen()
    mgr.key("n")
    assert mgr.form and mgr.form["title"] == "Neues Konto"
    for ch in "fiona":
        mgr.key(ch)
    mgr.key("\t")                                   # the full name stays empty
    for field in ("geheim", "geheim"):
        mgr.key("\t")
        for ch in field:
            mgr.key(ch)
    mgr.key("\t")
    mgr.key(" ")                                     # may manage
    mgr.draw()
    assert "••••••" in mgr.scr.screen() and "geheim" not in mgr.scr.screen()
    mgr.key("\n")
    assert made == [("fiona", "", "geheim", True)] and mgr.form is None


def test_mismatched_passwords_change_nothing(mgr, monkeypatch):
    mgr.root = True
    monkeypatch.setattr(accounts, "update", lambda *a, **k: pytest.fail("not the same"))
    mgr.data.values["accounts"] = [Acct("lucy")]
    mgr.go("accounts")
    mgr.key("\n")
    for ch in "eins":
        mgr.key(ch)
    mgr.key("\t")
    for ch in "zwei":
        mgr.key(ch)
    mgr.key("\n")
    assert "nicht gleich" in mgr.msg[0]


def test_the_system_page_and_a_restart_that_asks(mgr, monkeypatch):
    mgr.root = True
    mgr.data.values["sys"] = {"hostname": "akari", "clock": {"timezone": "Europe/Berlin", "ntp": True},
                              "keyboard": {"layout": "de"}, "network": {"interfaces": [{"name": "enp1s0", "up": True, "addresses": ["10.0.2.15/24"], "mac": "52:54"}], "gateway": "10.0.2.2", "dns": ["10.0.2.3"]}}
    mgr.go("system")
    mgr.draw()
    s = mgr.scr.screen()
    assert "Europe/Berlin" in s and "Deutsch" in s and "10.0.2.15/24" in s and "10.0.2.2" in s
    monkeypatch.setattr(host, "power", lambda what: pytest.fail("not asked yet"))
    for _ in range(4):
        mgr.key(curses.KEY_DOWN)
    mgr.key("\n")
    assert mgr.modal and mgr.modal["danger"] and mgr.modal["focus"] == "cancel"


def test_the_commands_for_accounts_and_services(monkeypatch, capsys):
    from akari import cli, services
    monkeypatch.setattr(accounts, "all", lambda: [Acct("lucy", admin=True)])
    assert manager.main(["user", "list"]) == 0
    assert "lucy" in capsys.readouterr().out
    monkeypatch.setattr(cli, "is_root", lambda: False)
    assert manager.main(["user", "add", "fiona"]) == 1 and "sudo" in capsys.readouterr().err
    monkeypatch.setattr(services, "units", lambda: [{"name": "ssh.service", "active": "active", "sub": "running", "enabled": "enabled", "description": "OpenBSD Secure Shell server"},
                                                    {"name": "x.service", "active": "failed", "sub": "failed", "enabled": None, "description": ""}])
    assert manager.main(["service", "list", "--failed"]) == 0
    out = capsys.readouterr().out
    assert "x" in out and "ssh " not in out and "fehlgeschlagen" in out
    assert manager.main(["service", "restart", "ssh"]) == 1           # not root


@pytest.mark.parametrize("term", ["xterm-ghostty-unknown", "", None, "vt220", "dumb"])
def test_an_unknown_terminal_starts_as_xterm(term):
    """In a real terminal of its own: curses sets one up only once per process."""
    import os
    import pty
    import subprocess
    import sys
    env = {k: v for k, v in os.environ.items() if k != "TERM"} | ({} if term is None else {"TERM": term})
    code = ("import curses, os, sys\nfrom akari import manager\n"
            "class M:\n    def __init__(self, scr, page): pass\n    def run(self): open(sys.argv[1], 'w').write(os.environ['TERM'])\n"
            "manager.Manager = M\nsys.exit(manager.run_manager())")
    main, side = pty.openpty()
    r, w = os.pipe()
    try:
        p = subprocess.run([sys.executable, "-c", code, f"/dev/fd/{w}"], stdin=side, stdout=side, stderr=subprocess.PIPE,
                           env=env, pass_fds=(w,), timeout=30)
        assert p.returncode == 0, p.stderr.decode()
        assert os.read(r, 100) == b"xterm-256color"
    finally:
        for fd in (main, side, r, w):
            os.close(fd)
