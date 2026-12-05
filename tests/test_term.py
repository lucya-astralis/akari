"""The terminal: where a new shell starts, and how it names its folder."""
import os

from akari import term


def test_a_shell_starts_where_asked_or_at_home(home, tmp_path):
    (home / "Dokumente").mkdir()
    assert term.start_dir("Dokumente") == str(home / "Dokumente")
    assert term.start_dir(str(tmp_path)) == str(tmp_path)             # a drive's folder: absolute
    assert term.start_dir("gibt-es-nicht") == str(home)
    assert term.start_dir("") == str(home)
    (home / "datei").write_text("x")
    assert term.start_dir("datei") == str(home)                       # a file is no place to start
    locked = home / "zu"
    locked.mkdir(mode=0o000)
    try:
        if not os.access(locked, os.X_OK):                            # (root may enter anything)
            assert term.start_dir("zu") == str(home)
    finally:
        locked.chmod(0o755)


def test_folders_are_named_as_files_names_them(home):
    assert term.shown(str(home)) == ""
    assert term.shown(str(home / "Dokumente" / "a")) == "Dokumente/a"
    assert term.shown("/mnt/NAS") == "/mnt/NAS"
    assert term.shown(str(home) + "x/y") == str(home) + "x/y"         # a neighbour of the home is not in it
