"""Files: nothing outside the home, whichever way a path tries to leave it."""
import pytest
from fastapi import HTTPException

from akari import files


def test_paths_inside_the_home_are_fine(home):
    (home / "Musik").mkdir()
    assert files.target("Musik") == (home / "Musik").resolve()
    assert files.target("") == home.resolve()
    assert files.place("/Musik/a.mp3") == home.resolve() / "Musik" / "a.mp3"   # a leading slash is still the home


@pytest.mark.parametrize("rel", ["..", "../etc/passwd", "Musik/../../etc", "a/../../b"])
def test_dot_dot_does_not_leave_the_home(home, rel):
    with pytest.raises(HTTPException) as e:
        files.place(rel)
    assert e.value.status_code == 403


def test_a_link_out_of_the_home_is_refused(home, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("nope")
    (home / "out").symlink_to(outside)
    files.place("out")                                   # the link itself is in the home …
    with pytest.raises(HTTPException) as e:
        files.target("out/secret.txt")                   # … where it leads is not
    assert e.value.status_code == 403


# ---------- drives and shares, the trash, search, archives ----------

import json  # noqa: E402
import zipfile  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402
from fastapi import FastAPI  # noqa: E402

from akari import config  # noqa: E402


@pytest.fixture()
def fs(home, tmp_path, monkeypatch):
    """A home with its trash, one network drive and one share, and a client for /api/fs."""
    monkeypatch.setattr(config, "TRASH", home / ".local" / "share" / "Trash" / "files")
    monkeypatch.setattr(config, "CACHE", home / ".cache" / "akari")
    config.TRASH.mkdir(parents=True)
    nas, share = tmp_path / "mnt" / "NAS", tmp_path / "srv" / "Fotos"
    nas.mkdir(parents=True)
    share.mkdir(parents=True)
    (tmp_path / "drives.json").write_text(json.dumps([{"name": "NAS", "kind": "smb", "server": "nas", "remote": "x", "path": str(nas)}]))
    (tmp_path / "shares.json").write_text(json.dumps([{"name": "Fotos", "path": str(share)}]))
    monkeypatch.setenv("AKARI_DRIVES", str(tmp_path / "drives.json"))
    monkeypatch.setenv("AKARI_SHARES", str(tmp_path / "shares.json"))
    app = FastAPI()
    app.include_router(files.router)
    return TestClient(app), home, nas, share


def test_drives_and_shares_are_places(fs):
    c, home, nas, share = fs
    (nas / "a.txt").write_text("x")
    r = c.get("/api/fs", params={"path": str(nas)}).json()
    assert r["path"] == str(nas) and r["root"]["kind"] == "drive" and not r["can_trash"]
    assert [e["name"] for e in r["entries"]] == ["a.txt"]
    assert c.get("/api/fs", params={"path": str(nas.parent)}).status_code == 404   # /mnt is not a place: read in the home, not there
    names = {x["name"]: x["kind"] for x in c.get("/api/fs/places").json()["roots"]}
    assert names == {"NAS": "drive", "Fotos": "share"}


def test_copy_from_the_home_to_a_share(fs):
    c, home, nas, share = fs
    (home / "Brief.txt").write_text("hallo")
    assert c.post("/api/fs/paste", json={"op": "copy", "paths": ["Brief.txt"], "dest": str(share)}).status_code == 200
    assert (share / "Brief.txt").read_text() == "hallo"
    c.post("/api/fs/paste", json={"op": "cut", "paths": [str(share / "Brief.txt")], "dest": "Dokumente"})
    assert c.post("/api/fs/paste", json={"op": "cut", "paths": [str(share / "Brief.txt")], "dest": ""}).json()["done"] == ["Brief (2).txt"]


def test_the_trash_remembers_and_puts_back(fs):
    c, home, nas, share = fs
    (home / "Dokumente").mkdir()
    (home / "Dokumente" / "a.txt").write_text("1")
    assert c.post("/api/fs/trash", json={"paths": ["Dokumente/a.txt"]}).json()["moved"] == 1
    assert (config.TRASH / "a.txt").exists() and not (home / "Dokumente" / "a.txt").exists()
    info = c.get("/api/fs/trashinfo").json()["items"]
    assert info["a.txt"]["from"] == "Dokumente"
    rel = ".local/share/Trash/files/a.txt"
    assert c.post("/api/fs/restore", json={"paths": [rel]}).json()["restored"] == ["Dokumente/a.txt"]
    assert (home / "Dokumente" / "a.txt").read_text() == "1" and not list((config.TRASH.parent / "info").iterdir())


def test_on_a_drive_deleting_is_for_good(fs):
    c, home, nas, share = fs
    (nas / "x").write_text("1")
    assert c.post("/api/fs/trash", json={"path": str(nas / "x")}).json() == {"moved": 0, "removed": 1, "gone": True}
    assert not (nas / "x").exists() and not list(config.TRASH.iterdir())
    assert c.post("/api/fs/delete", json={"paths": [str(nas)]}).status_code == 404   # the drive's folder itself stays


def test_search_finds_names_below(fs):
    c, home, nas, share = fs
    (home / "a" / "b").mkdir(parents=True)
    (home / "a" / "b" / "Urlaub.jpg").write_text("")
    (home / ".versteckt").mkdir()
    (home / ".versteckt" / "urlaub2.jpg").write_text("")
    r = c.get("/api/fs/search", params={"q": "URLAUB"}).json()
    assert [(x["name"], x["where"]) for x in r["results"]] == [("Urlaub.jpg", "a/b")]
    assert len(c.get("/api/fs/search", params={"q": "urlaub", "hidden": True}).json()["results"]) == 2
    assert c.get("/api/fs/search", params={"q": "u"}).status_code == 400


def test_compress_and_extract(fs):
    c, home, nas, share = fs
    (home / "Projekt").mkdir()
    (home / "Projekt" / "a.txt").write_text("A")
    (home / "b.txt").write_text("B")
    z = c.post("/api/fs/compress", json={"paths": ["Projekt", "b.txt"]}).json()["path"]
    assert z == "Archiv.zip" and sorted(zipfile.ZipFile(home / z).namelist()) == ["Projekt/a.txt", "b.txt"]
    out = c.post("/api/fs/extract", json={"path": z}).json()["path"]
    assert out == "Archiv" and (home / "Archiv" / "Projekt" / "a.txt").read_text() == "A"
    one = c.post("/api/fs/compress", json={"paths": ["Projekt"]}).json()["path"]
    assert one == "Projekt.zip"
    assert c.post("/api/fs/extract", json={"path": one}).json()["path"] == "Projekt (2)"   # one folder inside: that folder


def test_an_archive_that_leaves_its_folder_is_refused(fs):
    c, home, nas, share = fs
    with zipfile.ZipFile(home / "bad.zip", "w") as z:
        z.writestr("../../evil.txt", "x")
    assert c.post("/api/fs/extract", json={"path": "bad.zip"}).status_code == 400
    assert not (home.parent / "evil.txt").exists() and not (home / "bad").exists()


def test_preview_serves_only_media_and_ranges(fs):
    c, home, nas, share = fs
    (home / "v.mp4").write_bytes(b"0123456789")
    (home / "x.html").write_text("<script>alert(1)</script>")
    r = c.get("/api/fs/view", params={"path": "v.mp4"}, headers={"Range": "bytes=2-5"})
    assert r.status_code == 206 and r.content == b"2345" and r.headers["content-type"] == "video/mp4"
    assert "sandbox" in r.headers["content-security-policy"]
    assert c.get("/api/fs/view", params={"path": "x.html"}).status_code == 415


def test_folder_upload_keeps_its_folders(fs):
    c, home, nas, share = fs
    r = c.post("/api/fs/upload", params={"path": ""}, files=[("files", ("a.txt", b"A")), ("files", ("b.txt", b"B"))],
               data={"paths": ["Ordner/a.txt", "Ordner/sub/b.txt"]})
    assert r.json()["saved"] == ["Ordner"]
    assert (home / "Ordner" / "sub" / "b.txt").read_bytes() == b"B"
    assert c.post("/api/fs/upload", files=[("files", ("x", b""))], data={"paths": ["../x"]}).status_code == 400


def test_info_counts_a_folder(fs):
    c, home, nas, share = fs
    (home / "d" / "e").mkdir(parents=True)
    (home / "d" / "e" / "f").write_bytes(b"12345")
    i = c.get("/api/fs/info", params={"path": "d"}).json()
    assert i["size"] == 5 and i["files"] == 1 and i["dirs"] == 1 and i["counted"]


def test_zip_download(fs):
    c, home, nas, share = fs
    (home / "a.txt").write_text("A")
    r = c.get("/api/fs/zip", params=[("p", "a.txt"), ("p", str(nas))])
    assert r.status_code == 200 and "Dateien.zip" in r.headers["content-disposition"]
    assert not list((config.CACHE).glob("akari-zip-*"))


def test_the_home_typed_as_an_absolute_path_is_the_home(home):
    (home / "Dokumente").mkdir()
    assert files.target(str(home.resolve() / "Dokumente")) == (home / "Dokumente").resolve()
    assert files._rel(files.target(str(home.resolve()))) == ""


def test_places_say_how_full_they_are_when_asked(fs):
    c, home, nas, share = fs
    plain = {x["name"]: x for x in c.get("/api/fs/places").json()["roots"]}
    assert "df" not in plain["Fotos"]
    full = {x["name"]: x for x in c.get("/api/fs/places", params={"df": 1}).json()["roots"]}
    assert full["Fotos"]["df"]["total"] > 0          # a share's folder is there
    assert full["NAS"]["df"] is None                 # a drive that is not mounted says nothing


# ---------- jobs: long work in the background, with progress ----------

def _wait(c, id, until=10.0):
    import time
    t0 = time.monotonic()
    while time.monotonic() - t0 < until:
        j = c.get(f"/api/fs/jobs/{id}").json()
        if j["state"] != "run":
            return j
        time.sleep(0.02)
    raise AssertionError("the job did not end")


def test_a_copy_job_says_how_far_it_is(fs):
    c, home, nas, _ = fs
    (home / "Gross").mkdir()
    (home / "Gross" / "a.bin").write_bytes(b"x" * (3 * files.CHUNK + 5))
    (home / "Gross" / "b.txt").write_text("b")
    r = c.post("/api/fs/jobs", json={"kind": "paste", "op": "copy", "paths": ["Gross"], "dest": str(nas)})
    assert r.status_code == 200, r.text
    j = _wait(c, r.json()["id"])
    assert j["state"] == "done" and j["result"] == {"done": ["Gross"]}
    assert j["total"] == j["done"] == 3 * files.CHUNK + 6 and j["files"] == 2 and j["items"] == 1
    assert (nas / "Gross" / "a.bin").stat().st_size == 3 * files.CHUNK + 5


def test_a_refused_job_is_refused_at_once(fs):
    c, home, *_ = fs
    (home / "A").mkdir()
    r = c.post("/api/fs/jobs", json={"kind": "paste", "op": "copy", "paths": ["A"], "dest": "A"})
    assert r.status_code == 400
    assert c.post("/api/fs/jobs", json={"kind": "nope"}).status_code == 400


def test_a_cancelled_copy_leaves_nothing_half(fs, monkeypatch):
    c, home, nas, _ = fs
    (home / "big.bin").write_bytes(b"x" * (4 * files.CHUNK))
    slow = files._pump

    def pump(src, dst, prog):          # cancelled after the first megabyte
        prog.cancelled = True
        slow(src, dst, prog)
    monkeypatch.setattr(files, "_pump", pump)
    r = c.post("/api/fs/jobs", json={"kind": "paste", "op": "copy", "paths": ["big.bin"], "dest": str(nas)})
    j = _wait(c, r.json()["id"])
    assert j["state"] == "cancelled"
    assert not (nas / "big.bin").exists() and (home / "big.bin").exists()


def test_a_move_across_drives_copies_then_removes(fs):
    c, home, nas, _ = fs
    (home / "M").mkdir()
    (home / "M" / "x.txt").write_text("x")
    r = c.post("/api/fs/jobs", json={"kind": "paste", "op": "cut", "paths": ["M"], "dest": str(nas)})
    j = _wait(c, r.json()["id"])
    assert j["state"] == "done" and (nas / "M" / "x.txt").read_text() == "x" and not (home / "M").exists()


def test_compress_and_extract_as_jobs(fs):
    c, home, *_ = fs
    (home / "P").mkdir()
    (home / "P" / "a.txt").write_text("a" * 5000)
    r = c.post("/api/fs/jobs", json={"kind": "compress", "paths": ["P"]})
    j = _wait(c, r.json()["id"])
    assert j["state"] == "done" and j["result"] == {"path": "P.zip"} and j["done"] == 5000
    (home / "P").rename(home / "P-alt")
    j = _wait(c, c.post("/api/fs/jobs", json={"kind": "extract", "path": "P.zip"}).json()["id"])
    assert j["state"] == "done" and (home / "P" / "a.txt").read_text() == "a" * 5000
    assert j["done"] == j["total"] == (home / "P.zip").stat().st_size
    # a .tar.gz too, read through the counting reader
    import tarfile
    with tarfile.open(home / "t.tar.gz", "w:gz") as tf:
        tf.add(home / "P-alt", arcname="T")
    j = _wait(c, c.post("/api/fs/jobs", json={"kind": "extract", "path": "t.tar.gz"}).json()["id"])
    assert j["state"] == "done" and (home / "T" / "a.txt").exists()


def test_a_broken_archive_job_says_why(fs):
    c, home, *_ = fs
    (home / "kaputt.zip").write_bytes(b"not a zip")
    j = _wait(c, c.post("/api/fs/jobs", json={"kind": "extract", "path": "kaputt.zip"}).json()["id"])
    assert j["state"] == "error" and "entpacken" in j["error"] and not (home / "kaputt").exists()


def test_a_drive_that_does_not_answer_counts_as_gone(fs, monkeypatch):
    import time
    files._stuck.clear()
    monkeypatch.setattr(files, "PROBE_SECONDS", 0.05)
    assert files._probe(lambda p: time.sleep(0.5) or True, "/mnt/haengt", False) is False
    t0 = time.monotonic()
    assert files._probe(lambda p: True, "/mnt/haengt", False) is False      # not asked again for a while
    assert time.monotonic() - t0 < 0.05
    files._stuck.clear()
