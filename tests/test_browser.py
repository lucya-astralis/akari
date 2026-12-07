"""The Browser's pure parts: what the address bar makes of text, the tabs as the window sees them,
which tabs are kept, and what kind of picture a site's icon is."""

import asyncio

from akari import browser
from akari.browser import Tab, to_url


def test_addresses_and_searches():
    assert to_url("example.org") == "https://example.org"
    assert to_url("de.wikipedia.org/wiki/Köln") == "https://de.wikipedia.org/wiki/Köln"
    assert to_url("http://example.org/x") == "http://example.org/x"
    assert to_url("localhost:8080") == "http://localhost:8080"
    assert to_url("192.168.1.10/admin") == "http://192.168.1.10/admin"
    assert to_url("nas.local") == "http://nas.local"
    assert to_url("about:blank") == "about:blank"
    assert to_url("") == "about:blank"
    assert to_url("wetter morgen").startswith("https://duckduckgo.com/?q=wetter+morgen")
    assert to_url("javascript:alert(1)").startswith("https://duckduckgo.com/?q=")   # never run as an address


def test_tab_titles():
    assert Tab(id="a", url="about:blank", title="about:blank").public()["title"] == "Neuer Tab"
    loading = Tab(id="a", url="about:blank", want="https://example.org").public()   # asked for, not there yet
    assert (loading["url"], loading["title"]) == ("https://example.org", "https://example.org")
    assert Tab(id="a", url="https://example.org/", title="Example Domain").public()["title"] == "Example Domain"
    assert Tab(id="a", url="https://example.org/", title="").public()["title"] == "https://example.org/"


def test_tabs_kept_only_when_whole(tmp_path, monkeypatch):
    monkeypatch.setattr(browser.desktops, "folder", lambda did: tmp_path / did)

    async def run():
        b = browser.Browser("abcd1234")
        b.tabs = {"1": Tab(id="1", url="https://example.org/"), "2": Tab(id="2", url="about:blank", want="https://x.org/")}
        b.order, b.active = ["1", "2"], "2"
        b._save_now()                         # still starting: nothing written
        assert not b._session_file().exists()
        b.ready.set()
        b._save_now()
        assert b._load_tabs() == (["https://example.org/", "https://x.org/"], 1)
        b.ended.set()                         # ending: Chromium closing its tabs must not empty the list
        b.tabs = {}
        b.order = []
        b._save_now()
        assert b._load_tabs() == (["https://example.org/", "https://x.org/"], 1)
    asyncio.run(run())


def test_icon_kinds():
    assert browser._sniff(b"\x89PNG\r\n") == "image/png"
    assert browser._sniff(b"\x00\x00\x01\x00rest") == "image/x-icon"
    assert browser._sniff(b"<?xml?><svg xmlns=''>") == "image/svg+xml"
    assert browser._sniff(b"<html>") is None
