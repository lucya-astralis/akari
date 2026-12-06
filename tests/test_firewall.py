"""The firewall's container ports (firewall.py): Docker's published ports, each for whom it is meant."""
import pytest

from akari import dockersock, firewall, proxy


@pytest.fixture()
def fw(monkeypatch):
    monkeypatch.setattr(firewall, "role_ports", lambda: [])
    monkeypatch.setattr(proxy, "external_addresses", lambda: ["192.168.1.5/32"])

    def make(ports=None, default="lan"):
        s = firewall.load()
        s["on"] = True
        s["containers"] = firewall.check_containers({"default": default, "ports": ports or {}})
        return firewall.text(s)
    return make


def chain(text, name):
    part = text[text.index(f"chain {name} {{"):]
    return part[:part.index("\n  }")]


def test_container_ports_are_decided_before_dockers_own_rules(fw):
    out = fw()
    fwd = chain(out, "forward")
    assert "hook forward priority filter - 5" in fwd and "ct status dnat jump containers" in fwd and "ct state != new accept" in fwd
    c = chain(out, "containers")
    assert 'iifname "docker0" return' in c and 'iifname "br-*" return' in c
    assert "ip saddr @lan4 accept" in c and c.rstrip().endswith("drop")


def test_each_port_for_whom_it_is_meant(fw):
    c = chain(fw({"8080/tcp": "any", "5432/tcp": "closed", "9000/tcp": "proxy", "53/udp": "10.1.0.0/16"}), "containers")
    assert "meta l4proto tcp ct original proto-dst 8080 accept" in c
    assert "meta l4proto tcp ct original proto-dst 5432 drop" in c and "proto-dst 5432 accept" not in c
    assert "ip saddr 192.168.1.5/32 meta l4proto tcp ct original proto-dst 9000 accept" in c
    assert "ip saddr 10.1.0.0/16 meta l4proto udp ct original proto-dst 53 accept" in c
    # every port's own rules end in its drop, before the default can let it through
    assert c.index("proto-dst 9000 drop") < c.index("Container-Ports: Standard")


def test_closed_by_default_lets_nothing_new_through(fw):
    c = chain(fw(default="closed"), "containers")
    assert "Standard" not in c and c.rstrip().endswith("drop")


def test_open_ports_are_open_for_docker_proxy_too(fw):
    i = chain(fw({"8080/tcp": "any", "9000/tcp": "proxy", "5432/tcp": "closed"}), "input")
    assert 'tcp dport 8080 accept comment "Container"' in i and "ip saddr 192.168.1.5/32 tcp dport 9000 accept" in i and "5432" not in i


@pytest.mark.parametrize("c, words", [
    ({"default": "everyone"}, "Container-Port"),
    ({"default": "10.0.0.0/8"}, "Für neue"),
    ({"ports": {"http": "any"}}, "kein Port"),
    ({"ports": {"0/tcp": "any"}}, "kein Port"),
    ({"ports": {"80/sctp": "any"}}, "kein Port"),
    ({"ports": {"80/tcp": "anyone"}}, "Container-Port"),
])
def test_wrong_settings_are_refused(c, words):
    with pytest.raises(firewall.FirewallError, match=words):
        firewall.check_containers(c)


def test_the_list_shows_ports_reachable_from_outside_only(monkeypatch):
    rows = [{"Names": ["/web"], "Labels": {"com.docker.compose.project": "web"},
             "Ports": [{"PublicPort": 8080, "PrivatePort": 80, "Type": "tcp", "IP": "0.0.0.0"},
                       {"PublicPort": 8080, "PrivatePort": 80, "Type": "tcp", "IP": "::"}]},
            {"Names": ["/db"], "Labels": {}, "Ports": [{"PublicPort": 5432, "PrivatePort": 5432, "Type": "tcp", "IP": "127.0.0.1"},
                                                       {"PrivatePort": 6379, "Type": "tcp"}]}]
    monkeypatch.setattr(dockersock, "containers", lambda all_=False, project=None: rows)
    s = firewall.load()
    s["containers"] = {"default": "lan", "ports": {"8080/tcp": "proxy"}}
    out = firewall.container_ports(s)
    assert [(p["port"], p["from"], p["own"], p["stack"]) for p in out] == [("8080/tcp", "proxy", True, "web")]
