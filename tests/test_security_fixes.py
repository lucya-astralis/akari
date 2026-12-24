"""What the code review of December 2026 found, so that it stays fixed."""
import io

import pytest
from PIL import Image

from akari import avatars


# ---------- only the accepted picture formats reach a parser ----------

def _picture(fmt: str) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (40, 30), "red").save(out, fmt)
    return out.getvalue()


@pytest.fixture()
def read_by(monkeypatch):
    """Which parsers were given the bytes."""
    Image.init()
    seen = []
    for fmt in ("TIFF", "PPM", "TGA", "PCX", "ICO"):
        factory, accept = Image.OPEN[fmt]
        monkeypatch.setitem(Image.OPEN, fmt, (lambda *a, _f=factory, _n=fmt: seen.append(_n) or _f(*a), accept))
    return seen


@pytest.mark.parametrize("fmt", ["TIFF", "PPM", "TGA", "PCX", "ICO"])
def test_other_formats_are_refused_before_they_are_read(tmp_path, monkeypatch, read_by, fmt):
    data = _picture(fmt)
    monkeypatch.setattr(avatars, "DIR", tmp_path / "avatars")
    with pytest.raises(avatars.AvatarError):
        avatars.save("kim", data)
    assert not read_by


@pytest.mark.parametrize("fmt", ["PNG", "JPEG", "WEBP", "GIF"])
def test_the_accepted_formats_still_work(tmp_path, monkeypatch, fmt):
    monkeypatch.setattr(avatars, "DIR", tmp_path / "avatars")
    avatars.save("kim", _picture(fmt))
    assert Image.open(avatars.path("kim")).size == (256, 256)
