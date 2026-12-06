"""The VPN (vpn.py): what WireGuard is told, who gets which address, what is refused, and who is connected."""
import ipaddress

import pytest

from akari import outbox, roles, vpn

PUB = "x" * 43 + "="


def settings(**kw):
    return {**vpn.DEFAULT, "peers": [], **kw}


@pytest.fixture()
def no_lans(monkeypatch):
    monkeypatch.setattr(vpn, "lans", lambda: [ipaddress.ip_network("192.168.1.0/24")])


def test_the_machine_is_the_first_address_and_devices_follow(no_lans):
    s = settings(peers=[{"name": "a", "address": "10.8.0.2/32", "public_key": PUB, "route": "lan"}])
    assert str(vpn.server_address(s)) == "10.8.0.1/24"
    assert vpn.next_address(s) == "10.8.0.3/32"


def test_a_full_network_says_so():
    s = settings(subnet="10.8.0.0/30", peers=[{"name": "a", "address": "10.8.0.2/32", "public_key": PUB}])
    with pytest.raises(vpn.VpnError, match="kein Platz"):
        vpn.next_address(s)


def test_the_server_file_names_each_device_with_only_its_own_address():
    s = settings(port=51999, peers=[{"name": "Handy", "address": "10.8.0.2/32", "public_key": PUB, "route": "all"}])
    out = vpn.server_conf(s, "PRIVATE")
    assert "ListenPort = 51999" in out and "PrivateKey = PRIVATE" in out and "Address = 10.8.0.1/24" in out
    assert "# Handy\n[Peer]\nPublicKey = " + PUB + "\nAllowedIPs = 10.8.0.2/32" in out
    assert "PostUp = /usr/lib/akari/vpn-nat up akari0 10.8.0.0/24" in out


def test_a_device_for_the_home_network_routes_only_there(no_lans):
    s = settings(endpoint="heim.example.org", dns="192.168.1.1")
    peer = {"name": "Laptop", "address": "10.8.0.2/32", "route": "lan"}
    out = vpn.client_conf(s, peer, "DEVKEY", PUB)
    assert "AllowedIPs = 10.8.0.0/24, 192.168.1.0/24" in out and "Endpoint = heim.example.org:51820" in out
    assert "DNS = 192.168.1.1" in out and "PrivateKey = DEVKEY" in out
    assert "0.0.0.0/0" in vpn.client_conf(s, {**peer, "route": "all"}, "DEVKEY", PUB)


def test_an_ipv6_endpoint_gets_brackets(no_lans):
    out = vpn.client_conf(settings(endpoint="2001:db8::1"), {"name": "x", "address": "10.8.0.2/32", "route": "lan"}, "K", PUB)
    assert "Endpoint = [2001:db8::1]:51820" in out


@pytest.mark.parametrize("new,msg", [({"port": 80}, "Port"), ({"port": "x"}, "Port"), ({"endpoint": "heim.example.org:51820"}, "ohne Port"),
                                     ({"dns": "router"}, "DNS"), ({"subnet": "8.8.8.0/24"}, "privates"), ({"subnet": "192.168.1.0/24"}, "schon")])
def test_what_is_not_set(no_lans, new, msg):
    with pytest.raises(vpn.VpnError, match=msg):
        vpn.check_settings(new, settings())


def test_the_network_stays_while_devices_use_it(no_lans):
    s = settings(peers=[{"name": "a", "address": "10.8.0.2/32", "public_key": PUB}])
    with pytest.raises(vpn.VpnError, match="kein Gerät"):
        vpn.check_settings({"subnet": "10.9.0.0/24"}, s)
    assert vpn.check_settings({"endpoint": " Heim.Example.org ", "port": "51821"}, s)["endpoint"] == "heim.example.org"


def test_who_is_connected_comes_from_wg_dump():
    raw = "PRIV\tPUB\t51820\toff\n" \
          f"{PUB}\t(none)\t203.0.113.7:4500\t10.8.0.2/32\t1000\t2048\t4096\t25\n" \
          "other=\t(none)\t(none)\t10.8.0.3/32\t0\t0\t0\toff\n"
    d = vpn.parse_dump(raw, now=1100)
    assert d[PUB] == {"endpoint": "203.0.113.7:4500", "handshake": 1000, "online": True, "rx": 2048, "tx": 4096}
    assert d["other="]["online"] is False and d["other="]["handshake"] is None
    assert vpn.parse_dump(raw, now=1000 + vpn.FRESH + 1)[PUB]["online"] is False


def test_the_role_is_built_and_its_port_is_the_vpns(monkeypatch):
    assert not roles.BY_ID["vpn"].get("soon")
    assert roles.command("vpn", "add")[-1] == "akari-role-vpn"
    assert roles.command("vpn", "remove")[-3:] == ["akari-role-vpn", "wireguard-tools", "qrencode"]
    monkeypatch.setattr(vpn, "port", lambda: 51999)
    monkeypatch.setattr(roles, "_installed", lambda names: {n: False for n in names})
    monkeypatch.setattr(roles, "_active", lambda units: {u: "inactive" for u in units})
    monkeypatch.setattr(roles.host, "running", lambda: None)
    assert next(r for r in roles.roles() if r["id"] == "vpn")["ports"] == ["51999/udp"]


def test_adding_a_device_keeps_only_its_public_key(tmp_path, monkeypatch, no_lans):
    monkeypatch.setattr(vpn, "STORE", tmp_path / "vpn.json")
    monkeypatch.setattr(vpn, "installed", lambda: True)
    monkeypatch.setattr(vpn, "apply", lambda s, restart=False: None)
    monkeypatch.setattr(vpn, "genkey", lambda: ("DEVICEPRIVATE", PUB))
    monkeypatch.setattr(vpn, "server_key", lambda: ("SERVERPRIVATE", "SERVERPUB="))
    monkeypatch.setattr(vpn, "qr_svg", lambda text: "<svg/>")
    monkeypatch.setattr(outbox, "PAIRING", tmp_path / "unpaired.json")
    made = vpn.add("Handy", "all", "lucy")
    assert "PrivateKey = DEVICEPRIVATE" in made["conf"] and made["endpoint_missing"] is True
    stored = (tmp_path / "vpn.json").read_text()
    assert "DEVICEPRIVATE" not in stored and PUB in stored and '"route": "all"' in stored
    with pytest.raises(vpn.VpnError, match="schon"):
        vpn.add("handy")
    vpn.remove("Handy")
    assert vpn.load()["peers"] == []
