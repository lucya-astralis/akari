"""Server roles (roles.py): what adding and taking away asks apt, and when a role counts as there."""
import subprocess

import pytest

from akari import host, roles


def test_adding_is_installing_the_metapackage():
    cmd = roles.command("files", "add")
    assert cmd[:2] == ["apt-get", "-y"] and cmd[-2:] == ["install", "akari-role-files"]


def test_taking_away_removes_what_came_with_it_and_keeps_data():
    cmd = roles.command("container", "remove")
    assert "remove" in cmd and "--autoremove" in cmd and "purge" not in cmd
    assert cmd[-3:] == ["akari-role-container", "docker.io", "docker-compose"]


@pytest.mark.parametrize("rid,action", [("nope", "add"), ("Files", "add"), ("files; rm", "add"), ("gaming", "add"), ("files", "purge")])
def test_what_is_refused(rid, action):
    with pytest.raises(roles.RoleError):
        roles.command(rid, action)


def test_a_role_is_there_with_its_metapackage_or_its_packages(monkeypatch):
    status = {"akari-role-container": "not-installed", "docker.io": "installed", "docker-compose": "installed",
              "akari-role-files": "not-installed", "samba": "installed", "wsdd2": "not-installed"}

    def run(cmd, **kw):
        if cmd[0] == "dpkg-query":
            out = "".join(f"{n} {status.get(n, 'not-installed')}\n" for n in cmd[3:])
        else:
            out = "\n".join("active" for _ in cmd[2:]) + "\n"
        return subprocess.CompletedProcess(cmd, 0, out, "")
    monkeypatch.setattr(roles.subprocess, "run", run)
    monkeypatch.setattr(host, "running", lambda: "role:files:add")
    by = {r["id"]: r for r in roles.roles()}
    assert by["container"]["state"] == "installed" and by["container"]["adopted"] is True
    assert by["files"]["state"] == "adding"
    assert by["gaming"]["state"] == "soon"
    assert by["container"]["services"][0] == {"name": "docker.service", "active": "active"}


def test_the_desktop_role_is_the_browser_and_keeps_the_core():
    assert roles.meta("desktop") == "akari-desktop"
    cmd = roles.command("desktop", "remove")
    assert cmd[0] == "sh" and "apt-mark manual" in cmd[2] and "--autoremove akari-desktop akari-web" in cmd[2]
    assert cmd[-3:] == ["akari", "akari-shell", "akari-server"]        # marked as wanted before apt takes anything
    assert roles.command("desktop", "add")[-1] == "akari-desktop"


def test_without_the_desktop_the_console_points_to_akari(monkeypatch, tmp_path):
    from akari import console, motd
    monkeypatch.setattr(console, "AKARID", tmp_path / "gone.service")
    monkeypatch.setattr(motd, "AKARID", tmp_path / "gone.service")
    monkeypatch.setenv("AKARI_LANG", "en")
    out = console.text("10.0.2.15")
    assert "Sign in here and type akari." in out and "ssh 10.0.2.15" in out and "https://" not in out and "▀▀▀▀▀▀▀▀" not in out
    monkeypatch.setattr(motd, "COLOUR", False)
    monkeypatch.setattr(motd, "address", lambda: "10.0.2.15")
    welcome = "\n".join(motd.lines())
    assert "ssh 10.0.2.15" in welcome and "In a browser" not in welcome


def test_shares_are_written_as_samba_reads_them(monkeypatch):
    from akari import shares
    out = shares.text([{"name": "Fotos", "path": "/srv/shares/Fotos", "comment": "Urlaub", "users": ["lucy"], "read_only": False, "guest": True},
                       {"name": "Alle", "path": "/srv/shares/Alle", "comment": "", "users": [], "read_only": True, "guest": False}])
    fotos, alle = out.split("[Fotos]")[1].split("[Alle]")
    assert "guest ok = yes" in fotos and "write list = lucy" in fotos and "comment = Urlaub" in fotos
    assert "valid users = @akari-shares" in alle and "read only = yes" in alle and "guest ok = no" in alle


@pytest.mark.parametrize("share,msg", [({"name": "global"}, "Name"), ({"name": "x", "path": "/etc/samba"}, "System"),
                                       ({"name": "x", "path": "relative"}, "ganzer Pfad"), ({"name": "x", "users": ["nobody-here"]}, "gibt es nicht")])
def test_what_is_not_shared(monkeypatch, share, msg):
    from akari import accounts, shares
    monkeypatch.setattr(accounts, "all", lambda: [])
    with pytest.raises(shares.ShareError, match=msg):
        shares.check(share, [])


def test_every_role_says_where_it_is_used():
    # roles.py: a settings page or an app; the Desktop only in the Server-Manager
    for r in roles.ROLES:
        assert r.get("where"), r["id"]
        assert r["where"].startswith(("Einstellungen → ", "App ", "Server-Manager")), r["where"]
    assert roles.BY_ID["desktop"]["where"] == "Server-Manager"
    assert not any(r["id"] == "drives" for r in roles.ROLES)     # network drives are no role: every machine has them


def test_roles_bring_their_widgets():
    # desk.js shows a role's widgets in the gallery only while the role is here
    assert roles.BY_ID["container"]["widgets"] == ["containers"]
    assert roles.BY_ID["files"]["widgets"] == ["shares"]
    for r in roles.ROLES:
        assert isinstance(r.get("widgets", []), list), r["id"]


def test_who_uses_the_shares_now(tmp_path, monkeypatch):
    import json
    from akari import shares
    raw = json.dumps({
        "sessions": {"1": {"session_id": "1", "username": "lucy", "remote_machine": "192.168.1.20", "protocol_version": "SMB3_11"},
                     "2": {"session_id": "2", "username": "ana", "remote_machine": "192.168.1.31"}},
        "tcons": {"a": {"session_id": "1", "service": "Fotos"}, "b": {"session_id": "1", "service": "IPC$"},
                  "c": {"session_id": "2", "service": "Fotos"}, "d": {"session_id": "2", "service": "Alle"}},
        "open_files": {"/srv/shares/Fotos/a.jpg": {}}})
    out = shares.sessions(raw)
    assert out["open_files"] == 1
    assert {s["user"]: s["shares"] for s in out["sessions"]} == {"lucy": ["Fotos"], "ana": ["Fotos", "Alle"]}
    assert shares.sessions("")["sessions"] == []

    (tmp_path / "Fotos").mkdir()
    monkeypatch.setattr(shares, "STORE", tmp_path / "shares.json")
    shares.STORE.write_text(json.dumps([{"name": "Fotos", "path": str(tmp_path / "Fotos")}, {"name": "Weg", "path": str(tmp_path / "weg")}]))
    monkeypatch.setattr(shares, "installed", lambda: True)
    monkeypatch.setattr(shares, "_run", lambda *a, **k: type("R", (), {"returncode": 0, "stdout": raw})())
    live = {s["name"]: s for s in shares.live()["shares"]}
    assert live["Fotos"]["users"] == 2 and live["Fotos"]["df"]["total"] > 0
    assert live["Weg"]["df"] is None and live["Weg"]["users"] == 0
