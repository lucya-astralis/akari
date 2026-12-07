"""The pass-through to the session agent stops and closes its connection when the browser goes away."""
import asyncio

from akari import gateway


class _Resp:
    def __init__(self):
        self.closed = False
        self.sent = 0

    async def aiter_raw(self):
        for _ in range(1000):
            self.sent += 1
            yield b"x" * 10
            await asyncio.sleep(0.001)

    async def aclose(self):
        self.closed = True


class _Req:
    def __init__(self, gone_after):
        self.calls, self.gone_after = 0, gone_after

    async def is_disconnected(self):
        self.calls += 1
        return self.calls >= self.gone_after


def test_the_relay_stops_when_the_browser_is_gone(monkeypatch):
    clock = iter(range(0, 10**6))
    monkeypatch.setattr(gateway.time, "monotonic", lambda: next(clock))     # every chunk "a second later"

    async def run():
        r = _Resp()
        got = [c async for c in gateway._relay(r, _Req(gone_after=3))]
        return r, got
    r, got = asyncio.run(run())
    assert len(got) == 3 and r.closed and r.sent == 3


def test_the_relay_closes_when_left_early():
    async def run():
        r = _Resp()
        gen = gateway._relay(r)
        await gen.__anext__()
        await gen.aclose()
        return r.closed
    assert asyncio.run(run())


def test_the_relay_closes_at_the_end():
    async def run():
        r = _Resp()
        assert len([c async for c in gateway._relay(r, _Req(gone_after=10**9))]) == 1000
        return r.closed
    assert asyncio.run(run())
