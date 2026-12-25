"""The Lucent connector: who may ask, whose ID token counts, who makes the first account."""
import base64
import hashlib
import hmac
import json
import time
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from akari import accounts, lucent

SECRET = "connector-secret-for-tests-0123456789"
PAIRING = {"issuer": "https://lucent.test", "lucent_url": "https://lucent.test", "tool_id": 6,
           "client_id": "akari-test", "client_secret": "client-secret-for-tests",
           "connector_secret_sha256": hashlib.sha256(SECRET.encode()).hexdigest(),
           "ui_url": "https://akari.test", "base_url": "https://akari.test", "paired_at": 1795000000}


@pytest.fixture()
def paired(tmp_path, monkeypatch):
    f = tmp_path / "lucent.json"
    f.write_text(json.dumps(PAIRING))
    monkeypatch.setattr(lucent, "FILE", f)
    return f


@pytest.fixture()
def client():
    app = FastAPI()
    app.include_router(lucent.router)
    return TestClient(app)


def bearer(secret=SECRET):
    return {"Authorization": f"Bearer {secret}"}


# ---- who may ask ---------------------------------------------------------------------------
def test_an_unpaired_akari_answers_404(client, tmp_path, monkeypatch):
    monkeypatch.setattr(lucent, "FILE", tmp_path / "none.json")
    assert client.get("/lucent/v1/manifest", headers=bearer()).status_code == 404


@pytest.mark.parametrize("headers", [{}, bearer("wrong"), {"Authorization": SECRET}])
def test_only_the_connector_secret_opens_the_api(client, paired, headers):
    assert client.get("/lucent/v1/manifest", headers=headers).status_code == 401


def test_the_manifest_names_akari_and_its_pages(client, paired):
    m = client.get("/lucent/v1/manifest", headers=bearer()).json()
    assert m["kind"] == "akari" and m["contract"] == 1 and m["ui_url"] == "https://akari.test"
    assert [p["id"] for p in m["pages"]] == ["uebersicht", "stacks", "rollen", "dienste", "vpn", "konten", "system"]
    assert "server.role_added" in m["events"]["emits"] and any(a["id"] == "restart-failed" for a in m["actions"])
    assert m["icon"].startswith("<svg") and "class=" not in m["icon"]
    assert m["provides"] == ["machine"]


def test_the_machine_says_how_it_is_only_to_lucent(client, paired, monkeypatch):
    from akari import dockersock, host, machine, services
    monkeypatch.setattr(machine, "_last", None)
    monkeypatch.setattr(services, "failed", lambda: ["nginx.service"])
    monkeypatch.setattr(host, "upgradable", lambda: [{"name": "a"}, {"name": "b"}])
    monkeypatch.setattr(dockersock, "available", lambda: True)
    monkeypatch.setattr(dockersock, "containers", lambda: [{
        "Names": ["/web-1"], "Image": "nginx", "State": "running", "Status": "Up 2 hours (unhealthy)",
        "Labels": {"com.docker.compose.project": "web"}, "Ports": [{"PublicPort": 80, "PrivatePort": 80}, {"PrivatePort": 443}]}])
    assert client.get("/lucent/v1/machine").status_code == 401
    r = client.get("/lucent/v1/machine", headers=bearer()).json()
    assert r["failed"] == ["nginx.service"] and r["updates"] == 2 and 0 <= r["cpu"]["percent"] <= 100
    assert r["mem"]["total"] >= r["mem"]["used"] > 0 and r["disks"][0]["total"] > 0 and r["uptime"] > 0
    assert r["containers"] == [{"name": "web-1", "image": "nginx", "state": "running", "health": "unhealthy", "stack": "web", "ports": [80]}]

    def silent():
        raise dockersock.DockerUnavailable("x")
    monkeypatch.setattr(dockersock, "containers", silent)
    r = client.get("/lucent/v1/machine", headers=bearer()).json()
    assert r["docker"] == "silent" and r["containers"] is None      # not known, which is not "none"


# ---- ID tokens -----------------------------------------------------------------------------
def b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def token(claims: dict, secret=PAIRING["client_secret"], alg="HS256") -> str:
    head = b64u(json.dumps({"alg": alg, "typ": "JWT"}).encode())
    body = b64u(json.dumps(claims).encode())
    sig = b64u(hmac.new(secret.encode(), f"{head}.{body}".encode(), hashlib.sha256).digest())
    return f"{head}.{body}.{sig}"


def good(**over):
    now = int(time.time())
    return {"iss": PAIRING["issuer"], "aud": PAIRING["client_id"], "sub": "7", "email": "a@lucent.test",
            "iat": now, "exp": now + 300, "nonce": "n-1", **over}


def test_a_good_id_token_names_its_person():
    assert lucent.verify_id_token(token(good()), PAIRING, "n-1")["sub"] == "7"


@pytest.mark.parametrize("claims, nonce, secret", [
    (good(iss="https://other.test"), "n-1", None),
    (good(aud="someone-else"), "n-1", None),
    (good(exp=int(time.time()) - 3600), "n-1", None),
    (good(iat=int(time.time()) + 3600), "n-1", None),
    (good(), "n-2", None),
    (good(sub=""), "n-1", None),
    (good(), "n-1", "a-guessed-secret"),
])
def test_a_bad_id_token_is_refused(claims, nonce, secret):
    with pytest.raises(lucent.LucentError):
        lucent.verify_id_token(token(claims, secret or PAIRING["client_secret"]), PAIRING, nonce)


def test_only_hs256_is_taken():
    with pytest.raises(lucent.LucentError):
        lucent.verify_id_token(token(good(), alg="none"), PAIRING, "n-1")


# ---- the first account, and the ones after it -------------------------------------------------
NEW = {"values": {"name": "lucya", "fullname": "Lucya", "password": "lang-genug-123"}}


@pytest.fixture()
def made(monkeypatch):
    """accounts without root: create and link are recorded, not done."""
    log = []
    monkeypatch.setattr(accounts, "create", lambda name, full, pw, admin=False: log.append(("create", name, admin))
                        or SimpleNamespace(name=name))
    monkeypatch.setattr(accounts, "set_lucent", lambda name, sub, email=None: log.append(("link", name, sub, email)))
    return log


def test_lucent_makes_the_first_account_and_links_it(client, paired, made, monkeypatch):
    monkeypatch.setattr(accounts, "needs_setup", lambda: True)
    r = client.post("/lucent/v1/pages/konten/do/neu", headers=bearer(),
                    json={**NEW, "by": {"sub": "7", "email": "a@lucent.test", "name": "A"}})
    assert r.status_code == 200, r.text
    assert made == [("create", "lucya", True), ("link", "lucya", "https://lucent.test#7", "a@lucent.test")]


def test_the_first_account_needs_a_person(client, paired, made, monkeypatch):
    monkeypatch.setattr(accounts, "needs_setup", lambda: True)
    r = client.post("/lucent/v1/pages/konten/do/neu", headers=bearer(), json={**NEW, "by": "lucent:a@lucent.test"})
    assert r.status_code == 403 and made == []


def test_after_the_first_only_a_linked_admin_may_write(client, paired, made, monkeypatch):
    monkeypatch.setattr(accounts, "needs_setup", lambda: False)
    monkeypatch.setattr(accounts, "by_lucent", lambda sub: None)
    r = client.post("/lucent/v1/pages/konten/do/neu", headers=bearer(),
                    json={**NEW, "by": {"sub": "7", "email": "a@lucent.test"}})
    assert r.status_code == 403 and made == []
    monkeypatch.setattr(accounts, "by_lucent", lambda sub: SimpleNamespace(name="ada", admin=False))
    r = client.post("/lucent/v1/pages/konten/do/neu", headers=bearer(),
                    json={**NEW, "by": {"sub": "7", "email": "a@lucent.test"}})
    assert r.status_code == 403 and made == []


# ---- roles, services, VPN, events ----------------------------------------------------------
ADMIN = {"sub": "p1", "email": "ada@example.org"}


@pytest.fixture()
def admin(monkeypatch):
    monkeypatch.setattr(accounts, "needs_setup", lambda: False)
    monkeypatch.setattr(accounts, "by_lucent", lambda sub: SimpleNamespace(name="ada", admin=True))


def test_roles_are_added_from_lucent_only_by_a_linked_admin(client, paired, monkeypatch):
    calls = []
    monkeypatch.setattr(lucent.roles, "change", lambda rid, action: calls.append((rid, action)))
    monkeypatch.setattr(accounts, "needs_setup", lambda: False)
    monkeypatch.setattr(accounts, "by_lucent", lambda sub: None)
    body = {"values": {"role": "vpn"}, "by": ADMIN}
    assert client.post("/lucent/v1/pages/rollen/do/hinzufuegen", json=body, headers=bearer()).status_code == 403
    monkeypatch.setattr(accounts, "by_lucent", lambda sub: SimpleNamespace(name="ada", admin=True))
    r = client.post("/lucent/v1/pages/rollen/do/hinzufuegen", json=body, headers=bearer())
    assert r.status_code == 200 and "VPN" in r.json()["notice"] and calls == [("vpn", "add")]


def test_a_role_that_cannot_be_changed_says_why(client, paired, admin, monkeypatch):
    def refuse(rid, action):
        raise lucent.roles.RoleError("Diese Rolle kommt noch.")
    monkeypatch.setattr(lucent.roles, "change", refuse)
    r = client.post("/lucent/v1/pages/rollen/do/hinzufuegen", json={"values": {"role": "gaming"}, "by": ADMIN}, headers=bearer())
    assert r.status_code == 422 and r.json()["detail"] == "Diese Rolle kommt noch."


def test_the_roles_page_offers_what_fits_each_state(client, paired, monkeypatch):
    monkeypatch.setattr(lucent.roles, "roles", lambda: [
        {**lucent.roles.BY_ID["files"], "state": "installed", "adopted": False, "services": [{"name": "smbd.service", "active": "active"}]},
        {**lucent.roles.BY_ID["vpn"], "state": "absent", "adopted": False, "services": []},
        {**lucent.roles.BY_ID["gaming"], "state": "soon"}])
    monkeypatch.setattr(lucent.host, "updates", lambda: {"running": None, "last": None, "log": []})
    cards = client.get("/lucent/v1/pages/rollen", headers=bearer()).json()["sections"][0]["items"]
    acts = {c["title"]: [a["id"] for a in c["actions"]] for c in cards}
    assert acts == {"Dateiserver": ["entfernen"], "VPN": ["hinzufuegen"], "Spieleserver": []}


def test_a_new_device_from_lucent_is_downloaded_once(client, paired, admin, monkeypatch):
    lucent._fresh.clear()
    monkeypatch.setattr(lucent.vpn, "add", lambda name, route, by: {"peer": {"name": name}, "conf": "[Interface]\nPrivateKey = K\n",
                                                                    "endpoint_missing": False})
    r = client.post("/lucent/v1/pages/vpn/do/neu", json={"values": {"name": "Handy", "route": "lan"}, "by": ADMIN}, headers=bearer())
    assert r.status_code == 200 and "Handy" in r.json()["notice"]
    token = next(iter(lucent._fresh))
    got = client.get(f"/lucent/v1/pages/vpn/download/conf/{token}", headers=bearer())
    assert got.status_code == 200 and "PrivateKey = K" in got.text and got.headers["content-type"].startswith("text/plain")
    assert client.get(f"/lucent/v1/pages/vpn/download/conf/{token}", headers=bearer()).status_code == 404


def test_events_come_from_the_outbox_and_failed_services_are_one(client, paired, tmp_path, monkeypatch):
    from akari import outbox
    monkeypatch.setattr(outbox, "FILE", tmp_path / "events.json")
    monkeypatch.setattr(outbox, "PAIRING", paired)
    monkeypatch.setattr(lucent.host, "running", lambda: None)
    monkeypatch.setattr(lucent.host, "_state", lambda: {})
    failed = []
    monkeypatch.setattr(lucent.services, "failed", lambda: list(failed))
    assert client.get("/lucent/v1/events?after=0", headers=bearer()).json() == {"events": []}     # the first look only remembers
    failed.append("smbd.service")
    ev = client.get("/lucent/v1/events?after=0", headers=bearer()).json()["events"]
    assert [(e["seq"], e["type"], e["subject"]) for e in ev] == [(1, "service.failed", "smbd.service")]
    failed.clear()
    ev = client.get("/lucent/v1/events?after=1", headers=bearer()).json()["events"]
    assert [e["type"] for e in ev] == ["service.recovered"]


# ---- actions of the manifest (AUDIT M9) -------------------------------------------------------
@pytest.mark.parametrize("aid", ["logout-all", "updates", "restart-failed"])
def test_actions_need_a_linked_admin(client, paired, monkeypatch, aid):
    done = []

    async def stop(uid):
        done.append("stop")
    people = [SimpleNamespace(name="ada", uid=1000, admin=True, lucent_email="ada@example.org")]
    monkeypatch.setattr(accounts, "all", lambda: people)
    monkeypatch.setattr(lucent.agents, "running", lambda uid: True)
    monkeypatch.setattr(lucent.agents, "stop", stop)
    monkeypatch.setattr(lucent.host, "upgradable", lambda: ["bash"])
    monkeypatch.setattr(lucent.host, "start", lambda what: done.append(what))
    monkeypatch.setattr(lucent.services, "failed", lambda: ["x.service"])
    monkeypatch.setattr(lucent.services, "act", lambda name, what: done.append(what))
    asked = []

    def post(**body):
        return client.post(f"/lucent/v1/actions/{aid}", json={"by": "lucent:ada@example.org", **body}, headers=bearer())
    monkeypatch.setattr(accounts, "by_lucent", lambda sub: asked.append(sub))
    r = post()                                                       # only the e-mail: not enough, though it is an admin's
    assert r.status_code == 403 and "Lucent aktualisieren" in r.json()["detail"]
    assert post(person={"email": "ada@example.org"}).status_code == 403
    assert post(person=ADMIN).status_code == 403                     # linked to nobody
    monkeypatch.setattr(accounts, "by_lucent", lambda sub: SimpleNamespace(name="kim", admin=False))
    assert post(person=ADMIN).status_code == 403
    assert done == [] and asked == ["https://lucent.test#p1"]
    monkeypatch.setattr(accounts, "by_lucent", lambda sub: people[0])
    r = post(person=ADMIN)
    assert r.status_code == 200 and r.json()["ok"] and len(done) == 1


# ---- stacks ---------------------------------------------------------------------------------
def test_a_stack_from_lucent_with_dangers_is_refused_and_not_written(client, paired, admin, tmp_path, monkeypatch):
    from akari import stacks
    monkeypatch.setattr(stacks, "ROOT", tmp_path / "stacks")
    monkeypatch.setattr(stacks, "STORE", tmp_path / "stacks.json")
    danger = [{"level": "danger", "service": "app", "text": "läuft privilegiert", "key": "app:privileged"}]
    monkeypatch.setattr(stacks, "check", lambda *a, **k: {"findings": danger, "fingerprint": stacks.fingerprint(danger), "services": ["app"]})
    body = {"values": {"name": "web", "compose": "services: {}", "env": ""}, "by": ADMIN}
    r = client.post("/lucent/v1/pages/stacks/do/neu", json=body, headers=bearer())
    assert r.status_code == 422 and "nur auf dem Rechner selbst" in r.json()["detail"] and "privilegiert" in r.json()["detail"]
    assert not (tmp_path / "stacks" / "web").exists()
    monkeypatch.setattr(stacks, "check", lambda *a, **k: {"findings": [], "fingerprint": stacks.fingerprint([]), "services": ["app"]})
    r = client.post("/lucent/v1/pages/stacks/do/neu", json=body, headers=bearer())
    assert r.status_code == 200 and "web" in r.json()["notice"] and (tmp_path / "stacks" / "web" / "compose.yaml").exists()


def test_stack_jobs_from_lucent_need_a_linked_admin(client, paired, monkeypatch):
    from akari import stacks
    started = []
    monkeypatch.setattr(stacks, "start", lambda name, action, arg="", by="": started.append((name, action, by)))
    monkeypatch.setattr(accounts, "needs_setup", lambda: False)
    monkeypatch.setattr(accounts, "by_lucent", lambda sub: None)
    body = {"values": {"name": "web"}, "by": ADMIN}
    assert client.post("/lucent/v1/pages/stacks/do/aktualisieren", json=body, headers=bearer()).status_code == 403
    monkeypatch.setattr(accounts, "by_lucent", lambda sub: SimpleNamespace(name="ada", admin=True))
    r = client.post("/lucent/v1/pages/stacks/do/aktualisieren", json=body, headers=bearer())
    assert r.status_code == 200 and started == [("web", "update", "ada (Lucent)")]
