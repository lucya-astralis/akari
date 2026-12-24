"""The network and the firewall, changed safely (netcfg.py, firewall.py): what a restart does to a change
nobody kept, and what counts as an address."""
import json
import time

import pytest

from akari import firewall, netcfg, proxy, vpn

EVIL = "fe80::1%x\nPostUp = touch /tmp/x\n"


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


@pytest.mark.parametrize("v", ["192.168.1.0/24", "fd00::1", "fe80::1%eth0", "10.0.0.1/255.255.255.0"])
def test_addresses_as_people_write_them(v):
    assert netcfg.plain(f" {v} ") == v


@pytest.mark.parametrize("v", [EVIL, "fe80::1%a b", "fe80::%x; flush ruleset/64", "", None, "fe80::1%"])
def test_nothing_else_passes_as_an_address(v):
    with pytest.raises(ValueError):
        netcfg.plain(v)


def test_no_line_break_reaches_a_configuration_file(monkeypatch):
    monkeypatch.setattr(vpn, "lans", lambda: [])
    net = "fe80::%x accept\n    tcp dport 1 accept #/64"
    for call in (lambda: vpn.check_settings({"dns": EVIL}, dict(vpn.DEFAULT)), lambda: vpn.check_settings({"endpoint": EVIL}, dict(vpn.DEFAULT)),
                 lambda: firewall.check_rule({"port": "80", "from": net}), lambda: firewall.check_containers({"ports": {"80/tcp": net}}),
                 lambda: proxy.check_external({"on": True, "addresses": [net]}),
                 lambda: netcfg.check("lo", {"mode": "dhcp", "dns": [EVIL]}),
                 lambda: netcfg.check("lo", {"mode": "static", "address": "fe80::1%x\n[Route]\n/64"})):
        with pytest.raises(ValueError):
            call()
