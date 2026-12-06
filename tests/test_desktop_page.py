"""The desktop page carries its prefs (gateway.py _desktop_page): the first picture is the account's own."""
import asyncio
import json
from types import SimpleNamespace

from akari import accounts, gateway


def page(monkeypatch, answer):
    async def agent(acct, method, path, json=None, desktop=None):
        assert (method, path, desktop) == ("GET", "/api/prefs", "d1")
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(gateway, "_agent", agent)
    monkeypatch.setattr(accounts, "get", lambda name: SimpleNamespace(name=name))
    return asyncio.run(gateway._desktop_page(SimpleNamespace(name="ada", desktop="d1")))


def test_the_prefs_come_before_boot_js_and_cannot_close_the_script(monkeypatch):
    html = page(monkeypatch, {"theme": "dark", "tint": "rose", "note": "</script><script>alert(1)</script>"})
    head = html.split('<script src="boot.js"></script>')[0]
    data = head.split('<script type="application/json" id="akari-prefs">')[1].split("</script>")[0]
    assert json.loads(data)["theme"] == "dark" and "</script>" not in data
    assert json.loads(data)["note"].startswith("</script>")


def test_without_an_answer_the_page_is_as_it_was(monkeypatch):
    assert 'id="akari-prefs"' not in page(monkeypatch, RuntimeError("agent gone"))
    assert 'id="akari-prefs"' not in page(monkeypatch, None)
