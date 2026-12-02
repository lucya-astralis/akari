"""The machine's plan (plan.py): written and read back, and what applying it would change."""
import pytest

from akari import plan

NOW = {
    "machine": {"name": "atlas", "timezone": "Europe/Berlin", "keyboard": "de"},
    "roles": {"add": ["desktop", "container"]},
    "accounts": [{"name": "lucy", "fullname": "Lucy", "admin": True, "ssh_password": False, "ssh_keys": ["ssh-ed25519 AAAA lucy@laptop"]}],
    "firewall": {"on": True, "ping": True, "ssh": True, "rules": [{"port": "25565/tcp", "from": "lan", "comment": "Minecraft"}]},
    "updates": {"auto": True},
}


@pytest.fixture()
def machine(monkeypatch):
    from akari import shares
    monkeypatch.setattr(plan, "export", lambda: {k: (v.copy() if isinstance(v, dict) else list(v)) for k, v in NOW.items()})
    monkeypatch.setattr(shares, "load", lambda: [])


def test_written_and_read_back_is_the_same():
    assert plan.read(plan.write(NOW)) == NOW
    assert 'keyboard = "de"' in plan.write(NOW) and "[[accounts]]" in plan.write(NOW)


def test_the_plan_of_the_machine_itself_changes_nothing(machine):
    assert plan.steps(plan.read(plan.write(NOW))) == []


def test_what_differs_becomes_steps_in_order(machine):
    want = plan.read(plan.write(NOW))
    want["machine"]["timezone"] = "Europe/Vienna"
    want["roles"]["add"].append("files")
    want["accounts"].append({"name": "fiona", "admin": False})
    want["firewall"]["rules"] = []
    want["updates"]["auto"] = False
    steps = plan.steps(want)
    assert [s.area for s in steps] == ["machine", "roles", "accounts", "firewall", "updates"]
    assert "Europe/Vienna" in steps[0].what and steps[1].kind == "add" and steps[3].waits == "firewall"


def test_nothing_goes_because_it_is_missing(machine):
    assert plan.steps({"machine": {"name": "atlas"}}) == []          # no accounts, no roles listed: none taken away


def test_a_new_account_without_a_terminal_is_refused(machine):
    st = plan.steps({"accounts": [{"name": "fiona"}]})
    with pytest.raises(plan.PlanError, match="Passwort"):
        st[0].run()


@pytest.mark.parametrize("text,msg", [("[nope]\na = 1", "Unbekannte"), ("[machine\nname=", "TOML"), ("accounts = 3", "Liste")])
def test_bad_plans_are_refused(text, msg):
    with pytest.raises(plan.PlanError, match=msg):
        plan.read(text)


def test_unknown_roles_are_refused(machine):
    with pytest.raises(plan.PlanError, match="Rolle"):
        plan.steps({"roles": {"add": ["teleporter"]}})
