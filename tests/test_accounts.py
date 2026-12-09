"""Account names: what Linux and Akari both accept."""
import pytest

from akari import accounts


@pytest.mark.parametrize("name", ["ada", "lucya", "a1", "dev-ops", "max_mustermann", "a" * 32])
def test_good_names(name):
    assert accounts.NAME_RE.match(name)


@pytest.mark.parametrize("name", ["", "a", "Ada", "1ada", "-ada", "ad a", "ada.b", "a" * 33, "ädä", "ada\n"])
def test_bad_names(name):
    assert not accounts.NAME_RE.match(name)          # as the code asks


# ---------- the login's brake (auth.py) ----------

def test_tries_sent_at_once_each_count_before_the_password_is_checked(monkeypatch):
    from akari import auth
    monkeypatch.setattr(auth, "_fails", {})
    waits = [auth.attempt("ada|10.0.0.9") for _ in range(7)]        # seven requests in flight, none answered yet
    assert waits[:5] == [0.0] * 5 and waits[5] > 0 and waits[6] > waits[5]
    auth.succeeded("ada|10.0.0.9")
    assert auth.attempt("ada|10.0.0.9") == 0.0


def test_the_brake_remembers_only_so_many_names(monkeypatch):
    from akari import auth
    monkeypatch.setattr(auth, "_fails", {})
    monkeypatch.setattr(auth, "MAX_KEYS", 50)
    for i in range(500):
        auth.failed(f"name{i}|1.2.3.4")
    assert len(auth._fails) <= 50 and "name499|1.2.3.4" in auth._fails


# ---------- the accounts, kept (accounts.all) ----------

def test_accounts_are_read_once_until_something_changes(monkeypatch, tmp_path):
    import grp
    import pwd
    from akari import accounts
    reads = []
    users = [pwd.struct_passwd(("ada", "x", 1000, 1000, "Ada", "/home/ada", "/bin/zsh"))]
    monkeypatch.setattr(pwd, "getpwall", lambda: reads.append(1) or list(users))
    monkeypatch.setattr(grp, "getgrnam", lambda n: (_ for _ in ()).throw(KeyError(n)))
    monkeypatch.setattr(accounts, "_locked", lambda: set())
    monkeypatch.setattr(accounts, "FILE", tmp_path / "accounts.json")
    for _ in range(20):
        assert [a.name for a in accounts.all()] == ["ada"]
    assert len(reads) == 1
    users.append(pwd.struct_passwd(("bob", "x", 1001, 1001, "Bob", "/home/bob", "/bin/zsh")))
    accounts.set_avatar("ada", 7)                                   # Akari changed something: read again
    assert [a.name for a in accounts.all()] == ["ada", "bob"] and accounts.get("ada").avatar == 7
