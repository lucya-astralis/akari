"""Files: the home folder, and the network drives and shares of this machine.

The agent runs as the account, so what it may read and write is what Linux
lets that account; on top, a path must sit in one of the places Files shows:

  HOME            paths relative to it ("Dokumente/Brief.txt"); a leading
                  slash is still the home ("/Dokumente" is ~/Dokumente)
  network drives  their folders (drives.json, Einstellungen → Netzlaufwerke)
  shares          the file server's folders (shares.json, Dateifreigabe)

The drives and shares are given as absolute paths ("/mnt/Fotos/2026"). A path
that would leave its place (through "..", or a symlink pointing out of every
place) is refused. Deleting in the home moves to the trash
(~/.local/share/Trash, with the freedesktop .trashinfo, so it can be put
back); on a drive or share, which the home's trash would have to copy over
the network, it is deleted for good, after the page asks.

A file is never served inline as what it says it is: an HTML file in
someone's home, opened on this origin, would run with their session.
Downloads are attachments with nosniff; previews (/view) serve only pictures,
video, audio and PDF, by a fixed list of types and with a sandbox; the editor
reads text through /api/fs/text as JSON."""

from __future__ import annotations

import contextlib
import io
import json
import mimetypes
import os
import re
import shutil
import stat
import tarfile
import tempfile
import time
import zipfile
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, unquote

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel
from starlette.background import BackgroundTask
from starlette.datastructures import UploadFile   # what request.form() returns, not fastapi.UploadFile

from . import config

router = APIRouter(prefix="/api/fs")
TEXT_MAX = 2 * 1024 * 1024
UPLOAD_MAX = 512 * 1024 * 1024
SEARCH_MAX = 500            # results
SEARCH_SECONDS = 4.0        # a search over a big drive stops here and says so
SIZE_SECONDS = 3.0          # the size of a folder (Informationen) likewise
CHUNK = 1024 * 1024
# what /view shows inline: pictures, video, audio, PDF; never HTML, never something that sniffs as it
VIEW = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp",
        ".avif": "image/avif", ".bmp": "image/bmp", ".ico": "image/x-icon", ".svg": "image/svg+xml",
        ".mp4": "video/mp4", ".m4v": "video/mp4", ".webm": "video/webm", ".ogv": "video/ogg", ".mov": "video/quicktime",
        ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".aac": "audio/aac", ".ogg": "audio/ogg", ".oga": "audio/ogg", ".opus": "audio/ogg",
        ".flac": "audio/flac", ".wav": "audio/wav", ".pdf": "application/pdf"}
THUMBS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".avif"}
ARCHIVES = (".zip", ".tar", ".tar.gz", ".tgz", ".tar.xz", ".txz", ".tar.bz2", ".tbz2")
SAFE = {"X-Content-Type-Options": "nosniff"}


# ---------- places ----------

def _home() -> Path:
    return config.HOME.resolve()


def _stores() -> list[tuple[str, Path]]:
    """The network drives' and the shares' folders, as the machine keeps them (both files readable for all)."""
    out = []
    for kind, env, default in (("drive", "AKARI_DRIVES", "/etc/akari/drives.json"), ("share", "AKARI_SHARES", "/etc/akari/shares.json")):
        with contextlib.suppress(OSError, ValueError):
            for d in json.loads(Path(os.environ.get(env, default)).read_text(encoding="utf-8")):
                if isinstance(d, dict) and d.get("name"):
                    out.append((kind, d))
    return out


def roots() -> list[dict]:
    """Every place besides the home: {kind, name, path}; a drive also says whether it is connected."""
    out, seen = [], set()
    for kind, d in _stores():
        if kind == "drive":
            path = str(d.get("path") or f"/mnt/{d['name']}")
        else:
            path = str(d.get("path") or f"/srv/shares/{d['name']}")
        p = Path(os.path.normpath(path))
        if not p.is_absolute() or str(p) == "/" or str(p) in seen:
            continue
        seen.add(str(p))
        out.append({"kind": kind, "name": str(d["name"]), "path": str(p),
                    "on": os.path.ismount(p) if kind == "drive" else p.is_dir(), "address": _address(d) if kind == "drive" else ""})
    return out


def _address(d: dict) -> str:
    kind = d.get("kind")
    if kind == "smb":
        return f"//{d.get('server')}/{d.get('remote')}"
    if kind == "nfs":
        return f"{d.get('server')}:{d.get('remote')}"
    return f"iSCSI {d.get('server')}"


def _root_of(p: Path) -> tuple[Path, dict] | None:
    """The place a path sits in: the home, or a drive's or share's folder (resolved)."""
    h = _home()
    if p == h or h in p.parents:
        return h, {"kind": "home", "name": "Home", "path": ""}
    for r in roots():
        rp = Path(r["path"])
        with contextlib.suppress(OSError):
            rp = rp.resolve()
        if p == rp or rp in p.parents:
            return rp, r
    return None


def _inside(p: Path) -> bool:
    return _root_of(p) is not None


def _rel(p: Path) -> str:
    """What the browser calls a path: relative in the home, absolute on a drive or share."""
    h = _home()
    if p == h:
        return ""
    if h in p.parents:
        return p.relative_to(h).as_posix()
    return p.as_posix()


def _raw(rel: str) -> Path:
    """A path from the browser, not yet checked: absolute when it lies in a drive or share, else in the home."""
    rel = rel or ""
    if rel.startswith("/"):
        p = Path(os.path.normpath(rel))
        h = _home()
        if p == h or h in p.parents or p == config.HOME or config.HOME in p.parents:   # typed as /home/ana/…
            return Path(os.path.normpath(h / p.relative_to(h if (p == h or h in p.parents) else config.HOME)))
        for r in roots():
            rp = Path(r["path"])
            if p == rp or rp in p.parents:
                return p
    return Path(os.path.normpath(_home() / rel.lstrip("/")))


def place(rel: str) -> Path:
    """The path itself (a symlink stays a symlink), checked to sit in a place."""
    p = _raw(rel)
    root = _root_of(p)
    if root is None or (p != root[0] and not _inside(p.parent.resolve())):
        raise HTTPException(403, "Außerhalb der Orte von Dateien.")
    return p


def target(rel: str) -> Path:
    """Where the path leads, following links; must still be in a place."""
    p = place(rel).resolve()
    if not _inside(p):
        raise HTTPException(403, "Der Link zeigt aus den Orten von Dateien hinaus.")
    return p


def _is_root(p: Path) -> bool:
    r = _root_of(p.resolve() if p.exists() else p)
    return r is not None and p.resolve() == r[0]


def _in_home(p: Path) -> bool:
    h = _home()
    return p == h or h in p.parents


def _name(name: str) -> str:
    name = name.strip()
    if not name or name in (".", "..") or "/" in name or "\0" in name or len(name) > 255:
        raise HTTPException(400, "Dieser Name geht nicht.")
    return name


def _free(p: Path) -> Path:
    """'Bericht.pdf' taken → 'Bericht (2).pdf'."""
    if not p.exists() and not p.is_symlink():
        return p
    stem, suf = (p.name, "") if p.is_dir() else _split(p.name)
    n = 2
    while True:
        q = p.with_name(f"{stem} ({n}){suf}")
        if not q.exists() and not q.is_symlink():
            return q
        n += 1


def _split(name: str) -> tuple[str, str]:
    """'a.tar.gz' → ('a', '.tar.gz'); 'Bericht.pdf' → ('Bericht', '.pdf')."""
    low = name.lower()
    for suf in ARCHIVES:
        if low.endswith(suf) and len(name) > len(suf):
            return name[:-len(suf)], name[-len(suf):]
    stem, dot, ext = name.rpartition(".")
    return (stem, dot + ext) if stem else (name, "")


def _kind(p: Path, st: os.stat_result) -> str:
    if stat.S_ISDIR(st.st_mode):
        return "dir"
    low = p.name.lower()
    if low.endswith(ARCHIVES) or low.endswith((".7z", ".rar", ".gz", ".xz", ".bz2")):
        return "archive"
    mime = mimetypes.guess_type(p.name)[0] or ""
    for prefix, kind in (("image/", "image"), ("text/", "text"), ("audio/", "audio"), ("video/", "video")):
        if mime.startswith(prefix):
            return kind
    if mime in ("application/json", "application/xml", "application/javascript", "application/x-sh") or p.suffix.lower() in (
            ".md", ".py", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".log", ".sh", ".css", ".js", ".ts", ".rs", ".go",
            ".c", ".h", ".cpp", ".java", ".php", ".rb", ".lua", ".sql", ".csv", ".env", ".service", ".desktop", ".txt"):
        return "text"
    if mime == "application/pdf":
        return "pdf"
    return "file"


def _entry(p: Path, st: os.stat_result, link: bool, rel: str | None = None) -> dict:
    d = stat.S_ISDIR(st.st_mode)
    out = {"name": p.name, "kind": _kind(p, st), "dir": d, "size": None if d else st.st_size, "mtime": int(st.st_mtime),
           "link": link, "hidden": p.name.startswith("."), "thumb": not d and p.suffix.lower() in THUMBS}
    if rel is not None:
        out["path"] = rel
    return out


def _df(p: Path) -> dict | None:
    with contextlib.suppress(OSError):
        s = os.statvfs(p)
        return {"total": s.f_blocks * s.f_frsize, "free": s.f_bavail * s.f_frsize}
    return None


# ---------- looking ----------

@router.get("")
def listing(path: str = "") -> dict:
    d = target(path)
    if not d.is_dir():
        raise HTTPException(404, "Kein Ordner.")
    entries = []
    try:
        it = os.scandir(d)
    except PermissionError:
        raise HTTPException(403, "Dieser Ordner ist für dein Konto nicht lesbar.")
    with it:
        for e in it:
            try:
                st = e.stat(follow_symlinks=True)
            except OSError:
                continue
            entries.append(_entry(Path(e.path), st, e.is_symlink()))
    entries.sort(key=lambda x: (not x["dir"], x["name"].casefold()))
    root, info = _root_of(d)
    return {"path": _rel(d), "entries": entries, "trash": d == config.TRASH.resolve(),
            "root": {**info, "path": _rel(root)}, "writable": os.access(d, os.W_OK),
            "can_trash": _in_home(d) and d != config.TRASH.resolve() and config.TRASH.resolve() not in d.parents,
            "df": _df(d)}


@router.get("/places")
def places(df: bool = False) -> dict:
    """The sidebar: the home's folders, the drives and shares, the trash and how full it is.
    With df, every connected place says how full it is too (the storage widget)."""
    h = _home()
    mine = [n for n in ("Schreibtisch", "Dokumente", "Downloads", "Bilder", "Musik", "Videos") if (h / n).is_dir()]
    trash = 0
    with contextlib.suppress(OSError):
        trash = sum(1 for _ in config.TRASH.iterdir())
    rs = [r for r in roots() if os.access(r["path"], os.R_OK) or not r["on"]]
    if df:
        rs = [{**r, "df": _df(Path(r["path"])) if r["on"] else None} for r in rs]
    return {"home": mine, "roots": rs, "trash": trash, "df": _df(h)}


@router.get("/search")
def search(q: str, path: str = "", hidden: bool = False) -> dict:
    """Names that hold q (case does not matter), from path down; stops at SEARCH_MAX or SEARCH_SECONDS."""
    needle = q.strip().casefold()
    if len(needle) < 2:
        raise HTTPException(400, "Mindestens zwei Zeichen.")
    start = target(path)
    if not start.is_dir():
        raise HTTPException(404, "Kein Ordner.")
    t0, out, cut = time.monotonic(), [], False
    stack = [start]
    while stack:
        d = stack.pop()
        if time.monotonic() - t0 > SEARCH_SECONDS or len(out) >= SEARCH_MAX:
            cut = True
            break
        try:
            it = os.scandir(d)
        except OSError:
            continue
        with it:
            for e in it:
                if e.name.startswith(".") and not hidden:
                    continue
                try:
                    st = e.stat(follow_symlinks=False)
                except OSError:
                    continue
                if stat.S_ISDIR(st.st_mode):
                    stack.append(Path(e.path))
                if needle in e.name.casefold():
                    p = Path(e.path)
                    with contextlib.suppress(OSError):
                        st = e.stat(follow_symlinks=True)
                    out.append({**_entry(p, st, e.is_symlink(), _rel(p)), "where": _rel(p.parent)})
                    if len(out) >= SEARCH_MAX:
                        break
    out.sort(key=lambda x: (not x["dir"], x["name"].casefold()))
    return {"results": out, "cut": cut, "path": _rel(start)}


def _du(p: Path, deadline: float) -> tuple[int, int, int, bool]:
    """Bytes, files and folders under p, until the deadline (then: done=False)."""
    size = files = dirs = 0
    stack = [p]
    while stack:
        if time.monotonic() > deadline:
            return size, files, dirs, False
        d = stack.pop()
        try:
            it = os.scandir(d)
        except OSError:
            continue
        with it:
            for e in it:
                try:
                    st = e.stat(follow_symlinks=False)
                except OSError:
                    continue
                if stat.S_ISDIR(st.st_mode):
                    dirs += 1
                    stack.append(Path(e.path))
                else:
                    files += 1
                    size += st.st_size
    return size, files, dirs, True


@router.get("/info")
def info(path: str) -> dict:
    """Informationen: what, how big (a folder counted, for a few seconds), when, whose, which rights."""
    import grp
    import pwd
    p = place(path)
    if not (p.exists() or p.is_symlink()):
        raise HTTPException(404, "Gibt es nicht.")
    lst = p.lstat()
    st = p.stat() if p.exists() else lst
    out = {"name": p.name or "Home", "path": _rel(p), "where": _rel(p.parent) if not _is_root(p) else "",
           "kind": _kind(p, st), "dir": stat.S_ISDIR(st.st_mode), "size": st.st_size, "mtime": int(st.st_mtime),
           "ctime": int(st.st_ctime), "atime": int(st.st_atime), "mode": stat.filemode(st.st_mode), "octal": oct(st.st_mode & 0o7777)[2:],
           "mime": mimetypes.guess_type(p.name)[0] or ("inode/directory" if stat.S_ISDIR(st.st_mode) else "application/octet-stream"),
           "writable": os.access(p, os.W_OK), "link": stat.S_ISLNK(lst.st_mode)}
    with contextlib.suppress(KeyError):
        out["owner"] = pwd.getpwuid(st.st_uid).pw_name
    with contextlib.suppress(KeyError):
        out["group"] = grp.getgrgid(st.st_gid).gr_name
    out.setdefault("owner", str(st.st_uid))
    out.setdefault("group", str(st.st_gid))
    if out["link"]:
        with contextlib.suppress(OSError):
            out["target"] = os.readlink(p)
    if out["dir"]:
        size, files, dirs, done = _du(p.resolve(), time.monotonic() + SIZE_SECONDS)
        out.update(size=size, files=files, dirs=dirs, counted=done)
    return out


def _ranged(p: Path, kind: str, request: Request, headers: dict) -> Response:
    """A file in pieces (Range), so video and audio can jump."""
    size = p.stat().st_size
    start, end = 0, max(0, size - 1)
    m = re.fullmatch(r"bytes=(\d*)-(\d*)", request.headers.get("range", "").strip())
    partial = bool(m and (m.group(1) or m.group(2)))
    if partial:
        if m.group(1):
            start = int(m.group(1))
            end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
        else:
            start = max(0, size - int(m.group(2)))
        if start >= size or start > end:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{size}", **headers})

    def chunks():
        with open(p, "rb") as f:
            f.seek(start)
            left = end - start + 1
            while left > 0:
                b = f.read(min(CHUNK, left))
                if not b:
                    break
                left -= len(b)
                yield b

    h = {"Accept-Ranges": "bytes", "Content-Length": str(end - start + 1 if size else 0), **headers}
    if partial:
        h["Content-Range"] = f"bytes {start}-{end}/{size}"
    return StreamingResponse(chunks(), status_code=206 if partial else 200, media_type=kind, headers=h)


@router.get("/view")
def view(path: str, request: Request) -> Response:
    """A preview: only the types in VIEW, as exactly those, sandboxed (a PDF needs the browser's viewer)."""
    p = target(path)
    kind = VIEW.get(p.suffix.lower())
    if not p.is_file() or not kind:
        raise HTTPException(415, "Davon gibt es keine Vorschau.")
    headers = {**SAFE, "Cache-Control": "private, max-age=60",
               "Content-Disposition": f"inline; filename*=UTF-8''{quote(p.name)}"}
    # a PDF needs the browser's own viewer, which a sandbox stops; it may sit in Akari's preview (frame-ancestors)
    headers["Content-Security-Policy"] = ("default-src 'none'; frame-ancestors 'self'" if kind == "application/pdf" else
                                          "sandbox; default-src 'none'; img-src 'self' data:; media-src 'self'; style-src 'unsafe-inline'")
    return _ranged(p, kind, request, headers)


@router.get("/thumb")
def thumb(path: str, size: int = 256) -> Response:
    """A small picture of a picture, for the grid (Pillow); the browser keeps it while the file is the same."""
    p = target(path)
    if not p.is_file() or p.suffix.lower() not in THUMBS:
        raise HTTPException(415, "Kein Bild.")
    size = max(32, min(512, size))
    if p.stat().st_size > 64 * 1024 * 1024:
        raise HTTPException(413, "Zu groß für ein Vorschaubild.")
    try:
        from PIL import Image, ImageOps
        with Image.open(p) as im:
            im = ImageOps.exif_transpose(im)
            im.thumbnail((size, size))
            buf = io.BytesIO()
            if im.mode in ("RGBA", "LA", "P"):
                im.convert("RGBA").save(buf, "PNG", optimize=True)
                kind = "image/png"
            else:
                im.convert("RGB").save(buf, "JPEG", quality=80)
                kind = "image/jpeg"
    except Exception:
        raise HTTPException(415, "Dieses Bild lässt sich nicht lesen.")
    return Response(buf.getvalue(), media_type=kind, headers={**SAFE, "Cache-Control": "private, max-age=86400"})


@router.get("/download")
def download(path: str) -> FileResponse:
    p = target(path)
    if not p.is_file():
        raise HTTPException(404, "Keine Datei.")
    return FileResponse(p, media_type="application/octet-stream", filename=p.name,
                        headers={**SAFE, "Content-Security-Policy": "sandbox"})


def _zip_into(out, sources: list[Path]) -> None:
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
        for src in sources:
            if src.is_dir() and not src.is_symlink():
                for base, dirs, names in os.walk(src):
                    b = Path(base)
                    rel = b.relative_to(src.parent)
                    if not names and not dirs:
                        z.writestr(rel.as_posix() + "/", "")
                    for n in names:
                        f = b / n
                        if f.is_file() and not f.is_symlink():
                            z.write(f, (rel / n).as_posix())
            elif src.is_file():
                z.write(src, src.name)


@router.get("/zip")
def zip_download(p: list[str] = Query(...), name: str = "") -> FileResponse:
    """Several entries, or a folder, as one .zip to download (made in the account's cache, gone afterwards)."""
    if not p or len(p) > 500:
        raise HTTPException(400, "Das geht so nicht.")
    sources = [target(x) for x in p]
    for s in sources:
        if not s.exists():
            raise HTTPException(404, f"„{s.name}“ gibt es nicht mehr.")
    config.CACHE.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="akari-zip-", suffix=".zip", dir=config.CACHE / "tmp" if (config.CACHE / "tmp").is_dir() else config.CACHE)
    with os.fdopen(fd, "wb") as out:
        _zip_into(out, sources)
    label = _name(name) if name else (f"{sources[0].name}.zip" if len(sources) == 1 else "Dateien.zip")
    return FileResponse(tmp, media_type="application/zip", filename=label, headers=SAFE,
                        background=BackgroundTask(lambda: Path(tmp).unlink(missing_ok=True)))


@router.get("/text")
def read_text(path: str) -> dict:
    p = target(path)
    if not p.is_file():
        raise HTTPException(404, "Keine Datei.")
    if p.stat().st_size > TEXT_MAX:
        raise HTTPException(413, "Die Datei ist zu groß für den Editor (mehr als 2 MB).")
    raw = p.read_bytes()
    if b"\0" in raw[:8192]:
        raise HTTPException(415, "Das ist keine Textdatei.")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    return {"path": _rel(p), "name": p.name, "text": text, "mtime": int(p.stat().st_mtime)}


# ---------- changing ----------

class TextIn(BaseModel):
    path: str
    text: str


@router.put("/text")
def write_text(body: TextIn) -> dict:
    p = place(body.path)
    if len(body.text.encode("utf-8")) > TEXT_MAX:
        raise HTTPException(413, "Zu groß für den Editor.")
    if p.exists() and not p.is_file():
        raise HTTPException(409, "Da liegt ein Ordner.")
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.akari-tmp")
    tmp.write_text(body.text, encoding="utf-8")
    os.replace(tmp, p)
    return {"path": _rel(p.resolve()), "mtime": int(p.stat().st_mtime)}


def _writable(d: Path) -> None:
    if not os.access(d, os.W_OK):
        raise HTTPException(403, "Hier darf dein Konto nichts ändern.")


@router.post("/upload")
async def upload(request: Request, path: str = "") -> dict:
    """Files into a folder; with "paths" alongside (a dropped folder), each lands in its subfolder."""
    d = target(path)
    if not d.is_dir():
        raise HTTPException(404, "Kein Ordner.")
    _writable(d)
    form = await request.form(max_files=2000, max_fields=4000)
    files = [f for f in form.getlist("files") if isinstance(f, UploadFile)]
    rels = [str(x) for x in form.getlist("paths")]
    saved, made = [], {}
    for i, f in enumerate(files):
        rel = rels[i] if i < len(rels) and rels[i] else (f.filename or "Datei")
        parts = [_name(x) for x in rel.replace("\\", "/").split("/") if x not in ("", ".")]
        if not parts or ".." in parts:
            raise HTTPException(400, "Dieser Name geht nicht.")
        # a dropped folder: its top folder gets a free name once, the rest goes inside it
        top = d
        if len(parts) > 1:
            if parts[0] not in made:
                made[parts[0]] = _free(d / parts[0])
                made[parts[0]].mkdir()
                saved.append(made[parts[0]].name)
            top = made[parts[0]]
            for sub in parts[1:-1]:
                top = top / sub
                top.mkdir(exist_ok=True)
        dest = _free(top / parts[-1]) if len(parts) == 1 else top / parts[-1]
        with dest.open("wb") as out:
            shutil.copyfileobj(f.file, out, CHUNK)
        if len(parts) == 1:
            saved.append(dest.name)
    return {"saved": saved}


class PathIn(BaseModel):
    path: str


class PathsIn(BaseModel):
    paths: list[str] = []
    path: str | None = None      # one, as before

    def all(self) -> list[str]:
        out = list(self.paths) + ([self.path] if self.path is not None else [])
        if not out or len(out) > 2000:
            raise HTTPException(400, "Das geht so nicht.")
        return out


class RenameIn(BaseModel):
    path: str
    name: str


@router.post("/mkdir")
def mkdir(body: PathIn) -> dict:
    p = _free(place(body.path))
    _writable(p.parent)
    p.mkdir(parents=False)
    return {"path": _rel(p)}


@router.post("/touch")
def touch(body: PathIn) -> dict:
    """A new, empty file (Neue Textdatei); a name that is taken gets " (2)"."""
    p = _free(place(body.path))
    _writable(p.parent)
    p.touch(exist_ok=False)
    return {"path": _rel(p)}


@router.post("/rename")
def rename(body: RenameIn) -> dict:
    p = place(body.path)
    if _is_root(p) or not (p.exists() or p.is_symlink()):
        raise HTTPException(404, "Gibt es nicht.")
    q = p.with_name(_name(body.name))
    if q.exists() or q.is_symlink():
        raise HTTPException(409, "Diesen Namen gibt es hier schon.")
    p.rename(q)
    return {"path": _rel(q)}


class PasteIn(BaseModel):
    op: str                 # "copy" or "cut"
    paths: list[str]
    dest: str = ""


@router.post("/paste")
def paste(body: PasteIn) -> dict:
    """Copy or move entries into a folder. A name that is taken gets " (2)";
    a folder never goes into itself; links stay links."""
    if body.op not in ("copy", "cut") or not body.paths or len(body.paths) > 2000:
        raise HTTPException(400, "Das geht so nicht.")
    dest = target(body.dest)
    if not dest.is_dir():
        raise HTTPException(404, "Das Ziel ist kein Ordner.")
    _writable(dest)
    done = []
    for rel in body.paths:
        src = place(rel)
        if not (src.exists() or src.is_symlink()) or _is_root(src):
            raise HTTPException(404, f"„{rel}“ gibt es nicht mehr.")
        real = src.resolve()
        if src.is_dir() and not src.is_symlink() and (dest == real or real in dest.parents):
            raise HTTPException(400, f"„{src.name}“ kann nicht in sich selbst.")
        if body.op == "cut" and src.parent.resolve() == dest:
            done.append(src.name)          # already here
            continue
        to = _free(dest / src.name)
        if body.op == "cut":
            shutil.move(str(src), str(to))
        elif src.is_dir() and not src.is_symlink():
            shutil.copytree(src, to, symlinks=True)
        else:
            shutil.copy2(src, to, follow_symlinks=False)
        done.append(to.name)
    return {"done": done}


# ---------- the trash (freedesktop: files/ and info/*.trashinfo) ----------

def _info_dir() -> Path:
    return config.TRASH.parent / "info"


def _gone(p: Path) -> None:
    shutil.rmtree(p) if p.is_dir() and not p.is_symlink() else p.unlink()


@router.post("/trash")
def trash(body: PathsIn) -> dict:
    """Into the trash, from the home; in the trash itself, or on a drive or share, for good."""
    moved = removed = 0
    t = config.TRASH.resolve()
    for rel in body.all():
        p = place(rel)
        if _is_root(p) or not (p.exists() or p.is_symlink()):
            raise HTTPException(404, f"„{p.name}“ gibt es nicht.")
        if p.parent.resolve() == t or t in p.parents or not _in_home(p.parent.resolve()):
            _writable(p.parent)
            _gone(p)
            (_info_dir() / f"{p.name}.trashinfo").unlink(missing_ok=True)
            removed += 1
            continue
        config.TRASH.mkdir(parents=True, exist_ok=True)
        _info_dir().mkdir(parents=True, exist_ok=True)
        to = _free(config.TRASH / p.name)
        orig = p.parent.resolve() / p.name
        (_info_dir() / f"{to.name}.trashinfo").write_text(
            f"[Trash Info]\nPath={quote(str(orig))}\nDeletionDate={datetime.now().strftime('%Y-%m-%dT%H:%M:%S')}\n", encoding="utf-8")
        shutil.move(str(p), str(to))
        moved += 1
    return {"moved": moved, "removed": removed, "gone": removed > 0 and not moved}


@router.post("/delete")
def delete(body: PathsIn) -> dict:
    """For good, without the trash (the page asked first)."""
    n = 0
    for rel in body.all():
        p = place(rel)
        if _is_root(p) or not (p.exists() or p.is_symlink()):
            raise HTTPException(404, f"„{p.name}“ gibt es nicht.")
        _writable(p.parent)
        _gone(p)
        if p.parent.resolve() == config.TRASH.resolve():
            (_info_dir() / f"{p.name}.trashinfo").unlink(missing_ok=True)
        n += 1
    return {"removed": n}


def _origin(name: str) -> Path | None:
    with contextlib.suppress(OSError):
        for line in (_info_dir() / f"{name}.trashinfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("Path="):
                return Path(unquote(line[5:]))
    return None


@router.get("/trashinfo")
def trashinfo() -> dict:
    """Where each thing in the trash came from, and when it went."""
    out = {}
    for f in (_info_dir().glob("*.trashinfo") if _info_dir().is_dir() else []):
        with contextlib.suppress(OSError):
            data = dict(line.split("=", 1) for line in f.read_text(encoding="utf-8").splitlines() if "=" in line)
            orig = Path(unquote(data.get("Path", "")))
            out[f.name[:-len(".trashinfo")]] = {"from": _rel(orig.parent) if _in_home(orig.parent) else str(orig.parent), "date": data.get("DeletionDate", "")}
    return {"items": out}


@router.post("/restore")
def restore(body: PathsIn) -> dict:
    """Back to where it was (a folder that is gone comes back too); without a note, into the home."""
    t = config.TRASH.resolve()
    back = []
    for rel in body.all():
        p = place(rel)
        if p.parent.resolve() != t or not (p.exists() or p.is_symlink()):
            raise HTTPException(404, f"„{p.name}“ liegt nicht im Papierkorb.")
        orig = _origin(p.name) or (_home() / p.name)
        if not _in_home(orig.parent.resolve() if orig.parent.exists() else orig.parent):
            orig = _home() / p.name
        orig.parent.mkdir(parents=True, exist_ok=True)
        to = _free(orig)
        shutil.move(str(p), str(to))
        (_info_dir() / f"{p.name}.trashinfo").unlink(missing_ok=True)
        back.append(_rel(to))
    return {"restored": back}


@router.post("/empty-trash")
def empty_trash() -> dict:
    n = 0
    for e in config.TRASH.iterdir():
        _gone(e)
        n += 1
    if _info_dir().is_dir():
        for f in _info_dir().glob("*.trashinfo"):
            f.unlink(missing_ok=True)
    return {"removed": n}


# ---------- archives ----------

class CompressIn(BaseModel):
    paths: list[str]
    name: str = ""


@router.post("/compress")
def compress(body: CompressIn) -> dict:
    """Entries of one folder into a .zip next to them."""
    if not body.paths or len(body.paths) > 2000:
        raise HTTPException(400, "Das geht so nicht.")
    sources = [place(x) for x in body.paths]
    where = sources[0].parent
    if any(s.parent != where for s in sources):
        raise HTTPException(400, "Nur Einträge aus einem Ordner.")
    _writable(where.resolve())
    name = _name(body.name) if body.name else (f"{sources[0].name}.zip" if len(sources) == 1 else "Archiv.zip")
    if not name.lower().endswith(".zip"):
        name += ".zip"
    dest = _free(where / name)
    tmp = dest.with_name(f".{dest.name}.akari-tmp")
    try:
        with tmp.open("wb") as out:
            _zip_into(out, [s.resolve() if s.is_symlink() else s for s in sources])
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)
    return {"path": _rel(dest)}


@router.post("/extract")
def extract(body: PathIn) -> dict:
    """A .zip or .tar(.gz/.xz/.bz2) into a new folder beside it; nothing may land outside that folder."""
    p = target(body.path)
    if not p.is_file():
        raise HTTPException(404, "Keine Datei.")
    stem, suf = _split(p.name)
    if suf.lower() not in ARCHIVES:
        raise HTTPException(415, "Das kann Dateien nicht entpacken (zip und tar gehen).")
    _writable(p.parent)
    dest = _free(p.parent / stem)
    dest.mkdir()
    base = dest.resolve()
    try:
        if suf.lower() == ".zip":
            with zipfile.ZipFile(p) as z:
                for m in z.infolist():
                    out = (base / m.filename).resolve()
                    if out != base and base not in out.parents:
                        raise HTTPException(400, f"„{m.filename}“ will aus dem Ordner hinaus: nicht entpackt.")
                z.extractall(base)
        else:
            with tarfile.open(p) as tf:
                tf.extractall(base, filter="data")     # no paths out, no devices, no setuid
    except HTTPException:
        shutil.rmtree(dest, ignore_errors=True)
        raise
    except (zipfile.BadZipFile, tarfile.TarError, OSError) as e:
        shutil.rmtree(dest, ignore_errors=True)
        raise HTTPException(400, f"Das Archiv lässt sich nicht entpacken: {e}")
    # an archive with one folder at the top: that folder, not a folder in a folder
    inner = list(dest.iterdir())
    if len(inner) == 1 and inner[0].is_dir() and not inner[0].is_symlink():
        tmp = p.parent / f".{inner[0].name}.akari-tmp"
        shutil.move(str(inner[0]), str(tmp))
        dest.rmdir()
        dest = _free(p.parent / inner[0].name)
        tmp.rename(dest)
    return {"path": _rel(dest)}
