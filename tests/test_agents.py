"""Session agents (agents.py): an agent that answers is used as it is, without asking systemctl each time."""
import asyncio
import tempfile
from pathlib import Path

from akari import accounts, agents, config


def _acct(uid=4242):
    return accounts.Account(name="ada", fullname="Ada", uid=uid, admin=False, created=0, home=Path("/home/ada"))


def test_an_agent_that_answers_needs_no_systemctl(monkeypatch):
    sock = Path(tempfile.mkdtemp(dir="/tmp")) / "a.sock"        # short: a socket path has ~100 bytes
    monkeypatch.setattr(config, "agent_socket", lambda uid: sock)
    called = []

    async def systemctl(*a):
        called.append(a)
        return 0, ""
    monkeypatch.setattr(agents, "_systemctl", systemctl)

    async def run():
        server = await asyncio.start_unix_server(lambda r, w: w.close(), path=str(sock))
        async with server:
            assert await agents.ensure(_acct()) == sock
            assert await agents.ensure(_acct()) == sock           # remembered: not even a connect
        agents.gone(4242)
    asyncio.run(run())
    assert called == []


def test_a_socket_nobody_listens_on_starts_the_session(monkeypatch):
    sock = Path(tempfile.mkdtemp(dir="/tmp")) / "a.sock"
    sock.write_text("")                                             # left behind by an agent that died
    monkeypatch.setattr(config, "agent_socket", lambda uid: sock)
    called = []

    async def systemctl(*a):
        called.append(a)
        return 1, "nope"
    monkeypatch.setattr(agents, "_systemctl", systemctl)
    monkeypatch.setattr(agents, "_akari_sessions", lambda uid: asyncio.sleep(0, []))
    monkeypatch.setattr(agents, "_name", lambda uid: "ada")

    async def run():
        try:
            await agents.ensure(_acct(4243))
        except RuntimeError:
            return True
    assert asyncio.run(run()) and called[0] == ("start", "akari-session@ada.service")
