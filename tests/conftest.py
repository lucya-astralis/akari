"""Tests run without a container, a root user or real accounts.

config reads the home and the data folders when it is imported, so they
point into a fresh folder before any akari module is loaded; each test then
gets a home of its own (the `home` fixture)."""
import os
import sys
import tempfile
from pathlib import Path

_base = Path(tempfile.mkdtemp(prefix="akari-tests-"))
os.environ.setdefault("AKARI_STATE", str(_base / "state"))
os.environ.setdefault("AKARI_RUN", str(_base / "run"))
os.environ["HOME"] = str(_base / "home")
(_base / "akarid.service").write_text("")         # the Desktop role is here, as by default (tests without it set this away)
os.environ["AKARI_AKARID_UNIT"] = str(_base / "akarid.service")
os.environ["AKARI_LANG"] = "de"                 # the texts the tests read; English has tests of its own
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from akari import config  # noqa: E402


@pytest.fixture()
def home(tmp_path, monkeypatch):
    """An empty home for the account the agent runs as."""
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setattr(config, "HOME", h)
    monkeypatch.setattr(config, "CONFIG", h / ".config" / "akari")
    return h


@pytest.fixture(autouse=True)
def _fresh_accounts():
    """accounts.all() keeps its answer; tests change what it reads (pwd, grp, shadow) behind its back."""
    from akari import accounts
    accounts._changed()
    yield
    accounts._changed()
