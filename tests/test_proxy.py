"""Web addresses (proxy.py): what a name may lead to, what Caddy is told, and the reverse proxy elsewhere."""
import pytest

from akari import proxy


def s(sites=(), on=False, addresses=()):
    return {"sites": list(sites), "external": {"on": on, "addresses": list(addresses)}}


@pytest.mark.parametrize("site, words", [
    ({"host": "https://x.org", "port": 8080}, "Ein Name"),
    ({"host": "x.org/path", "port": 8080}, "Ein Name"),
    ({"host": "192.168.1.5", "port": 8080}, "Ein Name"),
    ({"host": "x.org", "port": 8130}, "gehört Akari"),
    ({"host": "x.org", "port": 8131}, "gehört Akari"),
    ({"host": "x.org", "port": 443}, "gehört Akari"),
    ({"host": "x.org", "port": 70000}, "gehört Akari"),
    ({"host": "nas.heim.lan", "port": 8080, "tls": "public"}, "kein öffentliches"),
    ({"host": "x.org", "port": 8080, "access": "world"}, "Wer darf"),
])
def test_a_name_only_leads_to_a_container_port_here(site, words):
    with pytest.raises(proxy.ProxyError, match=words):
        proxy.check_site(site, [])


def test_home_names_get_caddys_own_certificate_public_ones_lets_encrypt():
    assert proxy.check_site({"host": "NAS.heim.lan.", "port": 8080}, [])["tls"] == "internal"
    x = proxy.check_site({"host": "cloud.example.org", "port": "8080"}, [])
    assert (x["host"], x["port"], x["tls"], x["access"]) == ("cloud.example.org", 8080, "public", "any")
    with pytest.raises(proxy.ProxyError, match="schon"):
        proxy.check_site({"host": "cloud.example.org", "port": 9000}, [x])


def test_caddy_gets_a_site_for_this_machine_only_with_safe_headers(monkeypatch):
    monkeypatch.setattr(proxy, "_caddy_version", lambda: (2, 8))
    out = proxy.sites_text(s([{"host": "a.example.org", "port": 8080, "tls": "public", "access": "any"},
                              {"host": "nas.heim.lan", "port": 9000, "tls": "internal", "access": "lan"}]))
    assert "a.example.org {" in out and "reverse_proxy 127.0.0.1:8080" in out and "Strict-Transport-Security" in out
    nas = out[out.index("nas.heim.lan {"):]
    assert "tls internal" in nas and "@outside not client_ip 10.0.0.0/8" in nas and "respond @outside" in nas
    assert "Strict-Transport-Security" not in nas and "X-Content-Type-Options nosniff" in nas and "-Server" in nas


def test_behind_another_proxy_lan_only_needs_a_caddy_that_knows_the_real_client(monkeypatch):
    lan = [{"host": "nas.heim.lan", "port": 9000, "tls": "internal", "access": "lan"}]
    monkeypatch.setattr(proxy, "_caddy_version", lambda: (2, 6))
    assert "not remote_ip" in proxy.sites_text(s(lan))
    with pytest.raises(proxy.ProxyError, match="Caddy 2.8"):
        proxy.sites_text(s(lan, on=True, addresses=["192.168.1.5/32"]))


def test_the_other_proxy_is_an_address_not_a_whole_network():
    assert proxy.check_external({"on": True, "addresses": ["192.168.1.5", " 10.0.0.0/28 "]})["addresses"] == ["192.168.1.5/32", "10.0.0.0/28"]
    with pytest.raises(proxy.ProxyError, match="zu weit"):
        proxy.check_external({"on": True, "addresses": ["10.0.0.0/8"]})
    with pytest.raises(proxy.ProxyError, match="fehlt"):
        proxy.check_external({"on": True, "addresses": []})
    with pytest.raises(proxy.ProxyError, match="keine Adresse"):
        proxy.check_external({"on": True, "addresses": ["proxy.lan"]})


def test_caddy_trusts_the_other_proxy_only_while_it_is_on(monkeypatch):
    monkeypatch.setattr(proxy, "_caddy_version", lambda: (2, 8))
    assert "trusted_proxies static 192.168.1.5/32" in proxy.global_text(s(on=True, addresses=["192.168.1.5/32"]))
    assert "trusted_proxies" not in proxy.global_text(s(on=False, addresses=["192.168.1.5/32"]))


def test_an_older_caddy_trusts_the_other_proxy_per_site(monkeypatch):
    monkeypatch.setattr(proxy, "_caddy_version", lambda: (2, 6))
    st = s([{"host": "a.example.org", "port": 8080, "tls": "public", "access": "any"}], on=True, addresses=["192.168.1.5/32"])
    assert "trusted_proxies" not in proxy.global_text(st)
    assert "reverse_proxy 127.0.0.1:8080 {\n\t\ttrusted_proxies 192.168.1.5/32\n\t}" in proxy.sites_text(st)
