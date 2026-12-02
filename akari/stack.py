"""A stack: several machines from one file, each made so with its plan (plan.py).

    [common]                      plan parts for every machine (accounts, firewall, updates, machine.timezone, ...)
    accounts = [{ name = "lucy", admin = true, ssh_keys = ["ssh-ed25519 ..."] }]
    firewall = { on = true }

    [machines.atlas]
    host = "atlas.local"          # where SSH reaches it ("local" for this machine); user, port, ssh_options too
    roles = ["desktop", "files"]  # short for [roles] add
    plan = "atlas.toml"           # a plan of its own, beside the stack file (optional)
    shares = [{ name = "Fotos" }] # and any plan section, over the rest

A machine's plan is the common part, then its plan file, then what its entry
says, merged: tables key by key, accounts and shares by name, roles added up.
Its [machine] name is the entry's name unless the plan says otherwise.

akari stack apply sends each machine its plan over SSH into a file of its own,
then runs `sudo akari plan apply` there with a terminal (ssh -t): sudo, new
accounts' passwords and keeping firewall and network ask as they do at that
machine. Nothing new is needed on the other side but Akari itself."""

from __future__ import annotations

import shlex
import subprocess
import tomllib
from pathlib import Path

from . import plan
from .motd import L

PLAN_KEYS = plan.SECTIONS
ENTRY_KEYS = {"host", "user", "port", "ssh_options", "roles", "plan"} | PLAN_KEYS


class StackError(ValueError):
    pass


def read(path: str | Path) -> dict:
    p = Path(path)
    try:
        data = tomllib.loads(p.read_text(encoding="utf-8"))
    except OSError as e:
        raise StackError(f"{p}: {e.strerror}") from None
    except tomllib.TOMLDecodeError as e:
        raise StackError(f"{p}: kein gültiges TOML: {e}") from None
    unknown = set(data) - {"common", "machines"}
    if unknown:
        raise StackError(f"Unbekannte Abschnitte: {', '.join(sorted(unknown))}. Erlaubt: [common], [machines.NAME].")
    if not isinstance(data.get("machines"), dict) or not data["machines"]:
        raise StackError("Keine Rechner: [machines.NAME] mit host = ...")
    common = data.get("common") or {}
    bad = set(common) - PLAN_KEYS
    if bad:
        raise StackError(f"[common]: {', '.join(sorted(bad))} gehört nicht in einen Bauplan.")
    for name, m in data["machines"].items():
        bad = set(m) - ENTRY_KEYS
        if bad:
            raise StackError(f"[machines.{name}]: unbekannt: {', '.join(sorted(bad))}.")
        if not m.get("host"):
            raise StackError(f"[machines.{name}]: host fehlt (eine Adresse, oder \"local\" für diesen Rechner).")
    data["_dir"] = str(p.resolve().parent)
    return data


def _merge(a: dict, b: dict) -> dict:
    """b over a: tables key by key, lists of named things by name, other lists added up without twins."""
    out = dict(a)
    for k, v in b.items():
        if k not in out:
            out[k] = v
        elif isinstance(v, dict) and isinstance(out[k], dict):
            out[k] = _merge(out[k], v)
        elif isinstance(v, list) and isinstance(out[k], list):
            if all(isinstance(x, dict) and "name" in x for x in out[k] + v):
                by = {x["name"]: dict(x) for x in out[k]}
                for x in v:
                    by[x["name"]] = _merge(by.get(x["name"], {}), x)
                out[k] = list(by.values())
            else:
                out[k] = out[k] + [x for x in v if x not in out[k]]
        else:
            out[k] = v
    return out


def machine_plan(stack: dict, name: str) -> dict:
    m = stack["machines"][name]
    p = {"machine": {"name": name}}
    p = _merge(p, stack.get("common") or {})
    if m.get("plan"):
        f = Path(stack["_dir"]) / m["plan"]
        try:
            p = _merge(p, plan.read(f.read_text(encoding="utf-8")))
        except OSError as e:
            raise StackError(f"{name}: {f}: {e.strerror}") from None
    if m.get("roles"):
        p = _merge(p, {"roles": {"add": list(m["roles"])}})
    # every plan section of the entry over the rest; roles = [...] is the short form, handled above
    p = _merge(p, {k: v for k, v in m.items() if k in PLAN_KEYS and not (k == "roles" and isinstance(v, list))})
    plan.read(plan.write(p))                       # it must be a plan Akari reads back
    return p


def machines(stack: dict, only: list[str] | None = None) -> list[str]:
    names = list(stack["machines"])
    if only:
        missing = [n for n in only if n not in names]
        if missing:
            raise StackError(f"Nicht im Stack: {', '.join(missing)}.")
        names = [n for n in names if n in only]
    return names


# ---------- over SSH ----------

def is_local(m: dict) -> bool:
    return m.get("host") in ("local", "localhost", ".")


def ssh(m: dict, *, tty: bool = False) -> list[str]:
    dest = f"{m['user']}@{m['host']}" if m.get("user") else m["host"]
    return ["ssh", *(["-t"] if tty else ["-T"]), *(["-p", str(m["port"])] if m.get("port") else []),
            *[str(o) for o in m.get("ssh_options") or []], "-o", "ConnectTimeout=10", dest]


def send(m: dict, text: str) -> str:
    """The plan into a file of its own on the machine; its path there."""
    if is_local(m):
        import tempfile
        f = tempfile.NamedTemporaryFile("w", suffix=".toml", prefix="akari-plan-", delete=False, encoding="utf-8")
        f.write(text)
        f.close()
        return f.name
    r = subprocess.run([*ssh(m), "f=$(mktemp /tmp/akari-plan-XXXXXX.toml) && cat > \"$f\" && command -v akari >/dev/null && echo \"$f\""],
                       input=text, capture_output=True, text=True, timeout=60)
    path = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ""
    if r.returncode != 0 or not path.startswith("/tmp/akari-plan-"):
        why = r.stderr.strip().splitlines()[-1] if r.stderr.strip() else L("akari fehlt dort", "akari is not there")
        raise StackError(L("nicht erreichbar oder ohne Akari", "not reachable, or without Akari") + f": {why}")
    return path


def run(m: dict, action: str, path: str, yes: bool) -> int:
    """sudo akari plan diff|apply on the machine, with a terminal, and the plan file gone afterwards."""
    cmd = f"sudo akari plan {action} {shlex.quote(path)}{' -y' if yes and action == 'apply' else ''}; s=$?; rm -f {shlex.quote(path)}; exit $s"
    if is_local(m):
        return subprocess.run(["sh", "-c", cmd]).returncode
    return subprocess.run([*ssh(m, tty=True), cmd]).returncode
