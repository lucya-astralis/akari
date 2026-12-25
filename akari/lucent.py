"""Lucent, connector contract 1 (lucent/CONNECTOR.md). Runs in akarid.

Lucent manages Akari OS; Akari keeps its own interface and keeps working
when Lucent is gone. What Lucent gets is only this contract:

  pairing            an admin enters Lucent's one-time code in Einstellungen
                     → Lucent (or `python -m akari --lucent-join URL CODE`).
                     The pairing lives in /var/lib/akari/lucent.json, root only:
                     the OIDC client secret and a hash of the connector secret.
  /lucent/v1/*       manifest, status, three maintenance actions, six pages
                     Lucent draws itself (Übersicht, Rollen, Dienste, VPN,
                     Konten, System), the outbox of events (outbox.py) and
                     how the machine is, for the monitoring (machine.py),
                     each request with the connector secret as Bearer.
  /auth/lucent       "Mit Lucent anmelden": OIDC code flow with PKCE, ID token
                     HS256 checked with the client secret.

Who is who: an Akari account is a Linux user, so Lucent never makes one by
signing in. A person links their account once, signed in to Akari, under
Einstellungen → Konto ("Mit Lucent verknüpfen"); after that the login screen
lets them in with Lucent. Writes from Lucent's pages (accounts, SSH) carry
the Lucent person; Akari does them only when that person is linked to an
Akari admin, whatever Lucent itself allowed."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import hmac
import html
import json
import os
import secrets
import sys
import shutil
import time
import urllib.parse

import httpx
from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel

from . import accounts, agents, auth, config, host, machine, outbox, proxy, roles, services, ssh, stacks, vpn

CONTRACT = 1
FILE = config.SYSTEM / "lucent.json"
STATE_COOKIE = "akari_lucent"
PENDING_TTL = 600.0
SKEW = 60

router = APIRouter()
_pending: dict[str, dict] = {}

# the Schein mark, in fills Lucent keeps (no classes, no styles)
ICON = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 95.64 100">'
        '<path fill="#7c5cff" d="M40.4 0L51.4 0L11 100L0 100Z"/>'
        '<path fill="#8f8ca3" d="M51.14 14L75.14 14L40.39 100L16.39 100Z"/>'
        '<path fill="#5b5970" d="M71.64 36L95.64 36L69.79 100L45.79 100Z"/></svg>')


class LucentError(RuntimeError):
    pass


# ---------- the pairing file ----------

def pairing() -> dict | None:
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write(data: dict) -> None:
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, FILE)


def _backchannel(p: dict) -> str:
    """Where akarid calls Lucent: the address it joined with (maybe an inside one)."""
    return (p.get("lucent_url") or p["issuer"]).rstrip("/")


async def _post(url: str, *, json_body: dict | None = None, form: dict | None = None,
                basic: tuple[str, str] | None = None) -> dict:
    try:
        async with httpx.AsyncClient(timeout=10, headers={"User-Agent": f"akari-os/{config.VERSION}"}) as c:
            r = await c.post(url, json=json_body, data=form, auth=basic)
    except httpx.HTTPError as e:
        raise LucentError(f"Lucent ist unter {url} nicht erreichbar ({type(e).__name__}).") from None
    try:
        body = r.json()
    except ValueError:
        body = {}
    if r.status_code >= 400:
        detail = body.get("detail") or body.get("error_description") or body.get("error") or r.reason_phrase
        raise LucentError(f"Lucent antwortet {r.status_code}: {detail}")
    return body


async def join(lucent_url: str, code: str, ui_url: str, base_url: str | None = None) -> dict:
    if pairing():
        raise LucentError("Akari ist schon mit Lucent gekoppelt. Zuerst entkoppeln.")
    lucent_url, ui_url = lucent_url.strip().rstrip("/"), ui_url.strip().rstrip("/")
    base_url = (base_url or ui_url).strip().rstrip("/")
    for u in (lucent_url, ui_url, base_url):
        if not u.startswith(("http://", "https://")):
            raise LucentError("Adressen beginnen mit http:// oder https://.")
    secret = secrets.token_urlsafe(32)
    answer = await _post(f"{lucent_url}/api/connect/pair", json_body={
        "code": code.strip().upper(), "kind": "akari", "name": config.HOSTNAME, "base_url": base_url,
        "ui_url": ui_url, "version": config.installed_version(), "redirect_uris": [f"{ui_url}/auth/lucent/callback"],
        "connector_secret": secret, "id_token_alg": "HS256"})
    data = {"issuer": str(answer["issuer"]).rstrip("/"), "lucent_url": lucent_url, "tool_id": answer.get("tool_id"),
            "client_id": answer["client_id"], "client_secret": answer["client_secret"],
            "connector_secret_sha256": hashlib.sha256(secret.encode()).hexdigest(),
            "ui_url": ui_url, "base_url": base_url, "paired_at": int(time.time())}
    _write(data)
    return data


def leave() -> bool:
    try:
        FILE.unlink()
    except FileNotFoundError:
        return False
    return True


def info() -> dict | None:
    p = pairing()
    if not p:
        return None
    return {"issuer": p["issuer"], "ui_url": p["ui_url"], "base_url": p["base_url"], "since": p["paired_at"]}


# ---------- the connector API: Lucent asks ----------

def _require(request: Request) -> dict:
    p = pairing()
    if not p:
        raise HTTPException(404, "Akari ist nicht mit Lucent gekoppelt.")
    header = request.headers.get("authorization", "")
    sent = header[7:] if header.lower().startswith("bearer ") else ""
    if not sent or not hmac.compare_digest(hashlib.sha256(sent.encode()).hexdigest(), p["connector_secret_sha256"]):
        raise HTTPException(401, "Falsches Connector-Geheimnis.")
    return p


def _who(p: dict, by) -> accounts.Account | None:
    """The Akari account of the Lucent person a write comes from, if linked."""
    if isinstance(by, dict) and by.get("sub"):
        return accounts.by_lucent(f"{p['issuer']}#{by['sub']}")
    return None


def _need_admin(p: dict, by) -> accounts.Account:
    a = _who(p, by)
    if not a or not a.admin:
        raise HTTPException(403, "Das geht nur für Lucent-Personen, die mit einem Akari-Konto verknüpft sind, das verwalten darf "
                                 "(in Akari: Einstellungen → Konto → Mit Lucent verknüpfen).")
    return a


def _gb(n: float) -> str:
    return f"{n / 1024 ** 3:.1f}".replace(".", ",")


def _uptime() -> str:
    try:
        up = int(float(open("/proc/uptime").read().split()[0]))
    except OSError:
        return "–"
    d, h, m = up // 86400, up % 86400 // 3600, up % 3600 // 60
    return f"{d} T {h} h" if d else f"{h} h {m} min"


def _os() -> str:
    return f"{config.os_name()} · {config.base()}"


async def _figures() -> dict:
    from . import stats
    cpu, _ = await stats._cpu()
    mem = stats._mem()
    disk = shutil.disk_usage("/")
    return {"cpu": cpu, "mem": mem, "disk": disk, "load": os.getloadavg()}


def _signed_in() -> list[accounts.Account]:
    return [a for a in accounts.all() if agents.running(a.uid)]


@router.get("/lucent/v1/manifest")
def manifest(request: Request) -> dict:
    p = _require(request)
    return {
        "contract": CONTRACT, "kind": "akari", "name": config.HOSTNAME, "version": config.installed_version(),
        "ui_url": p["ui_url"], "description": "Desktop im Browser mit einem echten Debian darunter", "icon": ICON,
        "actions": [
            {"id": "logout-all", "label": "Alle abmelden", "danger": True,
             "description": "Beendet die Sitzungen und Programme aller Konten. Dateien bleiben."},
            {"id": "updates", "label": "Updates installieren", "danger": False,
             "description": "Bringt alle Pakete mit apt auf den neuen Stand. Wird Akari selbst aktualisiert, startet es neu."},
            {"id": "restart-failed", "label": "Fehlgeschlagene Dienste neu starten", "danger": False,
             "description": "Startet jeden Dienst neu, den systemd als fehlgeschlagen führt."},
        ],
        "pages": [
            {"id": "uebersicht", "label": "Übersicht", "icon": "chart", "after": "start",
             "alone": True},
            {"id": "stacks", "label": "Stacks", "icon": "list"},
            {"id": "rollen", "label": "Rollen", "icon": "box"},
            {"id": "dienste", "label": "Dienste", "icon": "gear"},
            {"id": "vpn", "label": "VPN", "icon": "globe"},
            {"id": "konten", "label": "Konten", "icon": "users"},
            {"id": "system", "label": "System", "icon": "server"},
        ],
        "events": {"emits": list(outbox.TYPES)},
        "provides": ["machine"],
    }


@router.get("/lucent/v1/machine")
def machine_report(request: Request) -> dict:
    """How this server is, for the monitoring (section 8): Lucent asks once a minute."""
    _require(request)
    return machine.report()


@router.get("/lucent/v1/status")
async def status(request: Request) -> dict:
    _require(request)
    f = await _figures()
    accts = accounts.all()
    on = await asyncio.to_thread(_signed_in)     # asks systemctl: not on the event loop
    mem_pct = 100 * f["mem"]["used"] / max(1, f["mem"]["total"])
    disk_pct = 100 * f["disk"].used / max(1, f["disk"].total)
    warn = disk_pct > 90 or mem_pct > 92
    sshd = await ssh.info()
    upgradable = await asyncio.to_thread(host.upgradable)
    linked = sum(1 for a in accts if a.lucent_sub)
    failed = await asyncio.to_thread(watch)
    here = [r["name"] for r in await asyncio.to_thread(roles.roles) if r["state"] == "installed"]
    sk = await asyncio.to_thread(_stacks_brief)
    warn = warn or bool(failed) or bool(sk and sk["bad"])
    return {
        "state": "warn" if warn else "ok",
        "summary": f"{len(accts)} Konten, {len(on)} angemeldet" + (f", {len(failed)} Dienste fehlgeschlagen" if failed else ""),
        "cards": [
            {"label": "Konten", "value": str(len(accts)), "unit": None, "state": None,
             "note": f"{sum(a.admin for a in accts)} verwalten"},
            {"label": "Angemeldet", "value": str(len(on)), "unit": None, "state": None,
             "note": ", ".join(a.name for a in on) or "niemand"},
            {"label": "CPU", "value": f"{f['cpu']:.0f}", "unit": "%", "state": None,
             "note": f"Last {f['load'][0]:.2f}".replace(".", ",")},
            {"label": "Speicherplatz", "value": f"{disk_pct:.0f}", "unit": "%", "state": "warn" if disk_pct > 90 else None,
             "note": f"{_gb(f['disk'].used)} von {_gb(f['disk'].total)} GB"},
        ],
        "facts": [
            {"label": "System", "value": _os()},
            {"label": "Version", "value": config.installed_version()},
            {"label": "Rechner", "value": config.HOSTNAME},
            {"label": "Kernel", "value": os.uname().release},
            {"label": "Läuft seit", "value": _uptime()},
            {"label": "SSH", "value": f"an, Port {sshd['port']}" if sshd["enabled"] else "aus"},
            {"label": "Updates", "value": f"{len(upgradable)} verfügbar" if upgradable else "aktuell"},
            {"label": "Mit Lucent verknüpft", "value": f"{linked} von {len(accts)} Konten"},
            {"label": "Rollen", "value": ", ".join(here) or "keine"},
            {"label": "Dienste", "value": f"{len(failed)} fehlgeschlagen: {', '.join(failed[:3])}" if failed else "alle laufen"},
            *([{"label": "Stacks", "value": f"{sk['running']} von {sk['total']} laufen"
                + (f", {sk['updates']} mit Updates" if sk["updates"] else "") + (f", {sk['bad']} mit Problemen" if sk["bad"] else "")}] if sk else []),
        ],
    }


def _stacks_brief() -> dict | None:
    """For the status: how many stacks run, have updates, have trouble (without asking each container: fast)."""
    try:
        if not stacks.installed():
            return None
        ov = stacks.overview(with_updates=False)
    except Exception:
        return None
    if not ov["stacks"]:
        return None
    seen = stacks.load().get("seen_updates") or {}
    return {"total": len(ov["stacks"]), "running": sum(1 for x in ov["stacks"] if x["state"] == "running"),
            "updates": sum(1 for x in ov["stacks"] if seen.get(x["name"])),
            "bad": sum(1 for x in ov["stacks"] if x["state"] == "partial" or x["unhealthy"] or (x["last"] and not x["last"]["ok"]))}


class ActionIn(BaseModel):
    by: str | dict | None = None
    person: dict | None = None       # {sub, email, name}; `by` names only the e-mail, which can change hands


@router.post("/lucent/v1/sessions/end")
def end_sessions(request: Request, body: dict = Body(...)) -> dict:
    """This Lucent person was switched off there or may do less here: what they
    opened with Lucent ends, open terminals too. Sessions with the account's own
    password stay; that account is switched off in Akari."""
    p = _require(request)
    sub = body.get("sub")
    if not isinstance(sub, str) or not sub:
        raise HTTPException(422, "Es fehlt, wer gemeint ist (sub).")
    n = auth.end_lucent(f"{p['issuer']}#{sub}")
    if n:
        print(f"akari: Lucent hat {n} Anmeldung(en) von {p['issuer']}#{sub} beendet", file=sys.stderr, flush=True)
    return {"ended": n}


@router.post("/lucent/v1/actions/{aid}")
async def action(aid: str, body: ActionIn, request: Request) -> dict:
    p = _require(request)
    if not (body.person or {}).get("sub"):
        raise HTTPException(403, "Dieses Lucent sagt noch nicht, wer die Aktion startet. Bitte Lucent aktualisieren.")
    _need_admin(p, body.person)
    if aid == "logout-all":
        n = 0
        for a in accounts.all():
            if await asyncio.to_thread(agents.running, a.uid):
                n += 1
            auth.end_all(a.name)
            await agents.stop(a.uid)
        return {"ok": True, "message": f"{n} Konten abgemeldet." if n else "Es war niemand angemeldet."}
    if aid == "updates":
        n = len(await asyncio.to_thread(host.upgradable))
        if not n:
            return {"ok": True, "message": "Alles ist aktuell."}
        try:
            await asyncio.to_thread(host.start, "install")
        except host.HostError as e:
            return {"ok": False, "message": str(e)}
        return {"ok": True, "message": f"apt installiert {n} Updates."}
    if aid == "restart-failed":
        done, bad = [], []
        for name in await asyncio.to_thread(services.failed):
            try:
                await asyncio.to_thread(services.act, name, "restart")
                done.append(name)
            except services.ServiceError:
                bad.append(name)
        if not done and not bad:
            return {"ok": True, "message": "Kein Dienst ist fehlgeschlagen."}
        return {"ok": not bad, "message": (f"Neu gestartet: {', '.join(done)}." if done else "")
                + (f" Nicht neu gestartet: {', '.join(bad)}." if bad else "")}
    raise HTTPException(404, "Diese Aktion gibt es nicht.")


# ---------- events: the outbox (outbox.py) ----------

def watch() -> list[str]:
    """The services that have failed now; one that failed since the last look, or runs again, is an event."""
    try:
        now = sorted(services.failed())
    except Exception:
        return []
    before = outbox.remember("failed", now)
    if isinstance(before, list):
        for name in sorted(set(now) - set(before)):
            outbox.emit("service.failed", name, {"unit": name})
        for name in sorted(set(before) - set(now)):
            outbox.emit("service.recovered", name, {"unit": name})
    return now


@router.get("/lucent/v1/events")
async def events(request: Request, after: int = 0, limit: int = 200) -> dict:
    _require(request)
    # Lucent looks once a minute: the time to notice what ended since (an apt job, a service)
    if await asyncio.to_thread(host.running) is None and await asyncio.to_thread(lambda: host._state().get("job")):
        await asyncio.to_thread(host.updates)
    await asyncio.to_thread(watch)
    with contextlib.suppress(Exception):
        await asyncio.to_thread(stacks.watch)            # containers that died or turned unhealthy
    return {"events": await asyncio.to_thread(outbox.after, max(0, after), limit)}


# ---------- pages Lucent draws ----------

def _badges(a: accounts.Account) -> list[dict]:
    out = []
    if a.admin:
        out.append({"label": "Verwaltet", "tone": "acc"})
    if agents.running(a.uid):
        out.append({"label": "Angemeldet", "tone": "ok"})
    if a.lucent_sub:
        out.append({"label": "Lucent"})
    if a.ssh_password:
        out.append({"label": "SSH-Passwort", "tone": "warn"})
    return out


def _initials(a: accounts.Account) -> str:
    parts = (a.fullname or a.name).split()
    return "".join(x[0] for x in parts[:2]).upper() or a.name[:1].upper()


async def _page_overview() -> dict:
    f = await _figures()
    on = await asyncio.to_thread(_signed_in)
    mem = f["mem"]
    return {
        "title": "Übersicht", "lead": f"{_os()} auf {config.HOSTNAME}, läuft seit {_uptime()}.",
        "sections": [
            {"id": "zahlen", "title": "Jetzt", "kind": "stats", "items": [
                {"label": "CPU", "value": f"{f['cpu']:.0f} %", "note": f"Last {f['load'][0]:.2f}".replace(".", ",")},
                {"label": "Arbeitsspeicher", "value": f"{_gb(mem['used'])} GB", "note": f"von {_gb(mem['total'])} GB"},
                {"label": "Speicherplatz", "value": f"{_gb(f['disk'].used)} GB", "note": f"von {_gb(f['disk'].total)} GB",
                 "tone": "warn" if f["disk"].used / max(1, f["disk"].total) > .9 else None},
                {"label": "Angemeldet", "value": str(len(on)), "note": f"von {len(accounts.all())} Konten"},
            ]},
            {"id": "angemeldet", "title": "Wer angemeldet ist", "kind": "rows", "size": "half",
             "empty": "Gerade ist niemand angemeldet.",
             "items": [{"title": a.fullname, "sub": a.name, "initials": _initials(a),
                        **({"thumb": f"avatar/{a.name}"} if a.avatar else {}),
                        "meta": f"{sum(1 for s in auth.SESSIONS.values() if s.name == a.name)} Browser",
                        "actions": [{"id": "abmelden", "label": "Abmelden", "danger": True, "icon": "x",
                                     "confirm": f"{a.fullname} abmelden? Offene Programme werden beendet.",
                                     "values": {"name": a.name}}]} for a in on]},
            {"id": "speicher", "title": "Speicher", "kind": "ring", "size": "half", "unit": "GB",
             "center": f"{100 * f['disk'].used / max(1, f['disk'].total):.0f} %", "sub": "belegt", "ranked": False,
             "items": [{"label": "Belegt", "value": round(f["disk"].used / 1024 ** 3, 1)},
                       {"label": "Frei", "value": round(f["disk"].free / 1024 ** 3, 1), "tone": "ok"}]},
        ],
    }


def _page_accounts() -> dict:
    accts = accounts.all()
    first = not accts       # a fresh Akari from the store: the first account is made here
    return {
        "title": "Konten",
        "lead": ("Noch gibt es kein Konto. Das erste darf verwalten und ist gleich mit deinem Lucent-Konto verknüpft: "
                 "danach meldest du dich in Akari mit Lucent an.") if first
                else "Jedes Konto ist ein Linux-Benutzer mit eigenem Home. Verwalten heißt: sudo und apt.",
        "sections": [{"id": "konten", "title": "Konten", "kind": "cards", "shape": "square", "items": [{
            "title": a.fullname, "sub": a.name, "initials": _initials(a), "badges": _badges(a),
            **({"img": f"avatar/{a.name}", "img_alt": a.fullname} if a.avatar else {}),
            "facts": [{"label": "UID", "value": str(a.uid)},
                      {"label": "Seit", "value": time.strftime("%d.%m.%Y", time.localtime(a.created))}]
                     + ([{"label": "Lucent", "value": a.lucent_email}] if a.lucent_email else []),
            "actions": [
                {"id": "admin", "label": "Verwalten entziehen" if a.admin else "Verwalten erlauben", "icon": "users",
                 "values": {"name": a.name, "admin": "0" if a.admin else "1"}},
                {"id": "passwort", "label": "Passwort setzen", "icon": "edit", "values": {"name": a.name},
                 "fields": [{"name": "password", "label": "Neues Passwort", "type": "password", "required": True,
                             "help": f"Mindestens {accounts.PW_MIN} Zeichen. Gilt auch für sudo und SSH."}]},
                {"id": "abmelden", "label": "Abmelden", "icon": "x", "danger": True, "values": {"name": a.name},
                 "confirm": f"{a.fullname} abmelden? Offene Programme werden beendet."},
                {"id": "loeschen", "label": "Löschen", "icon": "trash", "danger": True, "values": {"name": a.name},
                 "confirm": f"Das Konto {a.name}, sein Home und alles darin sind danach weg."},
            ]} for a in accts]}],
        "actions": [{"id": "neu", "label": "Erstes Konto anlegen" if first else "Konto anlegen", "icon": "plus", "submit": "Anlegen",
                     "fields": [
            {"name": "fullname", "label": "Name", "type": "text", "placeholder": "So, wie die Person heißt"},
            {"name": "name", "label": "Benutzername", "type": "text", "required": True,
             "help": "Kleinbuchstaben, Ziffern, - und _. So heißt das Konto im Terminal."},
            {"name": "password", "label": "Passwort", "type": "password", "required": True,
             "help": f"Mindestens {accounts.PW_MIN} Zeichen. Für die Anmeldung ohne Lucent, sudo und SSH."},
        ] + ([] if first else [{"name": "admin", "label": "Darf verwalten (sudo, apt, Konten)", "type": "checkbox"}])}],
    }


async def _page_system() -> dict:
    sshd = await ssh.info()
    up = await asyncio.to_thread(host.updates)
    p = pairing() or {}
    return {
        "title": "System",
        "sections": [
            {"id": "system", "title": "System", "kind": "kv", "size": "half", "items": [
                {"label": "System", "value": _os()}, {"label": "Akari", "value": config.installed_version()},
                {"label": "Rechner", "value": config.HOSTNAME}, {"label": "Kernel", "value": os.uname().release},
                {"label": "Läuft seit", "value": _uptime()},
                {"label": "Lucent", "value": f"gekoppelt seit {time.strftime('%d.%m.%Y', time.localtime(p.get('paired_at', 0)))}"},
            ]},
            {"id": "ssh", "title": "SSH", "kind": "kv", "size": "half",
             "lead": "Anmelden mit Schlüssel; mit Passwort nur, wo das Konto es erlaubt.",
             "items": [{"label": "Zustand", "value": "an" if sshd["enabled"] else "aus", "tone": "ok" if sshd["running"] else None},
                       {"label": "Port", "value": str(sshd["port"])}]
                      + ([{"label": "Von außen", "value": sshd["public"]}] if sshd.get("public") else [])
                      + [{"label": "Schlüssel des Rechners", "value": fp} for fp in sshd["fingerprints"]],
             "actions": [{"id": "ssh", "label": "SSH ausschalten" if sshd["enabled"] else "SSH einschalten",
                          "icon": "server", "danger": bool(sshd["enabled"]), "values": {"on": "0" if sshd["enabled"] else "1"}}]},
            {"id": "updates", "title": "Updates", "kind": "rows",
             "lead": "Was apt auf den neuen Stand bringen würde. Installieren: Aktion „Updates installieren“.",
             "empty": "Alles ist aktuell.",
             "meta": {"install": "wird installiert …", "check": "sucht …"}.get(up["running"] or "", ""),
             "items": [{"title": x["name"], "meta": f"{x['from']} → {x['to']}"} for x in up["packages"]]},
        ],
    }


ROLE_STATE = {"installed": ("da", "ok"), "absent": ("nicht da", None), "adding": ("wird hinzugefügt …", "warn"),
              "removing": ("wird entfernt …", "warn"), "soon": ("geplant", None)}


def _page_roles() -> dict:
    rs = roles.roles()
    up = host.updates()
    busy = str(up["running"] or "")
    last = up.get("last") or {}
    cards = []
    for r in rs:
        label, tone = ROLE_STATE.get(r["state"], (r["state"], None))
        svc = r.get("services") or []
        facts = [{"label": "Zu finden", "value": r.get("where") or "–"}]
        if svc:
            act = sum(1 for x in svc if x["active"] == "active")
            facts.append({"label": "Dienste", "value": f"{act} von {len(svc)} laufen"})
        if r.get("ports"):
            facts.append({"label": "Ports", "value": ", ".join(r["ports"])})
        actions = []
        if r["state"] == "absent" and not busy:
            actions.append({"id": "hinzufuegen", "label": "Hinzufügen", "icon": "plus", "values": {"role": r["id"]},
                            "confirm": f"{r['name']} hinzufügen? apt installiert: {', '.join(r.get('packages') or [])}."})
        if r["state"] == "installed" and not busy:
            actions.append({"id": "entfernen", "label": "Entfernen", "icon": "trash", "danger": True, "values": {"role": r["id"]},
                            "confirm": r.get("remove_note") or f"{r['name']} entfernen?"})
        cards.append({"title": r["name"], "text": r.get("summary", ""), "badges": [{"label": label, **({"tone": tone} if tone else {})}]
                      + ([{"label": "übernommen"}] if r.get("adopted") else []), "facts": facts, "actions": actions})
    sections = [{"id": "rollen", "title": "Rollen", "kind": "cards", "shape": "square", "items": cards}]
    if busy.startswith("role:") or (last.get("job", "").startswith("role:") and not last.get("ok")):
        sections.insert(0, {"id": "apt", "title": "apt arbeitet" if busy else "Das hat nicht geklappt", "kind": "text",
                            "warn": not busy, "text": "\n".join(up.get("log") or []) or "…"})
    return {"title": "Rollen", "lead": "Was der Rechner anderen anbietet. Hinzufügen und Entfernen macht apt; Daten und Einstellungen bleiben.",
            "sections": sections}


def _service_row(u: dict) -> dict:
    tone = {"active": "ok", "failed": "err", "activating": "warn"}.get(u["active"])
    acts = []          # the row itself leads to its log (go)
    if not u.get("protected"):
        acts.append({"id": "neustart", "label": "Neu starten", "icon": "up", "values": {"name": u["name"]}})
    if u["active"] != "active":
        acts.append({"id": "starten", "label": "Starten", "icon": "check", "values": {"name": u["name"]}})
    return {"title": u["name"], "sub": u.get("description") or "", "meta": f"{u['active']} · {u.get('sub') or ''}",
            "badges": [{"label": u["active"], **({"tone": tone} if tone else {})}], "go": f"p/dienste?v_unit={u['name']}", "actions": acts}


def _page_services(unit: str = "") -> dict:
    allu = services.units()
    by = {u["name"]: u for u in allu}
    mine = [n for r in roles.roles() if r["state"] == "installed" for n in [x["name"] for x in r.get("services") or []]]
    failed = [u for u in allu if u["active"] == "failed"]
    listed = failed + [by[n] for n in dict.fromkeys(mine) if n in by and by[n]["active"] != "failed"]
    sections = [
        {"id": "zahlen", "title": "Jetzt", "kind": "stats", "items": [
            {"label": "Laufen", "value": str(sum(1 for u in allu if u["active"] == "active"))},
            {"label": "Fehlgeschlagen", "value": str(len(failed)), "tone": "err" if failed else None},
            {"label": "Bekannt", "value": str(len(allu))}]},
        {"id": "dienste", "title": "Fehlgeschlagen und die der Rollen", "kind": "rows", "empty": "Keine.",
         "items": [_service_row(u) for u in listed]},
    ]
    if unit and services.NAME.match(unit):
        lines = services.log(unit, 60)
        sections.append({"id": "protokoll", "title": f"Protokoll: {unit}", "kind": "text",
                         "text": "\n".join(f"{time.strftime('%d.%m. %H:%M:%S', time.localtime(e['t']))}  {e['msg']}" for e in lines) or "Leer."})
    errs = services.journal("err", 20)
    sections.append({"id": "fehler", "title": "Fehler seit dem Start", "kind": "rows", "empty": "Keine.",
                     "items": [{"title": e["msg"][:200], "sub": e["who"], "meta": time.strftime("%d.%m. %H:%M", time.localtime(e["t"]))}
                               for e in reversed(errs)]})
    return {"title": "Dienste", "lead": "Was systemd auf diesem Rechner laufen lässt. Akaris eigene Dienste lassen sich nicht anhalten.",
            "keep": {"unit": unit} if unit else {}, "sections": sections}


_fresh: dict[str, dict] = {}         # a device just made from Lucent: its file, once, for ten minutes
FRESH_TTL = 600.0


def _page_vpn() -> dict:
    st = vpn.state()
    if not st["installed"]:
        rs = roles.BY_ID["vpn"]
        return {"title": "VPN", "lead": "Von unterwegs ins eigene Netz: Handy und Laptop verbinden sich mit WireGuard, als wären sie zu Hause. "
                                        "Dafür braucht es die Rolle VPN.",
                "sections": [], "actions": [{"id": "einschalten", "label": "VPN einschalten", "icon": "plus",
                                             "confirm": f"Die Rolle VPN hinzufügen? apt installiert: {', '.join(rs['packages'])}."}]}
    now = time.time()
    for k in [k for k, v in _fresh.items() if now - v["at"] > FRESH_TTL]:
        _fresh.pop(k, None)
    def gb(n):
        return f"{n / 1024 ** 2:.1f} MB".replace(".", ",") if n < 1024 ** 3 else f"{n / 1024 ** 3:.1f} GB".replace(".", ",")
    sections = []
    if _fresh:
        sections.append({"id": "neu", "title": "Neue Geräte", "kind": "rows", "warn": True,
                         "lead": "Die Datei für die WireGuard-App, je einmal und zehn Minuten lang. Akari behält den Schlüssel nicht; "
                                 "den QR-Code fürs Handy zeigt Akari unter Einstellungen → VPN.",
                         "items": [{"title": v["name"], "meta": "noch " + str(int((FRESH_TTL - (now - v["at"])) // 60)) + " min"} for v in _fresh.values()],
                         "downloads": [{"label": f"{v['name']}.conf", "path": f"conf/{k}"} for k, v in _fresh.items()]})
    sections += [
        {"id": "erreichbar", "title": "Erreichbar unter", "kind": "kv", "size": "half", "items": [
            {"label": "Adresse von außen", "value": st["endpoint"] or f"fehlt (sonst {st['suggest_endpoint'] or '–'})",
             **({} if st["endpoint"] else {"tone": "warn"})},
            {"label": "Port", "value": f"{st['port']}/udp"}, {"label": "Netz des VPN", "value": st["subnet"]},
            {"label": "DNS", "value": st["dns"] or "wie das Gerät sonst"},
            {"label": "Heimnetz", "value": ", ".join(st["lans"]) or "–"},
            {"label": "WireGuard", "value": "läuft" if st["running"] else "steht", "tone": "ok" if st["running"] else None}],
         "actions": [{"id": "einstellungen", "label": "Ändern", "icon": "edit", "fields": [
             {"name": "endpoint", "label": "Adresse von außen", "type": "text", "value": st["endpoint"], "placeholder": "heim.example.org",
              "help": "Name oder öffentliche IP des Anschlusses; im Router den UDP-Port an diesen Rechner weiterleiten."},
             {"name": "port", "label": "Port (UDP)", "type": "number", "value": str(st["port"])},
             {"name": "dns", "label": "DNS-Server", "type": "text", "value": st["dns"], "placeholder": "192.168.1.1"}]}]},
        {"id": "geraete", "title": "Geräte", "kind": "rows", "size": "half", "empty": "Noch keins.",
         "items": [{"title": p["name"], "sub": p["address"].replace("/32", ""), "initials": p["name"][:2].upper(),
                    "meta": ("verbunden" if p["online"] else (time.strftime("zuletzt %d.%m. %H:%M", time.localtime(p["handshake"])) if p["handshake"] else "noch nie verbunden")),
                    "badges": ([{"label": "verbunden", "tone": "ok"}] if p["online"] else []) + ([{"label": "alles"}] if p["route"] == "all" else []),
                    "facts": [{"icon": "down", "text": gb(p["tx"])}, {"icon": "up", "text": gb(p["rx"])}],
                    "actions": [{"id": "entfernen", "label": "Entfernen", "icon": "trash", "danger": True, "values": {"name": p["name"]},
                                 "confirm": f"{p['name']} kommt danach nicht mehr ins VPN."}]} for p in st["peers"]]},
    ]
    return {"title": "VPN", "lead": "Geräte, die sich von unterwegs mit diesem Rechner verbinden. Jedes hat seinen eigenen Schlüssel.",
            "sections": sections,
            "actions": [{"id": "neu", "label": "Gerät hinzufügen", "icon": "plus", "submit": "Hinzufügen", "fields": [
                {"name": "name", "label": "Name", "type": "text", "required": True, "placeholder": "Handy"},
                {"name": "route", "label": "Was über das VPN geht", "type": "select", "value": "lan",
                 "options": [{"value": "lan", "label": "Nur das Heimnetz"}, {"value": "all", "label": "Alles, auch das Internet"}]}]}]}


STACK_STATE = {"running": ("läuft", "ok"), "partial": ("läuft teilweise", "warn"), "stopped": ("steht", None), "empty": ("nicht gestartet", None)}
STACK_JOB = {"up": "startet", "down": "hält an", "restart": "startet neu", "update": "aktualisiert", "check": "sucht Updates",
             "backup": "sichert", "restore": "stellt wieder her"}


def _page_stacks(name: str = "") -> dict:
    """The Compose stacks. What Lucent may do: start, stop, update, back up, restore, take over, create a new one
    without dangers. What it never sees: a stack's files (.env holds secrets) and its backups."""
    if not stacks.installed():
        rs = roles.BY_ID.get("container")
        return {"title": "Stacks", "lead": "Compose-Projekte: Apps aus mehreren Containern. Dafür braucht es die Rolle Container-Host.",
                "sections": [], "actions": [{"id": "einschalten", "label": "Container-Host hinzufügen", "icon": "plus",
                                             "confirm": f"Die Rolle Container-Host hinzufügen? apt installiert: {', '.join(rs['packages']) if rs else 'docker.io'}."}]}
    ov = stacks.overview()
    seen = stacks.load().get("seen_updates") or {}
    items = []
    for x in ov["stacks"]:
        label, tone = STACK_STATE.get(x["state"], (x["state"], None))
        ups = x["updates"] or seen.get(x["name"]) or []
        acts = []
        if not x["job"]:
            if x["state"] in ("running", "partial"):
                acts += [{"id": "neustart", "label": "Neu starten", "icon": "up", "values": {"name": x["name"]}},
                         {"id": "anhalten", "label": "Anhalten", "icon": "x", "values": {"name": x["name"]}, "confirm": f"{x['name']} anhalten?"}]
            else:
                acts.append({"id": "starten", "label": "Starten", "icon": "check", "values": {"name": x["name"]}})
            acts += [{"id": "aktualisieren", "label": "Aktualisieren" if ups else "Images neu laden", "icon": "down", "values": {"name": x["name"]},
                      **({"confirm": f"Neue Images für {', '.join(ups)} laden und {x['name']} damit neu starten?"} if ups else {})},
                     {"id": "sichern", "label": "Jetzt sichern", "icon": "folder", "values": {"name": x["name"]},
                      "confirm": f"{x['name']} hält dafür kurz an."}]
        items.append({
            "title": x["name"], "sub": x["dir"] + (" · übernommen" if x["adopted"] else ""), "go": f"p/stacks?v_stack={x['name']}",
            "meta": f"{x['running']} von {x['total']} Containern" if x["total"] else "",
            "badges": [{"label": STACK_JOB[x["job"]] + " …", "tone": "warn"} if x["job"] else {"label": label, **({"tone": tone} if tone else {})}]
                      + ([{"label": "Update", "tone": "acc"}] if ups else []) + ([{"label": f"{x['unhealthy']} ungesund", "tone": "err"}] if x["unhealthy"] else [])
                      + ([{"label": "Fehler", "tone": "err"}] if x["last"] and not x["last"]["ok"] else []),
            "facts": [f for f in [{"icon": "up", "text": "aktualisiert sich"} if x["auto_update"] else None,
                                  {"icon": "folder", "text": "nachts gesichert"} if x["backup"] else None] if f],
            "actions": acts})
    sections = [{"id": "zahlen", "title": "Jetzt", "kind": "stats", "items": [
                    {"label": "Stacks", "value": str(len(ov["stacks"]))},
                    {"label": "Laufen", "value": str(sum(1 for x in ov["stacks"] if x["state"] == "running"))},
                    {"label": "Mit Updates", "value": str(sum(1 for x in ov["stacks"] if x["updates"] or seen.get(x["name"])))}]},
                {"id": "stacks", "title": "Stacks", "kind": "rows", "empty": "Noch keine.", "items": items}]
    one = next((x for x in ov["stacks"] if x["name"] == name), None)
    if one:
        sections.append({"id": "container", "title": f"Container von {one['name']}", "kind": "rows", "size": "half", "empty": "Keine: nicht gestartet.",
                         "items": [{"title": c["service"] or c["name"], "sub": c["image"], "meta": c["status"],
                                    "badges": [{"label": c["state"], **({"tone": "ok"} if c["state"] == "running" else {})}]
                                    + ([{"label": c["health"], "tone": "err" if c["health"] == "unhealthy" else "ok"}] if c["health"] else []),
                                    "facts": [{"icon": "globe", "text": p} for p in c["ports"]]} for c in one["containers"]]})
        bk = stacks.backups(one["name"])
        sections.append({"id": "sicherungen", "title": "Sicherungen", "kind": "rows", "size": "half", "empty": "Noch keine.",
                         "lead": "Sie bleiben auf dem Rechner: Sie enthalten die .env und alle Daten.",
                         "items": [{"title": time.strftime("%d.%m.%Y %H:%M", time.localtime(b["at"])), "sub": f"{b['size'] / 1024 ** 2:.0f} MB",
                                    "actions": [{"id": "wiederherstellen", "label": "Wiederherstellen", "icon": "down", "danger": True,
                                                 "values": {"name": one["name"], "file": b["file"]},
                                                 "confirm": f"{one['name']} anhalten und Ordner und Volumes durch diese Sicherung ersetzen?"}]}
                                   for b in bk[:7]]})
        log = stacks.job_log(one["name"], 30)
        if log:
            sections.append({"id": "protokoll", "title": "Letzte Aufgabe", "kind": "text", "text": "\n".join(log)})
    if ov["foreign"]:
        sections.append({"id": "fremd", "title": "Von Hand gestartet", "kind": "rows",
                         "lead": "Compose-Projekte, die ohne Akari laufen. Übernehmen lässt ihre Dateien, wo sie sind.",
                         "items": [{"title": f["name"], "sub": f["dir"] or "", "meta": f"{f['running']} von {f['total']} laufen",
                                    "actions": [{"id": "uebernehmen", "label": "Übernehmen", "icon": "plus", "values": {"name": f["name"]}}]}
                                   for f in ov["foreign"]]})
    try:
        px = proxy.state()
        if px["sites"]:
            sections.append({"id": "adressen", "title": "Adressen", "kind": "rows",
                             "items": [{"title": x["host"], "sub": f"→ Port {x['port']}" + (f" · {x['target']['container']}" if x["target"] else " · kein Container"),
                                        "badges": [{"label": "nur LAN"}] if x["access"] == "lan" else []} for x in px["sites"]]})
    except Exception:
        pass
    return {"title": "Stacks", "lead": "Apps aus Containern, beschrieben in einer Compose-Datei. Akari prüft jede Datei; "
                                       "was dem Stack Rechte über den ganzen Rechner gäbe, lässt sich nur auf dem Rechner selbst erlauben.",
            "keep": {"stack": name} if one else {}, "sections": sections,
            "actions": [{"id": "maint", "label": "Nach Updates sehen", "icon": "up"},
                        {"id": "neu", "label": "Neuer Stack", "icon": "plus", "submit": "Anlegen", "fields": [
                            {"name": "name", "label": "Name", "type": "text", "required": True, "placeholder": "nextcloud",
                             "help": "Kleinbuchstaben, Ziffern, - und _. Der Ordner wird /srv/stacks/NAME."},
                            {"name": "compose", "label": "compose.yaml", "type": "textarea", "mono": True, "rows": 14, "required": True},
                            {"name": "env", "label": ".env (Geheimnisse)", "type": "textarea", "mono": True, "rows": 4,
                             "help": "Wird nur auf dem Rechner gespeichert; Lucent zeigt sie nie wieder."},
                            {"name": "start", "label": "Gleich starten", "type": "checkbox", "value": "1"}]}]}



@router.get("/lucent/v1/pages/{pid}/download/{path:path}")
def page_download(pid: str, path: str, request: Request) -> Response:
    """A new device's file, made from Lucent: once, then it is gone (Lucent passes it only to whom may change Akari)."""
    _require(request)
    kind, _, token = path.partition("/")
    item = _fresh.pop(token, None) if pid == "vpn" and kind == "conf" else None
    if not item or time.time() - item["at"] > FRESH_TTL:
        raise HTTPException(404, "Gibt es nicht (mehr).")
    fname = "".join(c if c.isalnum() or c in "-_." else "-" for c in item["name"]) or "akari"
    return Response(item["conf"], media_type="text/plain", headers={"Content-Disposition": f'attachment; filename="{fname}.conf"',
                                                                   "Cache-Control": "no-store"})


@router.get("/lucent/v1/pages/{pid}")
async def page(pid: str, request: Request) -> dict:
    _require(request)
    if pid == "rollen":
        return await asyncio.to_thread(_page_roles)
    if pid == "dienste":
        return await asyncio.to_thread(_page_services, request.query_params.get("v_unit", ""))
    if pid == "vpn":
        return await asyncio.to_thread(_page_vpn)
    if pid == "stacks":
        name = request.query_params.get("v_stack", "")
        return await asyncio.to_thread(_page_stacks, name if stacks.NAME.match(name) else "")
    if pid == "uebersicht":
        return await _page_overview()
    if pid == "konten":
        return await asyncio.to_thread(_page_accounts)
    if pid == "system":
        return await _page_system()
    raise HTTPException(404, "Diese Seite gibt es nicht.")


@router.get("/lucent/v1/pages/{pid}/file/{path:path}")
def page_file(pid: str, path: str, request: Request) -> FileResponse:
    """Pictures the pages name: account pictures (re-rendered PNGs, never an upload as it came)."""
    _require(request)
    from . import avatars
    kind, _, name = path.partition("/")
    if kind != "avatar" or not accounts.NAME_RE.match(name) or not avatars.path(name).is_file():
        raise HTTPException(404, "Gibt es nicht.")
    return FileResponse(avatars.path(name), media_type="image/png", headers={"Cache-Control": "private, max-age=300"})


class DoIn(BaseModel):
    values: dict = {}
    files: list = []
    by: str | dict | None = None


async def _end(name: str) -> None:
    a = accounts.get(name)
    if not a:
        raise HTTPException(422, "Dieses Konto gibt es nicht.")
    auth.end_all(a.name)
    await agents.stop(a.uid)


async def _first_account(p: dict, body: "DoIn") -> dict:
    """An Akari installed from Lucent's store has no setup link anyone could
    read from its log. So while it has no account at all, the Lucent person
    who may change it (Lucent checks that) makes the first one: it may manage,
    and it is linked to that person, who then signs in with Lucent."""
    by = body.by if isinstance(body.by, dict) else {}
    if not by.get("sub"):
        raise HTTPException(403, "Das erste Konto legt eine Lucent-Person an, die Lucent nennt.")
    v = {k: str(x) for k, x in (body.values or {}).items()}
    try:
        a = await asyncio.to_thread(accounts.create, v.get("name", ""), v.get("fullname", ""), v.get("password", ""), True)
        await asyncio.to_thread(accounts.set_lucent, a.name, f"{p['issuer']}#{by['sub']}", by.get("email"))
    except accounts.AccountError as e:
        raise HTTPException(422, str(e)) from None
    return {"notice": f"Erstes Konto {a.name} angelegt. Es darf verwalten und ist mit deinem Lucent-Konto verknüpft: "
                      "in Akari „Mit Lucent anmelden“."}


@router.post("/lucent/v1/pages/{pid}/do/{aid}")
async def do(pid: str, aid: str, body: DoIn, request: Request) -> dict:
    p = _require(request)
    if pid == "konten" and aid == "neu" and accounts.needs_setup():
        return await _first_account(p, body)
    me = _need_admin(p, body.by)
    v = {k: str(x) for k, x in (body.values or {}).items()}
    name = v.get("name", "")
    try:
        if aid == "abmelden" and pid in ("uebersicht", "konten"):
            await _end(name)
            return {"notice": f"{name} ist abgemeldet."}
        if pid == "konten" and aid == "neu":
            a = await asyncio.to_thread(accounts.create, v.get("name", ""), v.get("fullname", ""), v.get("password", ""), v.get("admin") == "1")
            return {"notice": f"Konto {a.name} angelegt."}
        if pid == "konten" and aid == "admin":
            a = await asyncio.to_thread(accounts.update, name, admin=v.get("admin") == "1")
            return {"notice": f"{a.name} darf jetzt verwalten." if a.admin else f"{a.name} verwaltet nicht mehr."}
        if pid == "konten" and aid == "passwort":
            await asyncio.to_thread(accounts.update, name, password=v.get("password", ""))
            await ssh.reload()
            return {"notice": f"Neues Passwort für {name} gesetzt."}
        if pid == "konten" and aid == "loeschen":
            if name == me.name:
                raise HTTPException(422, "Das eigene Konto löscht man nicht aus Lucent.")
            from . import avatars
            await _end(name)
            await asyncio.to_thread(avatars.remove, name)
            await asyncio.to_thread(accounts.delete, name)
            return {"notice": f"Konto {name} gelöscht."}
        if pid == "system" and aid == "ssh":
            await ssh.set_enabled(v.get("on") == "1")
            return {"notice": "SSH ist an." if v.get("on") == "1" else "SSH ist aus."}
        if pid == "rollen" and aid in ("hinzufuegen", "entfernen"):
            rid = v.get("role", "")
            await asyncio.to_thread(roles.change, rid, "add" if aid == "hinzufuegen" else "remove")
            name = roles.BY_ID[rid]["name"]
            what = f"apt fügt {name} hinzu." if aid == "hinzufuegen" else f"apt entfernt {name}."
            return {"notice": f"{what} Der Fortschritt steht oben auf dieser Seite."}
        if pid == "dienste" and aid in ("neustart", "starten"):
            await asyncio.to_thread(services.act, name, "restart" if aid == "neustart" else "start")
            return {"notice": f"{name} {'neu gestartet' if aid == 'neustart' else 'gestartet'}."}
        if pid == "vpn" and aid == "einschalten":
            await asyncio.to_thread(roles.change, "vpn", "add")
            return {"notice": "apt fügt die Rolle VPN hinzu. Gleich steht hier, was einzustellen ist."}
        if pid == "vpn" and aid == "einstellungen":
            await asyncio.to_thread(vpn.settings, {"endpoint": v.get("endpoint", ""), "port": v.get("port") or None, "dns": v.get("dns", "")})
            return {"notice": "Gesichert."}
        if pid == "vpn" and aid == "neu":
            made = await asyncio.to_thread(vpn.add, v.get("name", ""), v.get("route", "lan"), f"{me.name} (Lucent)")
            _fresh[secrets.token_urlsafe(18)] = {"at": time.time(), "name": made["peer"]["name"], "conf": made["conf"]}
            return {"notice": f"{made['peer']['name']} ist eingetragen. Die Datei steht oben unter „Neue Geräte“, einmal und zehn Minuten lang."
                              + (" Die Adresse von außen fehlt noch." if made["endpoint_missing"] else "")}
        if pid == "vpn" and aid == "entfernen":
            await asyncio.to_thread(vpn.remove, name)
            return {"notice": f"{name} ist entfernt."}
        if pid == "stacks":
            return await asyncio.to_thread(_do_stacks, aid, v, f"{me.name} (Lucent)")
    except stacks.StackRisk as e:
        raise HTTPException(422, "Diese Compose-Datei gäbe dem Stack Rechte über den ganzen Rechner: "
                                 + "; ".join(f"{f.get('service') or '–'}: {f['text']}" for f in e.findings)
                                 + ". Das lässt sich nur auf dem Rechner selbst erlauben (Docker → Stacks).") from None
    except stacks.StackError as e:
        raise HTTPException(422, str(e)) from None
    except accounts.AccountError as e:
        raise HTTPException(422, str(e)) from None
    except (roles.RoleError, host.HostError, services.ServiceError, vpn.VpnError, KeyError) as e:
        raise HTTPException(422, str(e).strip("'") or "Das geht so nicht.") from None
    raise HTTPException(404, "Diese Aktion gibt es nicht.")


def _do_stacks(aid: str, v: dict, by: str) -> dict:
    name = v.get("name", "")
    jobs = {"starten": ("up", "startet"), "anhalten": ("down", "hält an"), "neustart": ("restart", "startet neu"),
            "aktualisieren": ("update", "lädt neue Images und startet neu"), "sichern": ("backup", "sichert")}
    if aid in jobs:
        stacks.start(name, jobs[aid][0], by=by)
        return {"notice": f"{name} {jobs[aid][1]}. Der Stand steht hier gleich."}
    if aid == "wiederherstellen":
        stacks.start(name, "restore", v.get("file", ""), by=by)
        return {"notice": f"{name} wird aus der Sicherung wiederhergestellt."}
    if aid == "uebernehmen":
        stacks.adopt(name, by)
        return {"notice": f"{name} ist jetzt ein Stack. Hat seine Datei Gefahren, startet Akari ihn erst, wenn sie auf dem Rechner erlaubt sind."}
    if aid == "maint":
        stacks.start_maint(by)
        return {"notice": "Akari sieht nach neuen Images; Stacks, die sich selbst aktualisieren, tun es dabei."}
    if aid == "einschalten":
        roles.change("container", "add")
        return {"notice": "apt fügt die Rolle Container-Host hinzu."}
    if aid == "neu":
        made = stacks.save(name, v.get("compose", ""), v.get("env", ""), by=by, new=True, from_lucent=True)
        warn = [f["text"] for f in made["findings"] if f.get("level") == "warn"]
        if v.get("start") == "1":
            stacks.start(name, "up", by=by)
        return {"notice": f"Stack {name} angelegt" + (" und startet" if v.get("start") == "1" else "") + "."
                          + (f" Hinweise: {'; '.join(warn[:3])}." if warn else "")}
    raise HTTPException(404, "Diese Aktion gibt es nicht.")


# ---------- sign in with Lucent ----------

def _b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _unb64u(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def verify_id_token(token: str, p: dict, nonce: str) -> dict:
    try:
        h64, b64, s64 = token.split(".")
        header, claims, sig = json.loads(_unb64u(h64)), json.loads(_unb64u(b64)), _unb64u(s64)
    except (ValueError, TypeError):
        raise LucentError("Das ID-Token ist kein JWT.") from None
    if header.get("alg") != "HS256":
        raise LucentError("Unerwarteter Algorithmus im ID-Token.")
    want = hmac.new(p["client_secret"].encode(), f"{h64}.{b64}".encode(), hashlib.sha256).digest()
    if not hmac.compare_digest(want, sig):
        raise LucentError("Die Signatur des ID-Tokens stimmt nicht.")
    now, aud = time.time(), claims.get("aud")
    if claims.get("iss") != p["issuer"]:
        raise LucentError("Das ID-Token kommt von einem anderen Aussteller.")
    if aud != p["client_id"] and not (isinstance(aud, list) and p["client_id"] in aud):
        raise LucentError("Das ID-Token ist für einen anderen Client.")
    if not isinstance(claims.get("exp"), (int, float)) or claims["exp"] < now - SKEW:
        raise LucentError("Das ID-Token ist abgelaufen.")
    if not isinstance(claims.get("iat"), (int, float)) or claims["iat"] > now + SKEW:
        raise LucentError("Das ID-Token kommt aus der Zukunft.")
    if not hmac.compare_digest(str(claims.get("nonce", "")), nonce):
        raise LucentError("Die Nonce des ID-Tokens stimmt nicht.")
    if not claims.get("sub"):
        raise LucentError("Das ID-Token nennt niemanden.")
    return claims


PENDING_MAX = 1000       # /auth/lucent needs no session: whoever calls it must not fill the memory


def _sweep(now: float) -> None:
    for k in [k for k, v in _pending.items() if now - v["at"] > PENDING_TTL]:
        _pending.pop(k, None)
    while len(_pending) >= PENDING_MAX:          # the oldest first (dicts keep their order)
        _pending.pop(next(iter(_pending)))


@router.get("/auth/lucent", include_in_schema=False)
def sign_in(request: Request, link: int = 0):
    p = pairing()
    if not p:
        raise HTTPException(404, "Akari ist nicht mit Lucent gekoppelt.")
    linking = None
    if link:   # linking needs the Akari session that asks (the strict cookie comes along: same site)
        s = auth.current(request)
        if not s:
            return RedirectResponse("/", status_code=303)
        linking = s.name
    now = time.time()
    _sweep(now)
    state, nonce, browser = (secrets.token_urlsafe(24) for _ in range(3))
    verifier = secrets.token_urlsafe(48)        # PKCE: 43 to 128 characters
    _pending[state] = {"nonce": nonce, "verifier": verifier, "browser": browser, "at": now, "link": linking}
    q = urllib.parse.urlencode({
        "response_type": "code", "client_id": p["client_id"], "redirect_uri": f"{p['ui_url']}/auth/lucent/callback",
        "scope": "openid email profile", "state": state, "nonce": nonce,
        "code_challenge": _b64u(hashlib.sha256(verifier.encode()).digest()), "code_challenge_method": "S256"})
    r = RedirectResponse(f"{p['issuer']}/oidc/authorize?{q}", status_code=303)
    r.set_cookie(STATE_COOKIE, browser, max_age=int(PENDING_TTL), httponly=True, samesite="lax",
                 secure=request.url.scheme == "https", path="/auth/lucent")
    return r


def _hop(to: str, cookie: tuple[str, str] | None = None, request: Request | None = None) -> HTMLResponse:
    """Back into Akari. Not a redirect: the chain began on Lucent, so the browser
    would hold back Akari's SameSite=Strict cookie. A page of Akari's own that
    moves on is a navigation from this site, and the cookie comes along."""
    to_h = html.escape(to, quote=True)
    r = HTMLResponse(f'<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="0;url={to_h}">'
                     f'<title>Akari OS</title><a href="{to_h}">Weiter zu Akari OS</a>')
    r.delete_cookie(STATE_COOKIE, path="/auth/lucent")
    if cookie and request:
        r.set_cookie(cookie[0], cookie[1], httponly=True, samesite="strict", path="/", secure=request.url.scheme == "https")
    return r


@router.get("/auth/lucent/callback", include_in_schema=False)
async def callback(request: Request, code: str = "", state: str = "", error: str = "", iss: str = ""):
    p = pairing()
    pending = _pending.pop(state, None) if state else None
    if not p or not pending or time.time() - pending["at"] > PENDING_TTL:
        return _hop("/?lucent=abgelaufen")
    if not hmac.compare_digest(request.cookies.get(STATE_COOKIE, ""), pending["browser"]):
        return _hop("/?lucent=browser")
    if error or (iss and iss.rstrip("/") != p["issuer"]):
        return _hop("/?lucent=abgelehnt")
    try:
        answer = await _post(f"{_backchannel(p)}/oidc/token", form={
            "grant_type": "authorization_code", "code": code, "code_verifier": pending["verifier"],
            "redirect_uri": f"{p['ui_url']}/auth/lucent/callback"}, basic=(p["client_id"], p["client_secret"]))
        claims = verify_id_token(answer.get("id_token", ""), p, pending["nonce"])
    except LucentError as e:
        print(f"akari: Anmelden mit Lucent gescheitert: {e}", file=sys.stderr, flush=True)
        return _hop("/?lucent=fehler")
    sub = f"{p['issuer']}#{claims['sub']}"
    if pending["link"]:
        try:
            await asyncio.to_thread(accounts.set_lucent, pending["link"], sub, claims.get("email"))
        except accounts.AccountError:
            return _hop("/?lucent=vergeben")
        return _hop("/?lucent=verknuepft")
    acct = accounts.by_lucent(sub)
    if not acct:
        return _hop("/?lucent=unbekannt")
    try:
        await agents.ensure(acct)
    except RuntimeError:
        return _hop("/?lucent=fehler")
    auth.end(request.cookies.get(auth.COOKIE))
    s = auth.start(acct.name, lucent=sub)
    return _hop("/", (auth.COOKIE, s.token), request)


# ---------- for Akari's own pages (signed in) ----------

def _session_account(request: Request) -> accounts.Account:
    s = auth.current(request)
    a = s and accounts.get(s.name)
    if not a:
        raise HTTPException(401, "Nicht angemeldet.")
    return a


@router.get("/api/lucent")
def state(request: Request) -> dict:
    a = _session_account(request)
    return {"paired": info(), "admin": a.admin, "me": {"linked": bool(a.lucent_sub), "email": a.lucent_email},
            "suggest_ui": str(request.base_url).rstrip("/")}


class PairIn(BaseModel):
    lucent_url: str
    code: str
    ui_url: str
    base_url: str | None = None


@router.post("/api/lucent/pair")
async def pair(body: PairIn, request: Request) -> dict:
    a = _session_account(request)
    if not a.admin:
        raise HTTPException(403, "Koppeln dürfen nur Konten, die verwalten.")
    try:
        await join(body.lucent_url, body.code, body.ui_url, body.base_url or None)
    except LucentError as e:
        raise HTTPException(400, str(e)) from None
    return {"paired": info()}


@router.delete("/api/lucent")
def unpair(request: Request) -> dict:
    a = _session_account(request)
    if not a.admin:
        raise HTTPException(403, "Entkoppeln dürfen nur Konten, die verwalten.")
    leave()
    return {"paired": None}


@router.delete("/api/lucent/link")
def unlink(request: Request) -> dict:
    a = _session_account(request)
    accounts.set_lucent(a.name, None)
    return {"ok": True}
