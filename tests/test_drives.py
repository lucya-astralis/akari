"""Network drives (drives.py): what a drive may be, the unit systemd gets, what a server offers, and that a failed mount is not kept."""
import subprocess
from types import SimpleNamespace

import pytest

from akari import accounts, drives


@pytest.fixture()
def here(tmp_path, monkeypatch):
    """drives.json, the secrets and the units in a folder of their own; two accounts; every tool there."""
    monkeypatch.setattr(drives, "STORE", tmp_path / "drives.json")
    monkeypatch.setattr(drives, "SECRETS", tmp_path / "secrets")
    monkeypatch.setattr(drives, "UNITS", tmp_path / "units")
    monkeypatch.setattr(drives, "ROOT", tmp_path / "mnt")
    monkeypatch.setattr(drives, "SYSTEM", ("/etc", "/usr", "/proc"))
    monkeypatch.setattr(accounts, "all", lambda: [SimpleNamespace(name="ana", fullname="Ana"), SimpleNamespace(name="ben", fullname="Ben")])
    monkeypatch.setattr(drives, "tools", lambda: {k: True for k in ("smb", "nfs", "iscsi", "smb_scan", "nfs_scan", "iscsi_scan")})
    return tmp_path


def smb(**kw):
    return {"name": "Fotos", "kind": "smb", "server": "nas.local", "remote": "Fotos", **kw}


def test_a_drive_is_cleaned_and_gets_its_folder(here):
    d = drives.check(smb(remote="\\Fotos\\2026\\"), [])
    assert d["remote"] == "Fotos/2026" and d["path"] == str(here / "mnt" / "Fotos")
    assert drives.check({"name": "t", "kind": "iscsi", "server": "10.0.0.5", "remote": "iqn.2004-04.com.nas:disk1"}, [])["server"] == "10.0.0.5:3260"
    nfs = drives.check({"name": "n", "kind": "nfs", "server": "srv", "remote": "/export", "user": "x", "owner": "ana", "lun": 3}, [])
    assert nfs["user"] == "" and nfs["owner"] == "" and nfs["lun"] == 0


@pytest.mark.parametrize("bad", [
    {"name": "../x"}, {"name": ""}, {"kind": "ftp"}, {"server": "nas;rm -rf"}, {"server": ""}, {"remote": ""}, {"remote": "a/../b"},
    {"path": "/etc/x"}, {"path": "/"}, {"path": "rel/x"}, {"version": "9"}, {"user": "a,b"}, {"user": "a\nb"},
    {"options": "uid=0;x"}, {"owner": "nobody"},
])
def test_what_is_refused(here, bad):
    with pytest.raises(drives.DriveError):
        drives.check(smb(**bad), [])


def test_kinds_have_their_own_remote(here):
    with pytest.raises(drives.DriveError):
        drives.check({"name": "n", "kind": "nfs", "server": "srv", "remote": "export"}, [])
    with pytest.raises(drives.DriveError):
        drives.check({"name": "i", "kind": "iscsi", "server": "srv", "remote": "not-an-iqn"}, [])
    with pytest.raises(drives.DriveError):
        drives.check({"name": "i", "kind": "iscsi", "server": "srv:99999", "remote": "iqn.2004-04.com.nas:d"}, [])


def test_names_and_folders_are_taken_once(here):
    one = drives.check(smb(), [])
    with pytest.raises(drives.DriveError, match="Namen"):
        drives.check(smb(name="fotos", path="/srv/x"), [one])
    with pytest.raises(drives.DriveError, match="Ordner"):
        drives.check(smb(name="Andere"), [{**one, "path": str(here / "mnt" / "Andere")}])


@pytest.mark.parametrize("path,unit", [("/mnt/Fotos", "mnt-Fotos.mount"), ("/srv/nas/a-b", "srv-nas-a\\x2db.mount"),
                                        ("/mnt/.x", "mnt-.x.mount"), ("/.hidden", "\\x2ehidden.mount"), ("/mnt/ä", "mnt-\\xc3\\xa4.mount")])
def test_unit_names_as_systemd_escape(path, unit):
    assert drives.unit_name(path) == unit


def test_the_unit_for_smb(here, monkeypatch):
    d = drives.check(smb(user="ana", owner="ana", version="3.0", read_only=True, options="noatime"), [])
    text = drives.text(d)
    assert text.startswith(drives.MARK)
    assert "What=//nas.local/Fotos" in text and f"Where={here / 'mnt' / 'Fotos'}" in text and "Type=cifs" in text
    opts = next(ln for ln in text.splitlines() if ln.startswith("Options=")).split("=", 1)[1].split(",")
    assert {"_netdev", "nofail", "vers=3.0", "ro", "noatime", "iocharset=utf8"} <= set(opts)
    assert f"credentials={drives.secret_file('Fotos')}" in opts and "password" not in text
    assert "WantedBy=remote-fs.target" in text
    guest = drives.text(drives.check(smb(), []))
    assert ",guest," in guest


def test_the_unit_for_nfs_and_iscsi(here):
    n = drives.text(drives.check({"name": "n", "kind": "nfs", "server": "srv", "remote": "/export/a", "version": "4.2"}, []))
    assert "What=srv:/export/a" in n and "Type=nfs" in n and "nfsvers=4.2" in n
    i = drives.check({"name": "i", "kind": "iscsi", "server": "srv", "remote": "iqn.2004-04.com.nas:d", "lun": 1}, [])
    text = drives.text(i, "/dev/disk/by-path/ip-1.2.3.4:3260-iscsi-iqn.2004-04.com.nas:d-lun-1")
    assert "What=/dev/disk/by-path/ip-1.2.3.4:3260-iscsi-iqn.2004-04.com.nas:d-lun-1" in text
    assert "open-iscsi.service" in text and "Type=auto" in text


def test_the_secret_is_root_only(here):
    drives._write_secret("Fotos", "ana", "geh=heim", "WG")
    f = drives.secret_file("Fotos")
    assert oct(f.stat().st_mode & 0o777) == "0o600"
    assert drives._secret("Fotos") == {"username": "ana", "password": "geh=heim", "domain": "WG"}


def _fake(monkeypatch, outputs):
    calls = []

    def run(*cmd, timeout=30, stdin=None, env=None):
        calls.append((cmd, env))
        out, code = outputs.get(cmd[0], ("", 0))
        return subprocess.CompletedProcess(cmd, code, out, "")
    monkeypatch.setattr(drives, "_run", run)
    return calls


def test_what_a_server_offers(here, monkeypatch):
    calls = _fake(monkeypatch, {"smbclient": ("Disk|Fotos|Bilder\nDisk|IPC$|\nPrinter|hp|\nDisk|Musik|\n", 0)})
    assert drives.scan("smb", "nas.local", "ana", "pw") == [{"remote": "Fotos", "note": "Bilder"}, {"remote": "Musik", "note": ""}]
    cmd, env = calls[-1]
    assert "pw" not in " ".join(cmd) and env == {"PASSWD": "pw"}
    _fake(monkeypatch, {"showmount": ("/srv/nfs/a 192.168.1.0/24\n/srv/nfs/b *\n", 0)})
    assert [f["remote"] for f in drives.scan("nfs", "srv")] == ["/srv/nfs/a", "/srv/nfs/b"]
    _fake(monkeypatch, {"iscsiadm": ("10.0.0.5:3260,1 iqn.2004-04.com.nas:a\n[fe80::1]:3260,1 iqn.2004-04.com.nas:a\n10.0.0.5:3260,1 iqn.2004-04.com.nas:b\n", 0)})
    assert [f["remote"] for f in drives.scan("iscsi", "10.0.0.5")] == ["iqn.2004-04.com.nas:a", "iqn.2004-04.com.nas:b"]


def test_a_drive_that_does_not_mount_is_not_kept(here, monkeypatch):
    calls = _fake(monkeypatch, {"systemctl": ("", 0), "journalctl": ("Mounting x\nmount error(13): Permission denied\n", 0)})
    monkeypatch.setattr(drives, "_members", lambda d: None)
    monkeypatch.setattr(drives.os.path, "ismount", lambda p: False)
    with pytest.raises(drives.DriveError, match="Permission denied"):
        drives.save(smb(user="ana"), password="falsch")
    assert drives.load() == []
    assert not list((here / "units").glob("*.mount")) and not drives.secret_file("Fotos").exists()
    assert any(c[0][:2] == ("systemctl", "restart") for c in calls)


def test_a_drive_that_mounts_is_kept_and_its_password_stays(here, monkeypatch):
    _fake(monkeypatch, {"systemctl": ("", 0)})
    monkeypatch.setattr(drives, "_members", lambda d: None)
    monkeypatch.setattr(drives.os.path, "ismount", lambda p: True)
    d = drives.save(smb(user="ana"), password="geheim")
    assert drives.load() == [d] and (here / "units" / drives.unit_name(d["path"])).exists()
    drives.save({**d, "read_only": True}, old_name="Fotos")            # no new password: the old one stays
    assert drives._secret("Fotos")["password"] == "geheim" and drives.load()[0]["read_only"] is True
    drives.save({**d, "name": "Bilder", "path": ""}, old_name="Fotos")   # renamed: the password moves with it
    assert drives._secret("Bilder")["password"] == "geheim" and not drives.secret_file("Fotos").exists()
    assert [x["name"] for x in drives.load()] == ["Bilder"]


def test_a_folder_with_files_is_not_covered(here, monkeypatch):
    _fake(monkeypatch, {"systemctl": ("", 0)})
    monkeypatch.setattr(drives, "_members", lambda d: None)
    full = here / "mnt" / "Fotos"
    full.mkdir(parents=True)
    (full / "wichtig.txt").write_text("x")
    with pytest.raises(drives.DriveError, match="verdecken"):
        drives.save(smb())
    assert (full / "wichtig.txt").exists() and drives.load() == []
