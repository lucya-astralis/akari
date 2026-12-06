"""The outbox for Lucent (outbox.py): numbered, kept, and only while paired."""
import pytest

from akari import host, outbox


@pytest.fixture()
def box(tmp_path, monkeypatch):
    monkeypatch.setattr(outbox, "FILE", tmp_path / "events.json")
    monkeypatch.setattr(outbox, "PAIRING", tmp_path / "lucent.json")
    (tmp_path / "lucent.json").write_text("{}")
    return tmp_path


def test_events_are_numbered_and_fetched_after_a_number(box):
    assert outbox.emit("server.role_added", "vpn", {"name": "VPN"}) == 1
    assert outbox.emit("service.failed", "smbd.service") == 2
    assert [e["seq"] for e in outbox.after(0)] == [1, 2]
    assert [e["type"] for e in outbox.after(1)] == ["service.failed"]
    assert outbox.after(2) == []


def test_unknown_types_and_an_unpaired_akari_write_nothing(box):
    assert outbox.emit("whatever", "x") is None
    (box / "lucent.json").unlink()
    assert outbox.emit("server.role_added", "vpn") is None
    assert not (box / "events.json").exists()


def test_old_events_go(box, monkeypatch):
    outbox.emit("server.role_added", "a")
    t = outbox.time.time()
    monkeypatch.setattr(outbox.time, "time", lambda: t + outbox.KEEP + 10)
    outbox.emit("server.role_added", "b")
    assert [e["subject"] for e in outbox.after(0)] == ["b"] and outbox.after(0)[0]["seq"] == 2


def test_an_apt_job_that_ended_is_told(box):
    host._tell("role:files:add", True)
    host._tell("role:vpn:remove", False)
    host._tell("install", True)
    host._tell("check", True)
    ev = outbox.after(0)
    assert [(e["type"], e["subject"]) for e in ev] == [("server.role_added", "files"), ("server.role_failed", "vpn"),
                                                       ("server.updates_installed", host.config.HOSTNAME)]
    assert ev[0]["data"]["name"] == "Dateiserver"
