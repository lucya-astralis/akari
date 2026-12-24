"""What the code review of December 2026 found, so that it stays fixed."""
import io
import json

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from PIL import Image

from akari import accounts, agents, auth, avatars, files, gateway


# ---------- the Host header decides nothing ----------

@pytest.mark.parametrize("host", ["testserver/api/login?x=", "testserver/api/fleet/join?x=", "testserver/x?y=", "testserver/x#"])
def test_a_bent_host_header_does_not_open_the_door(host):
    c = TestClient(gateway.app)
    assert c.get("/api/gibt-es-nicht").status_code == 401
    r = c.get("/api/gibt-es-nicht", headers={"host": host})
    assert r.status_code in (400, 401)                                  # 400: a server that refuses the header
    r = c.post("/api/gibt-es-nicht", headers={"host": host, "origin": "https://evil.example"})
    assert r.status_code in (400, 403)


@pytest.mark.parametrize("asked,passed", [
    ("/api/fs/list", "/api/fs/list"),
    ("/api/fs/a%20b", "/api/fs/a%20b"),
    ("/api/fs/x%3Fpath=y", "/api/fs/x%3Fpath%3Dy"),                 # part of the name, never a query
])
def test_a_request_reaches_the_session_agent_as_it_was_asked(monkeypatch, asked, passed):
    seen = []

    async def agent(req):
        seen.append(req.url.raw_path.decode())
        return httpx.Response(200, stream=httpx.ByteStream(b'{"ok": true}'), headers={"content-type": "application/json"})

    class Acct:
        uid, name = 1000, "kim"

    class S:
        name, desktop = "kim", None

    async def ensure(_acct):
        return None
    monkeypatch.setattr(auth, "current", lambda _r: S())
    monkeypatch.setattr(accounts, "get", lambda _n: Acct())
    monkeypatch.setattr(agents, "ensure", ensure)
    client = httpx.AsyncClient(transport=httpx.MockTransport(agent), base_url="http://agent")
    monkeypatch.setattr(gateway, "_client", lambda _uid: client)
    r = TestClient(gateway.app).get(asked + "?a=1")
    assert r.status_code == 200 and json.loads(r.text) == {"ok": True}
    assert seen == [passed + "?a=1"]


# ---------- only the accepted picture formats reach a parser ----------

def _picture(fmt: str) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (40, 30), "red").save(out, fmt)
    return out.getvalue()


@pytest.fixture()
def read_by(monkeypatch):
    """Which parsers were given the bytes."""
    Image.init()
    seen = []
    for fmt in ("TIFF", "PPM", "TGA", "PCX", "ICO"):
        factory, accept = Image.OPEN[fmt]
        monkeypatch.setitem(Image.OPEN, fmt, (lambda *a, _f=factory, _n=fmt: seen.append(_n) or _f(*a), accept))
    return seen


@pytest.mark.parametrize("fmt", ["TIFF", "PPM", "TGA", "PCX", "ICO"])
def test_other_formats_are_refused_before_they_are_read(tmp_path, monkeypatch, read_by, fmt):
    data = _picture(fmt)
    monkeypatch.setattr(avatars, "DIR", tmp_path / "avatars")
    with pytest.raises(avatars.AvatarError):
        avatars.save("kim", data)
    f = tmp_path / "bild.png"                                           # the name lies
    f.write_bytes(data)
    monkeypatch.setattr(files, "target", lambda _p: f)
    with pytest.raises(HTTPException) as e:
        files._thumb("bild.png", 64)
    assert e.value.status_code == 415
    assert not read_by


@pytest.mark.parametrize("fmt", ["PNG", "JPEG", "WEBP", "GIF", "BMP"])
def test_the_accepted_formats_still_work(tmp_path, monkeypatch, fmt):
    monkeypatch.setattr(avatars, "DIR", tmp_path / "avatars")
    if fmt != "BMP":
        avatars.save("kim", _picture(fmt))
        assert Image.open(avatars.path("kim")).size == (256, 256)
    f = tmp_path / "bild.png"
    f.write_bytes(_picture(fmt))
    monkeypatch.setattr(files, "target", lambda _p: f)
    assert files._thumb("bild.png", 32).status_code == 200


# ---------- who has an account here ----------

def test_the_login_screen_can_keep_the_accounts_to_itself(monkeypatch, tmp_path):
    kim = accounts.Account(name="kim", fullname="Kim", uid=1000, admin=False, created=0, home="/home/kim")
    monkeypatch.setattr(accounts, "LOGIN", tmp_path / "system" / "login.json")
    monkeypatch.setattr(accounts, "all", lambda: [kim])
    monkeypatch.setattr(accounts, "get", lambda n: kim if n == "kim" else None)
    monkeypatch.setattr(accounts, "needs_setup", lambda: False)
    monkeypatch.setattr(agents, "running", lambda _u: False)
    picture = tmp_path / "kim.png"
    picture.write_bytes(_picture("PNG"))
    monkeypatch.setattr(avatars, "path", lambda _n: picture)
    c = TestClient(gateway.app)
    st = c.get("/api/login/state").json()
    assert st["list"] is True and [a["name"] for a in st["accounts"]] == ["kim"]
    assert c.get("/api/avatars/kim").status_code == 200
    accounts.set_listed(False)
    r = c.get("/api/login/state")
    assert r.json()["list"] is False and r.json()["accounts"] == [] and "kim" not in r.text.lower()
    assert c.get("/api/avatars/kim").status_code == c.get("/api/avatars/nobody").status_code == 401
    accounts.set_listed(True)
    assert c.get("/api/login/state").json()["accounts"]


def test_only_who_manages_decides_whether_the_accounts_are_shown(monkeypatch, tmp_path):
    monkeypatch.setattr(accounts, "LOGIN", tmp_path / "login.json")

    class S:
        name, desktop = "kim", None

    class Acct:
        name, admin = "kim", False
    monkeypatch.setattr(auth, "current", lambda _r: S())
    monkeypatch.setattr(auth, "same_origin", lambda _r: True)
    monkeypatch.setattr(accounts, "get", lambda _n: Acct())
    c = TestClient(gateway.app)
    assert c.put("/api/accounts/listed", json={"on": False}).status_code == 403 and accounts.listed()
    Acct.admin = True
    assert c.put("/api/accounts/listed", json={"on": False}).json() == {"listed": False} and not accounts.listed()
