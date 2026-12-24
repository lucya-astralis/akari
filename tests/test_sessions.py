"""A new password ends the account's other sessions, however it was changed (AUDIT M10)."""
import asyncio
import hashlib
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from akari import accounts, auth, gateway, lucent

ORIGIN = {"Origin": "http://testserver"}


@pytest.fixture()
def box(tmp_path, monkeypatch):
    """Two accounts in a file of their own; Linux's files stay as they are."""
    monkeypatch.setattr(accounts, "FILE", tmp_path / "accounts.json")
    monkeypatch.setattr(accounts, "sync", lambda: None)
    monkeypatch.setattr(accounts, "crypt_pw", lambda p: "$y$x")
    pw = accounts.hash_pw("old-password")
    accounts._save({n: accounts.Account(name=n, fullname=n.title(), uid=uid, admin=n == "ada", pw=pw, created=0)
                    for n, uid in (("ada", 1000), ("bob", 1001))})
    monkeypatch.setattr(auth, "SESSIONS", {})
    return lambda name, value: accounts.update(name, password=value)


def browser(name):
    c = TestClient(gateway.app, headers=ORIGIN)
    c.cookies.set(auth.COOKIE, auth.start(name).token)
    return c


def signed_in(c):
    me = c.get("/api/login/state").json()["signed_in"]
    return me and me["name"]


def test_the_own_new_password_ends_the_other_sessions_only(box):
    here, stolen, bob = browser("ada"), browser("ada"), browser("bob")
    r = here.patch("/api/accounts/me", json={"password": "a-new-password", "old_password": "wrong"})
    assert r.status_code == 403 and signed_in(stolen) == "ada"
    r = here.patch("/api/accounts/me", json={"password": "a-new-password", "old_password": "old-password"})
    assert r.status_code == 200, r.text
    assert "mark" not in r.text
    assert signed_in(here) == "ada" and signed_in(stolen) is None and signed_in(bob) == "bob"
    r = here.patch("/api/accounts/me", json={"fullname": "Ada L"})               # nothing about the password
    assert r.status_code == 200 and signed_in(here) == "ada"


def test_a_password_set_by_an_admin_ends_all_of_that_account(box):
    ada, bob = browser("ada"), browser("bob")
    assert ada.patch("/api/accounts/bob", json={"password": "a-new-password"}).status_code == 200
    assert signed_in(bob) is None and signed_in(ada) == "ada"
    other = browser("ada")
    assert ada.patch("/api/accounts/ada", json={"password": "a-new-password"}).status_code == 200
    assert signed_in(ada) == "ada" and signed_in(other) is None


def test_a_password_changed_from_lucent_counts_too(box):
    ada = browser("ada")
    box("ada", "changed-in-lucent")
    assert signed_in(ada) is None
    assert signed_in(browser("ada")) == "ada"


def test_a_refused_change_keeps_everyone(box):
    here, other = browser("ada"), browser("ada")
    assert here.patch("/api/accounts/me", json={"password": "x", "old_password": "old-password"}).status_code == 400
    assert signed_in(here) == signed_in(other) == "ada"
    box("ada", "changed-later")
    assert signed_in(here) is None


@pytest.mark.parametrize("how", ["password", "logout", "lucent"])
def test_an_open_terminal_ends_with_its_session(box, monkeypatch, how):
    s = auth.start("ada", lucent="https://lucent.test#7")
    log = []

    class Upstream:
        subprotocol = None

        def __aiter__(self):
            return self

        async def __anext__(self):
            await asyncio.sleep(30)

        async def close(self):
            log.append("agent closed")

    class Browser:
        scope, url = {}, SimpleNamespace(query="")
        cookies, headers = {auth.COOKIE: s.token}, {"origin": "http://h", "host": "h"}

        async def accept(self, subprotocol=None):
            log.append("open")

        async def receive(self):
            await asyncio.sleep(30)

        async def close(self, code=1000):
            log.append(code)

    async def ensure(_acct):
        return "sock"

    async def connect(*a, **k):
        return Upstream()
    monkeypatch.setattr(gateway.agents, "ensure", ensure)
    monkeypatch.setattr(gateway, "unix_connect", connect)
    monkeypatch.setattr(gateway, "SESSION_LOOK", 0.01)

    async def run():
        t = asyncio.create_task(gateway._ws_relay(Browser(), "/api/term"))
        await asyncio.sleep(0.1)
        assert log == ["open"]
        {"password": lambda: box("ada", "another-password"), "logout": lambda: auth.end_all("ada"),
         "lucent": lambda: auth.end_lucent("https://lucent.test#7")}[how]()
        await asyncio.wait_for(t, 5)
    asyncio.run(run())
    assert log == ["open", "agent closed", 4401]


def test_lucent_ends_the_sessions_it_opened(box, monkeypatch):
    """Switched off in Lucent, signed out here (AUDIT M11)."""
    issuer = "https://lucent.test"
    pair = {"issuer": issuer, "client_id": "akari-1", "client_secret": "s", "ui_url": "http://testserver",
            "connector_secret_sha256": hashlib.sha256(b"conn").hexdigest()}
    monkeypatch.setattr(lucent, "pairing", lambda: pair)
    monkeypatch.setattr(accounts, "by_lucent", lambda sub: accounts.get("ada") if sub == f"{issuer}#7" else None)

    async def nothing(*a, **k):
        return {"id_token": "x"}
    monkeypatch.setattr(lucent, "_post", nothing)
    monkeypatch.setattr(lucent.agents, "ensure", nothing)
    monkeypatch.setattr(lucent, "verify_id_token", lambda *a: {"sub": "7", "email": "ada@lucent.test"})
    via = TestClient(gateway.app, headers=ORIGIN, follow_redirects=False)       # the real sign-in
    state = parse_qs(urlsplit(via.get("/auth/lucent").headers["location"]).query)["state"][0]
    via.get("/auth/lucent/callback", params={"code": "c", "state": state})
    own, other = browser("ada"), TestClient(gateway.app, headers=ORIGIN)
    other.cookies.set(auth.COOKIE, auth.start("bob", lucent=f"{issuer}#77").token)
    assert signed_in(via) == signed_in(own) == "ada" and signed_in(other) == "bob"

    url, h = "/lucent/v1/sessions/end", {"Authorization": "Bearer conn"}
    api = TestClient(gateway.app)                                               # Lucent: no cookie, no Origin
    assert api.post(url, json={"sub": "7"}).status_code == 401
    assert api.post(url, json={"sub": "7"}, headers={"Authorization": "Bearer no"}).status_code == 401
    for bad in ({}, {"sub": ""}, {"sub": 7}, ["7"]):
        assert api.post(url, json=bad, headers=h).status_code == 422
    assert signed_in(via) == "ada"
    assert api.post(url, json={"sub": "7"}, headers=h).json() == {"ended": 1}
    assert signed_in(via) is None and signed_in(own) == "ada" and signed_in(other) == "bob"
    assert api.post(url, json={"sub": "7"}, headers=h).json() == {"ended": 0}
