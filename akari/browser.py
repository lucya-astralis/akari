"""Browser: Akari's own web browser, Chromium underneath. Runs in the session agent, as the user.

Not a Linux app in a VNC window: Chromium runs headless, without X, and
Akari is its face. Tabs, the address bar, history, dialogs (alert, confirm,
prompt), the menus of <select>, the context menu, downloads and uploads are
Akari's own interface in the browser; only what a page draws comes over, as
pictures of the active tab (the DevTools screencast), and the pointer and the
keys go back as Chromium input events.

Akari talks to Chromium over the DevTools protocol on a pipe
(--remote-debugging-pipe, fds 3 and 4), never on a port: a port on
localhost would be open to every account on the machine.

One Chromium per desktop, with its own profile in the desktop's folder: it
starts when the window opens and ends when the window closes. The open tabs
are kept and come back next time. A reload of the page in between keeps it
running: the window opens again and connects.

  /api/browser          GET: does this desktop's browser run
  /api/browser/ws       the window's line: state and pictures down, input and commands up
  /api/browser/upload   files from the computer for a page's <input type=file>
  DELETE /api/browser   the window closed: end Chromium"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import os
import re
import secrets
import shutil
import signal
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote_plus, urlsplit

from fastapi import APIRouter, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect

from . import config, desktops

router = APIRouter(prefix="/api/browser")

SEARCH = "https://duckduckgo.com/?q={}"
HOME_URL = "about:blank"
MAX_TABS = 40
MAX_UPLOAD = 512 * 1024 * 1024

# what a page may ask the pointer to look like: CSS keywords only, nothing else reaches the page of Akari
CURSORS = {"auto", "default", "none", "context-menu", "help", "pointer", "progress", "wait", "cell", "crosshair", "text",
           "vertical-text", "alias", "copy", "move", "no-drop", "not-allowed", "grab", "grabbing", "all-scroll",
           "col-resize", "row-resize", "n-resize", "e-resize", "s-resize", "w-resize", "ne-resize", "nw-resize",
           "se-resize", "sw-resize", "ew-resize", "ns-resize", "nesw-resize", "nwse-resize", "zoom-in", "zoom-out"}


def _binary() -> str | None:
    for name in ("chromium", "chromium-browser", "google-chrome"):
        if p := shutil.which(name):
            return p
    return None


class CDPError(Exception):
    pass


class CDP:
    """The DevTools protocol over Chromium's pipe: JSON messages ending in NUL."""

    def __init__(self, proc: asyncio.subprocess.Process, reader: asyncio.StreamReader, wfile) -> None:
        self.proc, self.reader, self.wfile = proc, reader, wfile
        self.n = 0
        self.pending: dict[int, asyncio.Future] = {}
        self.handlers: list = []
        self.closed = asyncio.Event()

    async def run(self) -> None:
        try:
            while True:
                data = await self.reader.readuntil(b"\0")
                try:
                    msg = json.loads(data[:-1])
                except ValueError:
                    continue
                if "id" in msg:
                    fut = self.pending.pop(msg["id"], None)
                    if fut and not fut.done():
                        if "error" in msg:
                            fut.set_exception(CDPError(msg["error"].get("message", "CDP")))
                        else:
                            fut.set_result(msg.get("result", {}))
                elif "method" in msg:
                    for h in self.handlers:
                        try:
                            h(msg["method"], msg.get("params", {}), msg.get("sessionId"))
                        except Exception:
                            pass
        except (asyncio.IncompleteReadError, ConnectionError, OSError, asyncio.LimitOverrunError):
            pass
        finally:
            self.closed.set()
            for fut in self.pending.values():
                if not fut.done():
                    fut.set_exception(CDPError("Chromium ist beendet."))
            self.pending.clear()

    def send(self, method: str, params: dict | None = None, session: str | None = None) -> asyncio.Future:
        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        if self.closed.is_set():
            fut.set_exception(CDPError("Chromium ist beendet."))
            return fut
        self.n += 1
        msg = {"id": self.n, "method": method, "params": params or {}}
        if session:
            msg["sessionId"] = session
        self.pending[self.n] = fut
        try:
            self.wfile.write(json.dumps(msg).encode() + b"\0")
        except OSError as e:
            self.pending.pop(self.n, None)
            fut.set_exception(CDPError(str(e)))
        return fut

    async def call(self, method: str, params: dict | None = None, session: str | None = None, timeout: float = 15) -> dict:
        return await asyncio.wait_for(self.send(method, params, session), timeout)

    def fire(self, method: str, params: dict | None = None, session: str | None = None) -> None:
        """Send and forget: errors (a tab that just closed) do not matter."""
        fut = self.send(method, params, session)
        fut.add_done_callback(lambda f: f.exception())


@dataclass
class Tab:
    id: str
    session: str | None = None
    url: str = ""
    title: str = ""
    loading: bool = False
    back: bool = False
    forward: bool = False
    icon: str | None = None
    crashed: bool = False
    frame: str | None = None          # the main frame's id
    want: str = ""                    # the address asked for, until the page has one of its own
    created: float = field(default_factory=time.monotonic)

    def public(self) -> dict:
        title = "" if self.title == "about:blank" else self.title
        title = title or _shown(self.url) or _shown(self.want) or "Neuer Tab"
        return {"id": self.id, "url": _shown(self.url) or _shown(self.want), "title": title,
                "loading": self.loading, "back": self.back, "forward": self.forward, "icon": self.icon, "crashed": self.crashed}


def _shown(url: str) -> str:
    return "" if url in ("about:blank", "chrome://newtab/", "chrome://new-tab-page/") else url


def to_url(text: str) -> str:
    """What was typed in the address bar: an address, or words to search for."""
    t = text.strip()
    if not t:
        return HOME_URL
    if re.match(r"^(https?|file|about|data|view-source):", t, re.I) or t.lower().startswith("chrome://"):
        return t
    if " " not in t and (re.match(r"^[\w.-]+\.[a-z]{2,}(:\d+)?([/?#].*)?$", t, re.I) or re.match(r"^localhost(:\d+)?([/?#].*)?$", t, re.I)
                         or re.match(r"^\d{1,3}(\.\d{1,3}){3}(:\d+)?([/?#].*)?$", t) or re.match(r"^\[[0-9a-f:]+\](:\d+)?", t, re.I)):
        local = re.match(r"^(localhost|127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|\[)", t, re.I) or t.split("/")[0].split(":")[0].endswith((".local", ".lan", ".home.arpa"))
        return ("http://" if local else "https://") + t
    return SEARCH.format(quote_plus(t))


# Akari's helper in each page, in a world of its own the page cannot see or change:
# a <select> opens Akari's menu instead of Chromium's (which a headless browser does not draw)
PAGE_SCRIPT = r"""
(() => {
  if (window.__akari) return; window.__akari = true;
  let open = null;
  const pick = (sel, rect) => {
    const opts = [];
    for (const el of sel.querySelectorAll('option')) {
      const g = el.parentElement && el.parentElement.tagName === 'OPTGROUP' ? el.parentElement.label : '';
      opts.push({ i: opts.length, label: (el.label || el.textContent || '').trim(), selected: el.selected,
                  disabled: el.disabled || !!(el.parentElement && el.parentElement.disabled), group: g });
    }
    open = sel;
    __akariSelect(JSON.stringify({ options: opts.slice(0, 500), x: rect.left, y: rect.bottom, w: rect.width }));
  };
  window.__akariPick = i => {
    const sel = open; open = null;
    if (!sel || i < 0) return;
    const el = sel.querySelectorAll('option')[i];
    if (!el || el.disabled || el.selected) return;
    el.selected = true;
    sel.dispatchEvent(new Event('input', { bubbles: true }));
    sel.dispatchEvent(new Event('change', { bubbles: true }));
  };
  addEventListener('mousedown', e => {
    const sel = e.target && e.target.closest && e.target.closest('select');
    if (!sel || sel.multiple || sel.size > 1 || sel.disabled || e.button !== 0) return;
    e.preventDefault();
    sel.focus();
    pick(sel, sel.getBoundingClientRect());
  }, true);
})();
"""

# what is under the pointer: for its shape and for the context menu (main world, the answer is checked)
PROBE = r"""
((x, y) => {
  const el = document.elementFromPoint(x, y);
  const a = el && el.closest && el.closest('a[href]');
  const img = el && el.closest && el.closest('img');
  const ed = el && (el.isContentEditable || /^(INPUT|TEXTAREA)$/.test(el.tagName));
  let cur = el ? getComputedStyle(el).cursor : 'default';
  if (cur === 'auto') cur = ed ? 'text' : a ? 'pointer' : (el && [...el.childNodes].some(n => n.nodeType === 3 && n.textContent.trim())) ? 'text' : 'default';
  const sel = String(getSelection() || '');
  return { cursor: cur, link: a ? a.href : '', img: img ? img.currentSrc || img.src : '', editable: !!ed, selection: sel.slice(0, 100000) };
})
"""

SELECTION = r"""
(() => {
  const a = document.activeElement;
  if (a && /^(INPUT|TEXTAREA)$/.test(a.tagName) && typeof a.selectionStart === 'number' && a.selectionStart !== a.selectionEnd)
    return a.value.slice(a.selectionStart, a.selectionEnd);
  return String(getSelection() || '');
})()
"""


def _clean_url(u: object, limit: int = 8192) -> str:
    u = str(u or "")
    return u if len(u) <= limit and re.match(r"^(https?|data|blob|file|about):", u, re.I) else ""


class Browser:
    def __init__(self, did: str, lang: str = "de-DE") -> None:
        self.did = did
        self.lang = lang
        self.cdp: CDP | None = None
        self.proc: asyncio.subprocess.Process | None = None
        self.tabs: dict[str, Tab] = {}
        self.order: list[str] = []
        self.active: str | None = None
        self.casting: str | None = None
        self.viewer: WebSocket | None = None
        self.viewer_gone: asyncio.Event | None = None
        self.out: asyncio.Queue | None = None
        self.size = (1024, 700, 1.0)
        self.dialog: dict | None = None
        self.chooser: dict | None = None
        self.select_ctx: tuple | None = None
        self.downloads: dict[str, dict] = {}
        self.ended = asyncio.Event()
        self.ready = asyncio.Event()
        self.lock = asyncio.Lock()
        self._save_task: asyncio.Task | None = None
        self._probe_at = 0.0
        self._frame_at = 0.0          # when the last picture of the tab in front came
        self._cast_at = 0.0           # when its screencast (re)started
        self._nudge: asyncio.Task | None = None
        self._probe_busy = False

    # ---------- files ----------
    def folder(self) -> Path:
        return desktops.folder(self.did) / "browser"

    def _session_file(self) -> Path:
        return self.folder() / "tabs.json"

    def _load_tabs(self) -> tuple[list[str], int]:
        try:
            data = json.loads(self._session_file().read_text(encoding="utf-8"))
            urls = [u for u in data.get("tabs", []) if isinstance(u, str) and _clean_url(u)][:MAX_TABS]
            return urls, int(data.get("active", 0))
        except (OSError, ValueError, TypeError):
            return [], 0

    def _save_now(self) -> None:
        # still bringing the last tabs back, or already ending (Chromium closes its tabs one by one):
        # what is open now is not the whole story
        if not self.ready.is_set() or self.ended.is_set():
            return
        def addr(t: Tab) -> str:
            return t.url if _shown(t.url) else _shown(t.want)
        tabs = [self.tabs[t] for t in self.order if t in self.tabs and addr(self.tabs[t])]
        urls = [addr(t) for t in tabs]
        idx = next((i for i, t in enumerate(tabs) if t.id == self.active), 0)
        with contextlib.suppress(OSError):
            self.folder().mkdir(parents=True, exist_ok=True)
            tmp = self._session_file().with_suffix(".tmp")
            tmp.write_text(json.dumps({"tabs": urls, "active": idx}, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self._session_file())

    def _save_soon(self) -> None:
        if self._save_task and not self._save_task.done():
            return

        async def later() -> None:
            await asyncio.sleep(1.5)
            self._save_now()
        self._save_task = asyncio.create_task(later())

    # ---------- start and end ----------
    async def start(self) -> None:
        exe = _binary()
        if not exe:
            raise HTTPException(503, "Chromium ist nicht installiert.")
        profile = self.folder() / "profile"
        profile.mkdir(parents=True, exist_ok=True)
        downloads = config.HOME / "Downloads"
        major = await _major(exe)
        cmd = [
            exe, "--headless=new", "--remote-debugging-pipe", f"--user-data-dir={profile}",
            "--no-first-run", "--no-default-browser-check", "--password-store=basic", "--disable-breakpad",
            "--disable-features=Translate,MediaRouter,OptimizationHints",
            f"--lang={self.lang}", f"--accept-lang={self.lang},{self.lang.split('-')[0]}", "--window-size=1024,700", "--hide-crash-restore-bubble",
            f"--user-agent=Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36",
            "about:blank",
        ]
        if os.path.exists("/.dockerenv"):      # no user namespaces in Akari's container
            cmd.insert(1, "--no-sandbox")
        env = {
            "HOME": str(config.HOME), "USER": config.NAME, "LOGNAME": config.NAME,
            "LANG": os.environ.get("LANG", "C.UTF-8"), "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "XDG_RUNTIME_DIR": os.environ.get("XDG_RUNTIME_DIR", str(config.user_run(os.getuid()))),
            "XDG_CACHE_HOME": str(config.HOME / ".cache"), "XDG_CONFIG_HOME": str(config.HOME / ".config"),
            "TMPDIR": str(config.CACHE / "tmp"),     # not /tmp: shared by every account, and often small
        }
        (config.CACHE / "tmp").mkdir(parents=True, exist_ok=True)
        r_in, w_in = os.pipe()     # Akari → Chromium (its fd 3)
        r_out, w_out = os.pipe()   # Chromium (its fd 4) → Akari

        def fds() -> None:
            os.dup2(r_in, 3)
            os.dup2(w_out, 4)

        config.CACHE.mkdir(parents=True, exist_ok=True)
        with open(config.CACHE / "browser.log", "ab", buffering=0) as log:
            self.proc = await asyncio.create_subprocess_exec(
                *cmd, env=env, cwd=config.HOME, stdin=asyncio.subprocess.DEVNULL, stdout=log, stderr=log,
                pass_fds=(3, 4), preexec_fn=fds, start_new_session=True)
        os.close(r_in)
        os.close(w_out)
        loop = asyncio.get_running_loop()
        reader = asyncio.StreamReader(limit=64 * 1024 * 1024)
        await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), os.fdopen(r_out, "rb", buffering=0))
        self.cdp = CDP(self.proc, reader, os.fdopen(w_in, "wb", buffering=0))
        self.cdp.handlers.append(self._event)
        asyncio.create_task(self.cdp.run())
        asyncio.create_task(self._watch())
        try:
            await self.cdp.call("Target.setDiscoverTargets", {"discover": True})
            with contextlib.suppress(CDPError):
                downloads.mkdir(parents=True, exist_ok=True)
                (self.folder() / "downloads").mkdir(parents=True, exist_ok=True)
                await self.cdp.call("Browser.setDownloadBehavior", {"behavior": "allowAndName", "downloadPath": str(self.folder() / "downloads"),
                                                                    "eventsEnabled": True})
            targets = (await self.cdp.call("Target.getTargets"))["targetInfos"]
            first = next((t for t in targets if t["type"] == "page"), None)
            urls, active = self._load_tabs()
            if first:
                await self._adopt(first)
            if urls:
                if first:
                    await self._navigate(self.tabs[first["targetId"]], urls[0])
                for u in urls[1:]:
                    await self.new_tab(u, activate=False)
                self.activate(self.order[min(active, len(self.order) - 1)] if self.order else None)
            elif first:
                self.activate(first["targetId"])
        except (CDPError, asyncio.TimeoutError, KeyError) as e:
            await self.stop()
            raise HTTPException(500, f"Chromium ließ sich nicht steuern: {e}")
        self.ready.set()

    async def _watch(self) -> None:
        await self.proc.wait()
        await self.stop(save=False)

    async def stop(self, save: bool = True) -> None:
        if self.ended.is_set():
            return
        if save and self.tabs:
            self._save_now()
        self.ended.set()
        if self._save_task:
            self._save_task.cancel()
        BROWSERS.pop(self.did, None)
        if self.cdp and not self.cdp.closed.is_set():
            with contextlib.suppress(Exception):
                await self.cdp.call("Browser.close", timeout=3)
        if self.proc and self.proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(self.proc.pid, signal.SIGTERM)
            try:
                await asyncio.wait_for(self.proc.wait(), 4)
            except asyncio.TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(self.proc.pid, signal.SIGKILL)
        self._push({"t": "ended"})

    # ---------- talking to the window ----------
    def _push(self, msg: dict | bytes) -> None:
        if self.out is not None:
            with contextlib.suppress(asyncio.QueueFull):
                self.out.put_nowait(msg)

    def state(self) -> dict:
        return {"t": "state", "tabs": [self.tabs[t].public() for t in self.order if t in self.tabs], "active": self.active}

    def _changed(self) -> None:
        self._push(self.state())
        self._save_soon()

    # ---------- tabs ----------
    async def _adopt(self, info: dict) -> Tab | None:
        tid = info["targetId"]
        if tid in self.tabs:
            return self.tabs[tid]
        tab = Tab(id=tid, url=info.get("url", ""), title=info.get("title", ""))
        self.tabs[tid] = tab
        opener = info.get("openerId")
        if opener in self.order:
            self.order.insert(self.order.index(opener) + 1, tid)
        else:
            self.order.append(tid)
        try:
            res = await self.cdp.call("Target.attachToTarget", {"targetId": tid, "flatten": True})
        except (CDPError, asyncio.TimeoutError):
            self.tabs.pop(tid, None)
            with contextlib.suppress(ValueError):
                self.order.remove(tid)
            return None
        tab.session = s = res["sessionId"]
        c = self.cdp
        w, h, dpr = self.size
        for method, params in (
            ("Page.enable", {}),
            ("Page.setLifecycleEventsEnabled", {"enabled": True}),
            ("Runtime.addBinding", {"name": "__akariSelect", "executionContextName": "akari"}),
            ("Page.addScriptToEvaluateOnNewDocument", {"source": PAGE_SCRIPT, "worldName": "akari", "runImmediately": True}),
            ("Page.setInterceptFileChooserDialog", {"enabled": True}),
            ("Emulation.setFocusEmulationEnabled", {"enabled": True}),
            ("Emulation.setDeviceMetricsOverride", {"width": w, "height": h, "deviceScaleFactor": dpr, "mobile": False}),
            ("Runtime.enable", {}),
        ):
            c.fire(method, params, s)
        # pages that are already open get the helper too (the first tab, a tab from window.open)
        with contextlib.suppress(CDPError, asyncio.TimeoutError, KeyError):
            tree = await c.call("Page.getFrameTree", session=s, timeout=5)
            tab.frame = tree["frameTree"]["frame"]["id"]
            world = await c.call("Page.createIsolatedWorld", {"frameId": tab.frame, "worldName": "akari"}, s, timeout=5)
            c.fire("Runtime.evaluate", {"expression": PAGE_SCRIPT, "contextId": world["executionContextId"]}, s)
        if opener and opener == self.active:
            self.activate(tid)          # window.open, target=_blank from the tab in front: show it
        self._changed()
        return tab

    async def new_tab(self, url: str = HOME_URL, activate: bool = True) -> None:
        if len(self.tabs) >= MAX_TABS:
            self._push({"t": "notice", "text": f"Mehr als {MAX_TABS} Tabs gehen nicht."})
            return
        res = await self.cdp.call("Target.createTarget", {"url": url or HOME_URL, "background": not activate})
        tid = res["targetId"]
        for _ in range(50):           # targetCreated adopts it; wait for that
            if tid in self.tabs and self.tabs[tid].session:
                break
            await asyncio.sleep(0.05)
        if tid not in self.tabs:
            info = {"targetId": tid, "url": url, "title": ""}
            await self._adopt(info)
        if tid in self.tabs:
            self.tabs[tid].want = url
        if activate:
            self.activate(tid)

    def activate(self, tid: str | None) -> None:
        if not tid or tid not in self.tabs:
            return
        self.active = tid
        self.cdp.fire("Target.activateTarget", {"targetId": tid})
        self._cast()
        self._changed()

    def close_tab(self, tid: str) -> None:
        if tid not in self.tabs:
            return
        if len(self.order) == 1:        # the last tab goes: an empty one stays, like any browser window
            asyncio.create_task(self.new_tab(HOME_URL))
        self.cdp.fire("Target.closeTarget", {"targetId": tid})

    def _gone(self, tid: str) -> None:
        if tid not in self.tabs:
            return
        i = self.order.index(tid) if tid in self.order else 0
        self.tabs.pop(tid, None)
        with contextlib.suppress(ValueError):
            self.order.remove(tid)
        if self.casting == tid:
            self.casting = None
        if self.active == tid:
            self.active = None
            if self.order:
                self.activate(self.order[min(i, len(self.order) - 1)])
        self._changed()

    def _tab_of(self, session: str | None) -> Tab | None:
        if not session:
            return None
        return next((t for t in self.tabs.values() if t.session == session), None)

    async def _history(self, tab: Tab) -> None:
        with contextlib.suppress(CDPError, asyncio.TimeoutError, KeyError):
            h = await self.cdp.call("Page.getNavigationHistory", session=tab.session, timeout=5)
            i, n = h["currentIndex"], len(h["entries"])
            if (tab.back, tab.forward) != (i > 0, i < n - 1):
                tab.back, tab.forward = i > 0, i < n - 1
                self._changed()

    async def _navigate(self, tab: Tab, url: str) -> None:
        tab.url = tab.want = url
        tab.loading = True
        self._changed()
        with contextlib.suppress(CDPError, asyncio.TimeoutError):
            await self.cdp.call("Page.navigate", {"url": url}, tab.session)

    async def _step(self, tab: Tab, by: int) -> None:
        with contextlib.suppress(CDPError, asyncio.TimeoutError, KeyError, IndexError):
            h = await self.cdp.call("Page.getNavigationHistory", session=tab.session)
            i = h["currentIndex"] + by
            if 0 <= i < len(h["entries"]):
                await self.cdp.call("Page.navigateToHistoryEntry", {"entryId": h["entries"][i]["id"]}, tab.session)

    # ---------- the picture ----------
    def _cast(self) -> None:
        """Pictures of the tab in front, while a window looks; none otherwise."""
        want = self.active if self.viewer else None
        if self.casting == want:
            return
        old = self.tabs.get(self.casting or "")
        if old and old.session:
            self.cdp.fire("Page.stopScreencast", session=old.session)
        self.casting = want
        tab = self.tabs.get(want or "")
        if tab and tab.session:
            w, h, dpr = self.size
            self.cdp.fire("Emulation.setDeviceMetricsOverride", {"width": w, "height": h, "deviceScaleFactor": dpr, "mobile": False}, tab.session)
            self.cdp.fire("Page.startScreencast", {"format": "jpeg", "quality": 80, "maxWidth": int(w * dpr), "maxHeight": int(h * dpr)}, tab.session)
            self._cast_at = time.monotonic()
            asyncio.create_task(self._first_picture(tab))

    def _watch_picture(self) -> None:
        """After input the page usually changes. If no picture follows, the screencast went silent
        (it can, when it starts just as a page moves to a new renderer): start it again."""
        if self._nudge and not self._nudge.done():
            return
        asked = time.monotonic()

        async def check() -> None:
            await asyncio.sleep(0.6)
            now = time.monotonic()
            if self.casting and self._frame_at < asked and now - self._cast_at > 1.5 and not self.ended.is_set():
                self._recast()
        self._nudge = asyncio.create_task(check())

    async def _first_picture(self, tab: Tab) -> None:
        """The screencast only sends when something changes: a page at rest would stay black."""
        with contextlib.suppress(CDPError, asyncio.TimeoutError, KeyError, ValueError):
            await asyncio.sleep(0.05)       # after the new size took effect
            r = await self.cdp.call("Page.captureScreenshot", {"format": "jpeg", "quality": 80}, tab.session, timeout=8)
            if self.casting == tab.id and self.out is not None and self.out.qsize() < self.out.maxsize - 8:
                self.out.put_nowait(base64.b64decode(r["data"]))

    def _recast(self) -> None:
        cur, self.casting = self.casting, None
        old = self.tabs.get(cur or "")
        if old and old.session:
            self.cdp.fire("Page.stopScreencast", session=old.session)
        self._cast()

    def resize(self, w: int, h: int, dpr: float) -> None:
        w, h = max(200, min(int(w), 3840)), max(120, min(int(h), 2160))
        dpr = max(1.0, min(float(dpr), 2.0))
        if (w, h, dpr) == self.size:
            return
        self.size = (w, h, dpr)
        for tab in self.tabs.values():
            if tab.session:
                self.cdp.fire("Emulation.setDeviceMetricsOverride", {"width": w, "height": h, "deviceScaleFactor": dpr, "mobile": False}, tab.session)
        self._recast()

    # ---------- what Chromium tells ----------
    def _event(self, method: str, p: dict, session: str | None) -> None:
        if method == "Page.screencastFrame":
            tab = self._tab_of(session)
            if tab and tab.id == self.casting:
                self._frame_at = time.monotonic()
            if tab and tab.id == self.casting and self.out is not None and self.out.qsize() < self.out.maxsize - 8:
                self.out.put_nowait(base64.b64decode(p["data"]))
                # the next picture only once this one went out (see the sender): no pile-up on a slow line
                self.out.put_nowait({"ack": p["sessionId"], "session": session})
            else:
                self.cdp.fire("Page.screencastFrameAck", {"sessionId": p["sessionId"]}, session)
            return
        if method == "Target.targetCreated":
            info = p["targetInfo"]
            if info["type"] == "page" and info["targetId"] not in self.tabs:
                asyncio.create_task(self._adopt(info))
        elif method == "Target.targetInfoChanged":
            info = p["targetInfo"]
            tab = self.tabs.get(info["targetId"])
            if tab and (tab.url, tab.title) != (info.get("url", ""), info.get("title", "")):
                if urlsplit(tab.url).netloc != urlsplit(info.get("url", "")).netloc:
                    tab.icon = None
                tab.url, tab.title = info.get("url", ""), info.get("title", "")
                self._changed()
        elif method == "Target.targetDestroyed":
            self._gone(p["targetId"])
        elif method == "Target.targetCrashed":
            tab = self.tabs.get(p["targetId"])
            if tab:
                tab.crashed, tab.loading = True, False
                self._changed()
        elif method == "Target.detachedFromTarget":
            tab = self.tabs.get(p.get("targetId", ""))
            if tab and tab.session == p.get("sessionId"):
                self._gone(tab.id)
        else:
            tab = self._tab_of(session)
            if tab:
                self._page_event(tab, method, p)
        if method.startswith("Browser.download"):
            self._download(method, p)

    def _page_event(self, tab: Tab, method: str, p: dict) -> None:
        main = lambda: p.get("frameId") in (None, tab.frame, tab.id)   # noqa: E731
        if method == "Page.frameStartedLoading" and main():
            if not tab.loading:
                tab.loading, tab.crashed = True, False
                self._changed()
        elif method == "Page.frameStoppedLoading" and main():
            if tab.loading:
                tab.loading = False
                self._changed()
            asyncio.create_task(self._info(tab))
            asyncio.create_task(self._icon(tab))
        elif method in ("Page.domContentEventFired", "Page.loadEventFired"):
            asyncio.create_task(self._info(tab))
        elif method == "Page.frameNavigated" and not p["frame"].get("parentId"):
            tab.frame = p["frame"]["id"]
            asyncio.create_task(self._history(tab))
            if tab.id == self.casting:
                # to another site the page gets a new renderer, and a screencast begun before may stay silent
                self._recast()
        elif method == "Page.navigatedWithinDocument":
            asyncio.create_task(self._history(tab))
            asyncio.create_task(self._info(tab))
        elif method == "Page.javascriptDialogOpening":
            self.dialog = {"session": tab.session, "tab": tab.id}
            if tab.id != self.active:
                self.activate(tab.id)
            self._push({"t": "dialog", "type": p.get("type"), "message": str(p.get("message", ""))[:4000],
                        "value": str(p.get("defaultPrompt", ""))[:4000], "origin": urlsplit(tab.url).netloc})
        elif method == "Page.javascriptDialogClosed":
            self.dialog = None
            self._push({"t": "dialog-closed"})
        elif method == "Page.fileChooserOpened":
            self.chooser = {"session": tab.session, "node": p.get("backendNodeId"), "multiple": p.get("mode") == "selectMultiple"}
            self._push({"t": "files", "multiple": self.chooser["multiple"]})
        elif method == "Runtime.bindingCalled" and p.get("name") == "__akariSelect" and tab.id == self.active:
            with contextlib.suppress(ValueError, TypeError):
                data = json.loads(p.get("payload", "{}"))
                self.select_ctx = (tab.session, p.get("executionContextId"))
                opts = [{"i": int(o["i"]), "label": str(o.get("label", ""))[:200], "selected": bool(o.get("selected")),
                         "disabled": bool(o.get("disabled")), "group": str(o.get("group", ""))[:200]} for o in data.get("options", [])[:500]]
                self._push({"t": "select", "options": opts})

    def _download(self, method: str, p: dict) -> None:
        if method == "Browser.downloadWillBegin":
            name = Path(str(p.get("suggestedFilename") or "Download")).name or "Download"
            self.downloads[p["guid"]] = {"name": name}
            self._push({"t": "download", "state": "begin", "name": name})
        elif method == "Browser.downloadProgress" and p.get("guid") in self.downloads:
            d = self.downloads[p["guid"]]
            if p.get("state") == "completed":
                self.downloads.pop(p["guid"], None)
                src = self.folder() / "downloads" / p["guid"]
                dest = _free(config.HOME / "Downloads", d["name"])
                try:
                    shutil.move(str(src), dest)
                    self._push({"t": "download", "state": "done", "name": dest.name, "path": f"Downloads/{dest.name}"})
                except OSError:
                    self._push({"t": "download", "state": "failed", "name": d["name"]})
            elif p.get("state") == "canceled":
                self.downloads.pop(p["guid"], None)
                self._push({"t": "download", "state": "failed", "name": d["name"]})

    async def _info(self, tab: Tab) -> None:
        """Address and title as they are now (Chromium does not always say when a title changes)."""
        with contextlib.suppress(CDPError, asyncio.TimeoutError, KeyError):
            info = (await self.cdp.call("Target.getTargetInfo", {"targetId": tab.id}, timeout=5))["targetInfo"]
            if (tab.url, tab.title) != (info.get("url", ""), info.get("title", "")):
                tab.url, tab.title = info.get("url", ""), info.get("title", "")
                self._changed()

    async def _icon(self, tab: Tab) -> None:
        """The site's little picture for the tab, fetched once per address."""
        if tab.icon or not tab.url.startswith(("http://", "https://")):
            return
        with contextlib.suppress(CDPError, asyncio.TimeoutError, KeyError):
            r = await self.cdp.call("Runtime.evaluate", {
                "expression": "(() => { const l = [...document.querySelectorAll('link[rel~=icon], link[rel=apple-touch-icon]')];"
                              " const b = l.find(x => /32|any/.test(x.sizes) || !x.sizes.length) || l[0];"
                              " return b ? b.href : new URL('/favicon.ico', location.href).href })()",
                "returnByValue": True}, tab.session, timeout=5)
            href = _clean_url(r["result"].get("value"))
            if href:
                tab.icon = await self._fetch_icon(tab, href)
                if tab.icon:
                    self._changed()

    async def _fetch_icon(self, tab: Tab, href: str) -> str | None:
        """Chromium loads it, as the page would: same address, same rules, no second client."""
        if href in _ICONS:
            return _ICONS[href]
        icon = None
        if href.startswith("data:image/") and len(href) < 200_000:
            icon = href
        elif href.startswith(("http://", "https://")):
            with contextlib.suppress(CDPError, asyncio.TimeoutError, KeyError, ValueError):
                r = (await self.cdp.call("Network.loadNetworkResource", {
                    "frameId": tab.frame or tab.id, "url": href,
                    "options": {"disableCache": False, "includeCredentials": False}}, tab.session, timeout=8))["resource"]
                stream = r.get("stream")
                if r.get("success") and stream and r.get("httpStatusCode") == 200:
                    data = b""
                    try:
                        while len(data) <= 150_000:
                            chunk = await self.cdp.call("IO.read", {"handle": stream, "size": 65536}, tab.session, timeout=5)
                            data += base64.b64decode(chunk["data"]) if chunk.get("base64Encoded") else chunk["data"].encode()
                            if chunk.get("eof"):
                                break
                    finally:
                        self.cdp.fire("IO.close", {"handle": stream}, tab.session)
                    ctype = next((v for k, v in (r.get("headers") or {}).items() if k.lower() == "content-type"), "").split(";")[0].strip().lower()
                    if data and len(data) <= 150_000:
                        kind = ctype if ctype.startswith("image/") else _sniff(data)
                        if kind:
                            icon = f"data:{kind};base64,{base64.b64encode(data).decode()}"
        if len(_ICONS) > 500:
            _ICONS.clear()
        _ICONS[href] = icon
        return icon

    # ---------- what the window asks ----------
    async def command(self, m: dict) -> None:
        t = m.get("t")
        tab = self.tabs.get(self.active or "")
        c = self.cdp
        if t == "size":
            self.resize(m.get("w", 1024), m.get("h", 700), m.get("dpr", 1))
        elif t == "mouse" and tab:
            self._mouse(tab, m)
        elif t == "key" and tab:
            self._key(tab, m)
        elif t == "text" and tab:
            c.fire("Input.insertText", {"text": str(m.get("text", ""))[:200000]}, tab.session)
        elif t == "go" and tab:
            await self._navigate(tab, to_url(str(m.get("text", ""))[:8192]))
        elif t == "back" and tab:
            await self._step(tab, -1)
        elif t == "forward" and tab:
            await self._step(tab, 1)
        elif t == "reload" and tab:
            tab.crashed = False
            c.fire("Page.reload", {"ignoreCache": bool(m.get("hard"))}, tab.session)
        elif t == "stop" and tab:
            c.fire("Page.stopLoading", session=tab.session)
        elif t == "new":
            url = to_url(str(m.get("text", ""))) if m.get("text") else HOME_URL
            await self.new_tab(url, activate=not m.get("background"))
        elif t == "close":
            self.close_tab(str(m.get("id")))
        elif t == "activate":
            self.activate(str(m.get("id")))
        elif t == "move":
            tid, to = str(m.get("id")), int(m.get("to", 0))
            if tid in self.order:
                self.order.remove(tid)
                self.order.insert(max(0, min(to, len(self.order))), tid)
                self._changed()
        elif t == "dialog" and self.dialog:
            d, self.dialog = self.dialog, None
            params = {"accept": bool(m.get("accept"))}
            if m.get("text") is not None:
                params["promptText"] = str(m["text"])[:100000]
            c.fire("Page.handleJavaScriptDialog", params, d["session"])
        elif t == "select" and self.select_ctx:
            session, ctx = self.select_ctx
            self.select_ctx = None
            c.fire("Runtime.evaluate", {"expression": f"__akariPick({int(m.get('i', -1))})", "contextId": ctx}, session)
        elif t == "files" and self.chooser:
            ch, self.chooser = self.chooser, None
            paths = [str(_upload_path(x)) for x in (m.get("ids") or []) if _upload_path(x)]
            if not ch["multiple"]:
                paths = paths[:1]
            if paths:
                c.fire("DOM.setFileInputFiles", {"files": paths, "backendNodeId": ch["node"]}, ch["session"])
        elif t == "probe" and tab:
            info = await self._probe(tab, m.get("x", 0), m.get("y", 0))
            self._push({"t": "probe", **(info or {})})
        elif t == "copy" and tab:
            with contextlib.suppress(CDPError, asyncio.TimeoutError, KeyError):
                r = await c.call("Runtime.evaluate", {"expression": SELECTION, "returnByValue": True}, tab.session, timeout=5)
                text = str(r["result"].get("value") or "")[:1_000_000]
                if text:
                    self._push({"t": "copied", "text": text})
                    if m.get("cut"):
                        c.fire("Input.dispatchKeyEvent", {"type": "rawKeyDown", "key": "Delete", "code": "Delete", "windowsVirtualKeyCode": 46}, tab.session)
                        c.fire("Input.dispatchKeyEvent", {"type": "keyUp", "key": "Delete", "code": "Delete", "windowsVirtualKeyCode": 46}, tab.session)

    def _mouse(self, tab: Tab, m: dict) -> None:
        kind = {"down": "mousePressed", "up": "mouseReleased", "move": "mouseMoved", "wheel": "mouseWheel"}.get(m.get("type"))
        if not kind:
            return
        x, y = float(m.get("x", 0)), float(m.get("y", 0))
        ev = {"type": kind, "x": x, "y": y, "modifiers": int(m.get("mods", 0)) & 15,
              "button": m.get("button", "none") if m.get("button") in ("left", "middle", "right", "back", "forward", "none") else "none",
              "buttons": int(m.get("buttons", 0)) & 31, "clickCount": max(0, min(int(m.get("clicks", 0)), 3))}
        if kind == "mouseWheel":
            ev.update(deltaX=float(m.get("dx", 0)), deltaY=float(m.get("dy", 0)), button="none")
        self.cdp.fire("Input.dispatchMouseEvent", ev, tab.session)
        if kind in ("mousePressed", "mouseWheel"):
            self._watch_picture()
        if kind == "mouseMoved":
            now = time.monotonic()
            if now - self._probe_at > 0.12 and not self._probe_busy:
                self._probe_at = now
                asyncio.create_task(self._cursor(tab, x, y))

    async def _probe(self, tab: Tab, x: float, y: float) -> dict | None:
        try:
            r = await self.cdp.call("Runtime.evaluate", {"expression": f"({PROBE})({float(x)}, {float(y)})", "returnByValue": True},
                                    tab.session, timeout=3)
            v = r["result"].get("value") or {}
        except (CDPError, asyncio.TimeoutError, KeyError):
            return None
        cur = str(v.get("cursor", "default")).split(",")[-1].strip()
        return {"cursor": cur if cur in CURSORS else "default", "link": _clean_url(v.get("link")), "img": _clean_url(v.get("img")),
                "editable": bool(v.get("editable")), "selection": str(v.get("selection") or "")[:100000]}

    async def _cursor(self, tab: Tab, x: float, y: float) -> None:
        self._probe_busy = True
        try:
            info = await self._probe(tab, x, y)
            if info:
                self._push({"t": "cursor", "cursor": info["cursor"]})
        finally:
            self._probe_busy = False

    def _key(self, tab: Tab, m: dict) -> None:
        key, code = str(m.get("key", ""))[:32], str(m.get("code", ""))[:32]
        mods = int(m.get("mods", 0)) & 15
        vk = int(m.get("keyCode", 0)) & 0xFFFF
        ev = {"key": key, "code": code, "modifiers": mods, "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk,
              "location": int(m.get("location", 0)) & 3, "autoRepeat": bool(m.get("repeat"))}
        if m.get("type") == "down":
            # a printable key without Ctrl/Alt types its character; the rest is a raw key (Enter, arrows, shortcuts)
            # (Ctrl+Alt is AltGr on a German keyboard: "@", "€", "{" are characters)
            plain = not (mods & 6) or (mods & 3) == 3
            text = key if len(key) == 1 and plain else ""
            if key == "Enter" and not (mods & 6):
                text = "\r"            # a character too: that is what submits a form
            if text:
                ev.update(type="keyDown", text=text, unmodifiedText=text)
            else:
                ev["type"] = "rawKeyDown"
        else:
            ev["type"] = "keyUp"
        self.cdp.fire("Input.dispatchKeyEvent", ev, tab.session)
        if ev["type"] != "keyUp":
            self._watch_picture()


BROWSERS: dict[str, Browser] = {}
_start_lock = asyncio.Lock()
_ICONS: dict[str, str | None] = {}


async def _major(exe: str) -> str:
    with contextlib.suppress(Exception):
        p = await asyncio.create_subprocess_exec(exe, "--version", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(p.communicate(), 10)
        if m := re.search(r"(\d+)\.\d+\.\d+", out.decode()):
            return m.group(1)
    return "140"


def _sniff(data: bytes) -> str | None:
    """What kind of picture, for a server that does not say."""
    if data.startswith(b"\x89PNG"):
        return "image/png"
    if data.startswith(b"\x00\x00\x01\x00"):
        return "image/x-icon"
    if data.startswith((b"GIF8",)):
        return "image/gif"
    if data.startswith(b"\xff\xd8"):
        return "image/jpeg"
    if data[:12].startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    if b"<svg" in data[:512]:
        return "image/svg+xml"
    return None


def _free(folder: Path, name: str) -> Path:
    """A name in the folder nothing has yet: "Bild.png", then "Bild (2).png"."""
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / name
    stem, suf = p.stem, p.suffix
    n = 2
    while p.exists():
        p = folder / f"{stem} ({n}){suf}"
        n += 1
    return p


def _uploads() -> Path:
    return config.CACHE / "browser-uploads"


def _upload_path(uid: object) -> Path | None:
    uid = str(uid)
    if not re.match(r"^[A-Za-z0-9_-]{8,40}\Z", uid):
        return None
    d = _uploads() / uid
    files = [f for f in d.iterdir() if f.is_file()] if d.is_dir() else []
    return files[0] if files else None


async def get(did: str, lang: str = "de-DE") -> Browser:
    async with _start_lock:
        b = BROWSERS.get(did)
        if b and not b.ended.is_set():
            return b
        b = BROWSERS[did] = Browser(did, lang)
        try:
            await b.start()
        except BaseException:
            BROWSERS.pop(did, None)
            raise
        return b


# ---------- routes ----------
@router.get("")
def status(request: Request) -> dict:
    did = desktops.current(request)
    b = BROWSERS.get(did or "")
    return {"installed": bool(_binary()), "running": bool(b and not b.ended.is_set())}


@router.delete("")
async def quit_browser(request: Request) -> dict:
    did = desktops.current(request)
    async with _start_lock:      # a window closed while its browser was still starting: wait for it, then end it
        pass
    b = BROWSERS.get(did or "")
    if b:
        await b.stop()
    return {"ok": True}


@router.post("/upload")
async def upload(request: Request, file: UploadFile) -> dict:
    """A file from the computer for a page's file field: it waits in the cache, Chromium reads it from there."""
    desktops.need(request)
    d = _uploads()
    # what earlier pages were given is cleared after a day
    with contextlib.suppress(OSError):
        for old in d.iterdir() if d.is_dir() else []:
            if time.time() - old.stat().st_mtime > 86400:
                shutil.rmtree(old, ignore_errors=True)
    uid = secrets.token_urlsafe(12)
    folder = d / uid
    folder.mkdir(parents=True, mode=0o700)
    name = Path(file.filename or "Datei").name.replace("/", "_") or "Datei"
    size = 0
    with open(folder / name, "wb") as out:
        while chunk := await file.read(1024 * 1024):
            size += len(chunk)
            if size > MAX_UPLOAD:
                out.close()
                shutil.rmtree(folder, ignore_errors=True)
                raise HTTPException(413, "Die Datei ist zu groß für den Browser (höchstens 512 MB).")
            out.write(chunk)
    return {"id": uid, "name": name}


@router.websocket("/ws")
async def stream(ws: WebSocket) -> None:
    did = desktops.current(ws)
    await ws.accept()
    if not did:
        await ws.close(code=4409)
        return
    # Chromium speaks the language Akari shows (its own texts, and what pages are asked for)
    lang = ws.query_params.get("lang", "")
    lang = lang if re.match(r"^[a-z]{2}(-[A-Z]{2})?\Z", lang) else "de-DE"
    try:
        b = await get(did, lang)
    except HTTPException as e:
        await ws.send_json({"t": "error", "text": e.detail})
        await ws.close(code=4500)
        return
    if b.viewer_gone:
        b.viewer_gone.set()               # another tab of the computer had it: this one takes over
    gone = b.viewer_gone = asyncio.Event()
    out: asyncio.Queue = asyncio.Queue(maxsize=256)
    b.viewer, b.out, b.casting = ws, out, None
    b._cast()
    await ws.send_json(b.state())

    async def down() -> None:
        while True:
            msg = await out.get()
            if isinstance(msg, bytes):
                await ws.send_bytes(msg)
            elif "ack" in msg:
                b.cdp.fire("Page.screencastFrameAck", {"sessionId": msg["ack"]}, msg["session"])
            else:
                await ws.send_json(msg)
                if msg.get("t") == "ended":
                    return

    async def up() -> None:
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                return
            with contextlib.suppress(ValueError, TypeError):
                m = json.loads(msg.get("text") or "{}")
                if isinstance(m, dict):
                    try:
                        await b.command(m)
                    except (CDPError, asyncio.TimeoutError):
                        pass

    tasks = [asyncio.create_task(down()), asyncio.create_task(up()), asyncio.create_task(gone.wait()), asyncio.create_task(b.ended.wait())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    except WebSocketDisconnect:
        pass
    finally:
        for t in tasks:
            t.cancel()
        if b.viewer is ws:
            b.viewer, b.out = None, None
            if not b.ended.is_set():
                b._cast()
        with contextlib.suppress(Exception):
            await ws.close(code=4000 if b.ended.is_set() else (4001 if gone.is_set() else 1000))


async def end(did: str) -> None:
    """The desktop goes: its browser with it (the profile goes with the desktop's folder)."""
    b = BROWSERS.get(did)
    if b:
        await b.stop(save=False)


def running(did: str) -> bool:
    b = BROWSERS.get(did)
    return bool(b and not b.ended.is_set())


async def stop_all() -> None:
    for b in list(BROWSERS.values()):
        await b.stop()
