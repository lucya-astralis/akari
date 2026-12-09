"""The fleet (fleet.py): pairing by a code of both keys, and only akari for the leader's key."""
import pytest

from akari import fleet

LEADER = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOrWzW1ZbFq8l9J5r0n2b2Kc4V1m4q7lB3c1a6m8m0aZ akari-fleet@atlas"
HOST = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIJm1k2b3c4d5e6f7g8h9i0j1k2l3m4n5o6p7q8r9s0t1"


@pytest.fixture()
def leader(tmp_path, monkeypatch):
    monkeypatch.setattr(fleet, "DIR", tmp_path / "fleet")
    monkeypatch.setattr(fleet, "KNOWN", tmp_path / "fleet" / "known_hosts")
    monkeypatch.setattr(fleet, "REQUESTS", tmp_path / "fleet" / "requests.json")
    monkeypatch.setattr(fleet, "MEMBERS", tmp_path / "fleet.json")
    monkeypatch.setattr(fleet, "key", lambda: LEADER)


def test_both_sides_show_the_same_code_only_with_the_same_keys():
    c = fleet.code(LEADER, HOST)
    assert len(c) == 7 and c[3] == " " and c == fleet.code(LEADER, HOST)
    assert c != fleet.code(LEADER, HOST.replace("Jm1", "Jm2"))


def test_a_request_waits_until_it_is_accepted(leader):
    r = fleet.ask_to_join("nova", "192.168.1.31", 22, HOST)
    assert r["code"] == fleet.code(LEADER, HOST) and fleet.members() == []
    m = fleet.accept(r["code"].replace(" ", ""))
    assert m["name"] == "nova" and fleet.requests() == []
    assert fleet.KNOWN.read_text().strip() == f"192.168.1.31 {HOST}"
    fleet.ask_to_join("orion", "10.0.0.9", 2222, HOST)
    fleet.accept(fleet.requests()[0]["id"])
    assert f"[10.0.0.9]:2222 {HOST}" in fleet.KNOWN.read_text()
    fleet.remove("nova")
    assert [m["name"] for m in fleet.members()] == ["orion"]


def test_a_waiting_request_is_not_replaced_by_another_key(leader):
    fleet.ask_to_join("nova", "192.168.1.31", 22, HOST)
    other = "ssh-ed25519 " + "B" * 68
    with pytest.raises(fleet.FleetError, match="anderen Schlüssel"):
        fleet.ask_to_join("nova", "10.6.6.6", 22, other)
    fleet.ask_to_join("nova", "192.168.1.31", 22, HOST)          # the same machine asking again is fine
    assert [(r["host"], r["host_key"]) for r in fleet.requests()] == [("192.168.1.31", HOST)]


@pytest.mark.parametrize("name,host,key,msg", [("Nova!", "h", HOST, "Name"), ("nova", "h; rm", HOST, "Adresse"), ("nova", "h", "ssh-rsa AAAA", "ed25519"),
                                               ("nova", "h\n", HOST, "Adresse")])
def test_bad_requests(leader, name, host, key, msg):
    with pytest.raises(fleet.FleetError, match=msg):
        fleet.ask_to_join(name, host, 22, key)


def test_the_leaders_key_runs_akari_only(monkeypatch):
    ran = []
    monkeypatch.setattr(fleet.os, "execvp", lambda f, a: ran.append(a))
    assert fleet.shell("bash -c id") == 2 and fleet.shell("akari reboot") == 2 and fleet.shell("") == 2
    fleet.shell("akari status --json")
    assert ran == [["sudo", "-n", "/usr/bin/akari", "status", "--json"]]
    fleet.shell("akari plan apply - -y; rm -rf /")                   # one command, no shell: ; is just a word
    assert ran[-1][:5] == ["sudo", "-n", "/usr/bin/akari", "plan", "apply"] and "rm" in ran[-1]
