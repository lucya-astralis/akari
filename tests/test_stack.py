"""A stack (stack.py): several machines from one file, each plan merged from its parts."""
import pytest

from akari import plan, stack

STACK = '''
[common]
accounts = [{ name = "lucy", admin = true, ssh_keys = ["ssh-ed25519 AAAA lucy"] }]
firewall = { on = true }
machine = { timezone = "Europe/Berlin" }

[machines.atlas]
host = "atlas.local"
roles = ["desktop", "files"]
plan = "atlas.toml"
accounts = [{ name = "lucy", ssh_password = true }, { name = "fiona" }]

[machines.nova]
host = "192.168.1.31"
user = "lucy"
port = 2222
roles = ["container"]
firewall = { rules = [{ port = "25565", from = "lan" }] }
'''


@pytest.fixture()
def st(tmp_path):
    (tmp_path / "stack.toml").write_text(STACK)
    (tmp_path / "atlas.toml").write_text('[machine]\nkeyboard = "us"\n[roles]\nadd = ["container"]\n')
    return stack.read(tmp_path / "stack.toml")


def test_each_machine_gets_common_its_file_and_its_entry(st):
    atlas = stack.machine_plan(st, "atlas")
    assert atlas["machine"] == {"name": "atlas", "timezone": "Europe/Berlin", "keyboard": "us"}
    assert atlas["roles"]["add"] == ["container", "desktop", "files"]
    lucy = next(a for a in atlas["accounts"] if a["name"] == "lucy")
    assert lucy["admin"] is True and lucy["ssh_password"] is True and lucy["ssh_keys"]          # merged by name
    assert [a["name"] for a in atlas["accounts"]] == ["lucy", "fiona"]
    nova = stack.machine_plan(st, "nova")
    assert nova["firewall"] == {"on": True, "rules": [{"port": "25565", "from": "lan"}]} and nova["machine"]["name"] == "nova"
    assert plan.read(plan.write(nova)) == nova


def test_ssh_reaches_the_machine_as_written(st):
    m = st["machines"]["nova"]
    assert stack.ssh(m, tty=True)[:4] == ["ssh", "-t", "-p", "2222"] and stack.ssh(m)[-1] == "lucy@192.168.1.31"
    assert stack.is_local({"host": "local"}) and not stack.is_local(m)


def test_only_some_machines(st):
    assert stack.machines(st, ["nova"]) == ["nova"]
    with pytest.raises(stack.StackError, match="Nicht im Stack"):
        stack.machines(st, ["orion"])


@pytest.mark.parametrize("text,msg", [("[machines.a]\nroles = []", "host fehlt"), ("[common]\nhost = 'x'\n[machines.a]\nhost='y'", "Bauplan"),
                                       ("[machines.a]\nhost='y'\ncolour='red'", "unbekannt"), ("[common]\n", "Keine Rechner"), ("[stacks]\n", "Unbekannte")])
def test_bad_stacks(tmp_path, text, msg):
    f = tmp_path / "s.toml"
    f.write_text(text)
    with pytest.raises(stack.StackError, match=msg):
        stack.read(f)
