"""The image installs requirements-container.lock: it must say what requirements-container.txt says."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PIN = re.compile(r"^([A-Za-z0-9._-]+)(?:\[[^\]]*\])?==(\S+)", re.M)


def pins(name):
    text = (ROOT / name).read_text(encoding="utf-8")
    return {re.sub(r"[-_.]+", "-", n).lower(): v for n, v in PIN.findall(text)}, text


def test_the_lock_has_every_pin_and_only_hashed_packages():
    wanted, _ = pins("requirements-container.txt")
    locked, text = pins("requirements-container.lock")
    assert wanted and wanted.items() <= locked.items(), "make the lock again, see its first lines"
    for block in re.split(r"\n(?=[a-z0-9])", text):
        assert "==" not in block or "--hash=sha256:" in block, block[:60]
