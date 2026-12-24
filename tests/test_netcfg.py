"""The network and the firewall, changed safely (netcfg.py, firewall.py): what a restart does to a change
nobody kept."""
import json
import time

import pytest

from akari import firewall, netcfg

@pytest.fixture()
def machine(tmp_path, monkeypatch):
    """Files of its own, and every command only noted."""
    ran = []
    for mod in (netcfg, firewall):
        monkeypatch.setattr(mod, "PENDING", tmp_path / f"{mod.__name__}.pending")
        monkeypatch.setattr(mod, "_run", lambda *c, **k: ran.append(c))
    monkeypatch.setattr(netcfg, "_as_unit", lambda *c, **k: ran.append(c))
    monkeypatch.setattr(netcfg, "NETWORKD", tmp_path)
    monkeypatch.setattr(netcfg, "IFUPDOWN", tmp_path / "interfaces")
    monkeypatch.setattr(firewall, "STORE", tmp_path / "firewall.json")
    monkeypatch.setattr(firewall, "role_ports", lambda: [])
    monkeypatch.setattr(firewall, "_load_nft", lambda text: ran.append(("nft", text)))
    return ran


def _reboot(monkeypatch):
    monkeypatch.setattr(netcfg, "boot_id", lambda: "the next one")
    monkeypatch.setattr(firewall, "boot_id", lambda: "the next one")


def test_a_firewall_change_nobody_kept_goes_back_at_the_next_start(machine, monkeypatch):
    firewall._store({**firewall.load(), "on": True})
    firewall.change({"rules": [{"port": "8080", "from": "any"}]})
    assert firewall.load()["rules"] and firewall.pending()
    machine.clear()
    _reboot(monkeypatch)
    firewall.main()
    assert firewall.load()["rules"] == [] and firewall.load()["on"] and firewall.pending() is None
    loaded = [c[1] for c in machine if c[0] == "nft"]
    assert len(loaded) == 1 and "policy drop" in loaded[0] and "8080" not in loaded[0]      # up, and as before


def test_the_waiting_change_is_left_alone_while_the_machine_runs(machine):
    firewall._store({**firewall.load(), "on": True})
    firewall.change({"ping": False})
    machine.clear()
    firewall.main()
    assert machine == [] and firewall.pending() and firewall.load()["ping"] is False


def test_a_change_from_before_the_update_goes_back_once_its_time_is_over(machine):
    old = {**firewall.load(), "on": True}
    p = {"old": old, "new": old, "until": time.time() + 60}
    firewall.PENDING.write_text(json.dumps(p))
    firewall.refresh()
    assert machine == []
    firewall.PENDING.write_text(json.dumps({**p, "until": time.time() - 5}))
    firewall.refresh()
    assert [c[0] for c in machine][0] == "nft" and firewall.pending() is None


def test_a_network_nobody_kept_goes_back_before_the_network_comes_up(machine, monkeypatch):
    netcfg.IFUPDOWN.write_text("iface eth0 inet dhcp\n")
    f = netcfg.file_for("eth0")
    monkeypatch.setattr(netcfg, "check", lambda port, s: s)
    monkeypatch.setattr(netcfg, "resolver", lambda: "resolved")
    netcfg.change("eth0", {"mode": "static", "address": "10.9.9.9/24", "gateway": "", "dns": []})
    assert f.exists() and netcfg.IFUPDOWN.read_text().startswith("#akari#")
    firewall.main()
    assert f.exists()                                     # the same start: it still waits
    _reboot(monkeypatch)
    machine.clear()
    firewall.main()
    assert not f.exists() and netcfg.IFUPDOWN.read_text() == "iface eth0 inet dhcp\n" and netcfg.pending() is None
    assert machine == []                                  # only files: the network is not up yet
