"""Stacks: what a Docker server runs, as Compose files, managed here instead of over SSH.

A stack is a folder with compose.yaml (and .env for its secrets), by default
/srv/stacks/<name>, run as the Compose project <name>. Which stacks there are
is /etc/akari/stacks.json: their folder, whether Akari made them or took over
a folder that was there (adopted: its files stay where they are and are never
deleted), whether they update themselves at night and are backed up.

Safe by default:
  - Every Compose file is read by Compose itself (`config`), then checked
    (audit): what makes a container root on the machine (privileged, the
    Docker socket, the system's folders, the host's network, pid or devices,
    unconfined profiles) is refused unless an admin accepts exactly these
    findings, in Akari itself; Lucent never can. A change to the risky parts
    asks again.
  - The folder is root's (0750), .env root only (0600).
  - Everything that takes time (up, update, backup, restore) runs as a job in
    a unit of its own (akari-stack-<name>), so it outlives akarid, and its
    output stays in the journal.
  - Backups go to /srv/backups/stacks/<name>/ (root only), the stack's folder
    and its volumes, the stack stopped meanwhile so databases are consistent;
    restoring extracts with tarfile's "data" filter (nothing outside its place).

Updates: `check` pulls the images of every stack (nothing restarts) and then
knows which container runs an older image than the one now here. A stack
with auto_update is brought up on the new images right away. akari-stacks.timer
runs `maint` every night: check, auto updates, backups, old backups away.

Events for Lucent (outbox.py): stack.updated, stack.update_available,
stack.failed, stack.backup_failed, and from watch(): container.died,
container.unhealthy."""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

from . import dockersock

ROOT = Path(os.environ.get("AKARI_STACKS_ROOT", "/srv/stacks"))
STORE = Path(os.environ.get("AKARI_STACKS", "/etc/akari/stacks.json"))
BACKUPS = Path(os.environ.get("AKARI_STACK_BACKUPS", "/srv/backups/stacks"))
VOLUMES = Path(os.environ.get("AKARI_DOCKER_VOLUMES", "/var/lib/docker/volumes"))
NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}\Z")
ENV_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\Z")
FILES = ("compose.yaml", "compose.yml", "docker-compose.yaml", "docker-compose.yml")
UNIT = "akari-stack-{}"
CHECK_UNIT = "akari-stacks-maint"
KEEP = 7
MAX_COMPOSE = 256 * 1024
MAX_ENV = 64 * 1024
AIO_LABEL = "systems.lucya.aio"            # Lucent's own stack: lucya-aio looks after it, not this
JOBS = ("up", "down", "restart", "update", "check", "backup", "restore")

# host folders no container gets without an admin accepting it: with them it is root on the machine
SYSTEM_DIRS = ("/etc", "/root", "/boot", "/proc", "/sys", "/dev", "/usr", "/bin", "/sbin", "/lib", "/lib64", "/run",
               "/var/lib/docker", "/var/lib/akari", "/var/run", "/home", "/data/homes", "/srv/backups")
SOCKETS = ("/var/run/docker.sock", "/run/docker.sock", "/run/containerd/containerd.sock")
CAPS_DANGER = {"ALL", "SYS_ADMIN", "NET_ADMIN", "SYS_MODULE", "SYS_PTRACE", "SYS_RAWIO", "DAC_READ_SEARCH", "SYS_BOOT",
               "SYS_TIME", "MAC_ADMIN", "MAC_OVERRIDE", "BPF", "PERFMON", "SYSLOG"}
OK_BIND_ROOTS = ("/srv", "/mnt", "/media")


class StackError(ValueError):
    pass


class StackRisk(StackError):
    """The Compose file has findings an admin must accept first."""

    def __init__(self, findings: list[dict], fingerprint: str = ""):
        super().__init__("Dieser Stack hätte Rechte über den ganzen Rechner. Prüfen und ausdrücklich erlauben.")
        self.findings = findings
        self.fingerprint = fingerprint


# ---------- the tools ----------

def compose_cmd() -> list[str] | None:
    """Compose v2: the CLI plugin (docker compose) or Debian's docker-compose binary."""
    for plugin in ("/usr/libexec/docker/cli-plugins/docker-compose", "/usr/lib/docker/cli-plugins/docker-compose",
                   "/usr/local/lib/docker/cli-plugins/docker-compose"):
        if os.path.exists(plugin) and shutil.which("docker"):
            return ["docker", "compose"]
    if shutil.which("docker-compose"):
        return ["docker-compose"]
    return None


def installed() -> bool:
    return compose_cmd() is not None and dockersock.available()


def _need() -> list[str]:
    cmd = compose_cmd()
    if not cmd or not dockersock.available():
        raise StackError("Dafür braucht es die Rolle Container-Host (Docker mit Compose).")
    return cmd


def _run(cmd: list[str], *, stdin: str | None = None, timeout: float = 120, env: dict | None = None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, input=stdin, capture_output=True, text=True, timeout=timeout,
                              env={**os.environ, **(env or {})})
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 124, "", f"{cmd[0]}: dauerte zu lange")
    except OSError as e:
        return subprocess.CompletedProcess(cmd, 127, "", f"{cmd[0]}: {e.__class__.__name__}")


def _last_line(r: subprocess.CompletedProcess) -> str:
    lines = [ln for ln in (r.stderr or r.stdout or "").strip().splitlines() if ln.strip()]
    return lines[-1][:400] if lines else f"Fehler {r.returncode}"


# ---------- which stacks there are ----------

def _empty() -> dict:
    return {"stacks": {}, "last": {}, "seen_updates": {}}


def load() -> dict:
    with contextlib.suppress(OSError, ValueError):
        d = json.loads(STORE.read_text(encoding="utf-8"))
        if isinstance(d, dict):
            out = _empty()
            out.update({k: d[k] for k in out if isinstance(d.get(k), dict)})
            return out
    return _empty()


def _change(fn) -> dict:
    """Read, change and write stacks.json under a lock (akarid, the jobs and the akari command all write)."""
    STORE.parent.mkdir(parents=True, exist_ok=True)
    with open(STORE.with_suffix(".lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        d = load()
        fn(d)
        tmp = STORE.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        os.chmod(tmp, 0o644)             # folders and switches only: the secrets are in each .env
        os.replace(tmp, STORE)
        return d


def _name(name: str) -> str:
    if not NAME.match(name or ""):
        raise StackError("Ein Name: Kleinbuchstaben, Ziffern, - und _, bis 40 Zeichen.")
    return name


def get(name: str) -> dict:
    s = load()["stacks"].get(_name(name))
    if not s:
        raise StackError("Diesen Stack gibt es nicht.")
    return s


def compose_file(s: dict) -> Path:
    d = Path(s["dir"])
    if s.get("file"):
        return d / s["file"]
    return next((d / f for f in FILES if (d / f).exists()), d / FILES[0])


def read(name: str) -> dict:
    """The stack's files, for the editor (admins only: .env holds its secrets)."""
    s = get(name)
    f, env = compose_file(s), Path(s["dir"]) / ".env"
    return {"name": name, "dir": s["dir"], "file": f.name, "adopted": bool(s.get("adopted")),
            "compose": f.read_text(encoding="utf-8") if f.exists() else "",
            "env": env.read_text(encoding="utf-8") if env.exists() else ""}


# ---------- checking a Compose file ----------

def _bad_path(p: str) -> bool:
    """A host path that is, lies in, or holds one of the system's folders: /var holds /var/lib/docker,
    /srv holds the backups, /data the homes, so binding a parent is as bad as binding the folder."""
    for q in {os.path.normpath(p), os.path.realpath(p)}:
        if q == "/" or q in SOCKETS:
            return True
        for d in (*SYSTEM_DIRS, *SOCKETS):
            if q == d or q.startswith(d + "/") or d.startswith(q.rstrip("/") + "/"):
                return True
    return False


def _within(p: str, d: str) -> bool:
    return p == d or p.startswith(d.rstrip("/") + "/")


def _spellings(p: str) -> set[str]:
    return {os.path.normpath(p), os.path.realpath(p)}


def _foreign_stack(p: str, stack_dir: str, others: tuple[str, ...] = ()) -> bool:
    """A host path in (or holding) the folder of another stack: its .env has its secrets, and who writes its
    Compose file decides what root starts next. A stack's own folder is its own, wherever it lies."""
    own = _spellings(stack_dir)
    for q in _spellings(p):
        for d in {x for o in (str(ROOT), *others) for x in _spellings(o)}:
            if _within(d, q) and d not in own:
                return True
            if _within(q, d) and not any(_within(q, o) and _within(o, d) for o in own):
                return True
    return False


def _host_paths(config: dict) -> list[tuple[str, str, str]]:
    """Host paths a Compose file reaches other than a service's bind mounts, as (service or "", what, path):
    named volumes that are binds in disguise (driver_opts o=bind, device=/etc), secrets and configs read
    from a file, build contexts. Each of them puts that host path into a container or an image."""
    out = []
    for vname, v in sorted((config.get("volumes") or {}).items()):
        opts = (v.get("driver_opts") or {}) if isinstance(v, dict) else {}
        dev = str(opts.get("device") or "")
        if dev.startswith("/") and ("bind" in str(opts.get("o") or "") or str(opts.get("type") or "") in ("none", "bind")):
            out.append(("", f"volume:{vname}", dev))
    for kind in ("secrets", "configs"):
        for n, x in sorted((config.get(kind) or {}).items()):
            if isinstance(x, dict) and x.get("file"):
                out.append(("", f"{kind}:{n}", str(x["file"])))
    for svc, c in sorted((config.get("services") or {}).items()):
        b = c.get("build")
        if isinstance(b, dict):
            if b.get("context") and str(b["context"]).startswith("/"):
                out.append((svc, "build", str(b["context"])))
            for n, ctx in sorted((b.get("additional_contexts") or {}).items()):
                if str(ctx).startswith("/"):
                    out.append((svc, f"build:{n}", str(ctx)))
    return out


def audit(config: dict, stack_dir: str, others: tuple[str, ...] = ()) -> list[dict]:
    """What a Compose file (as `compose config --format json` gives it) does that matters.
    others: the folders of the other stacks, which may lie anywhere (adopted ones).
    danger: root on the machine, never without an admin's yes. warn: worth knowing."""
    out = []

    def add(level, svc, text, key):
        out.append({"level": level, "service": svc, "text": text, "key": f"{svc}:{key}"})

    for svc, c in sorted((config.get("services") or {}).items()):
        if c.get("privileged"):
            add("danger", svc, "läuft privilegiert: hat alle Rechte des Rechners", "privileged")
        for cap in c.get("cap_add") or []:
            cap = str(cap).upper().removeprefix("CAP_")
            if cap in CAPS_DANGER:
                add("danger", svc, f"bekommt die Fähigkeit {cap}", f"cap:{cap}")
        for key, label in (("network_mode", "Netzwerk"), ("pid", "Prozesse"), ("ipc", "IPC"), ("userns_mode", "Benutzer"), ("uts", "Rechnernamen")):
            if str(c.get(key) or "") == "host":
                add("danger", svc, f"teilt {label} mit dem Rechner ({key}: host)", key)
        # another container's processes: their /proc/<pid>/root is that container's files (its docker.sock too)
        if str(c.get("pid") or "").startswith("container:"):
            add("danger", svc, f"sieht die Prozesse eines anderen Containers ({c['pid']})", "pid:container")
        if c.get("volumes_from"):
            add("danger", svc, "bekommt die Ordner anderer Container: " + ", ".join(map(str, c["volumes_from"]))[:200], "volumes_from")
        if c.get("device_cgroup_rules"):
            add("danger", svc, "darf Geräte des Rechners öffnen (device_cgroup_rules)", "device_cgroup_rules")
        if isinstance(c.get("build"), dict) and c["build"].get("privileged"):
            add("danger", svc, "wird privilegiert gebaut", "build:privileged")
        if c.get("devices"):
            add("danger", svc, "bekommt Geräte des Rechners: " + ", ".join(str(d.get("source") if isinstance(d, dict) else d) for d in c["devices"])[:200], "devices")
        for so in c.get("security_opt") or []:
            so = str(so)
            if "unconfined" in so or so in ("label=disable", "label:disable") or so.replace(":", "=") == "no-new-privileges=false":
                add("danger", svc, f"schaltet einen Schutz ab ({so})", f"secopt:{so}")
        if c.get("cgroup_parent") or c.get("cgroup") == "host":
            add("danger", svc, "teilt cgroups mit dem Rechner", "cgroup")
        for v in c.get("volumes") or []:
            if not isinstance(v, dict) or v.get("type") != "bind":
                continue
            src = str(v.get("source") or "")
            if _bad_path(src):
                add("danger", svc, f"bekommt den Ordner {src} des Rechners" + (" (das ist Docker selbst: root)" if src in SOCKETS else ""), f"bind:{src}")
            elif _foreign_stack(src, stack_dir, others):
                add("danger", svc, f"bekommt den Ordner {src}: dort liegen andere Stacks mit ihren Geheimnissen", f"bind:{src}")
            elif not (_within(src, stack_dir) or any(_within(src, r) for r in OK_BIND_ROOTS)):
                add("warn", svc, f"bekommt den Ordner {src} (außerhalb des Stacks)", f"bind:{src}")
        for p in c.get("ports") or []:
            if not isinstance(p, dict) or not p.get("published"):
                continue
            ip = str(p.get("host_ip") or "")
            if ip in ("", "0.0.0.0", "::"):
                add("warn", svc, f"Port {p['published']}/{p.get('protocol', 'tcp')} ist im Netz offen; wer ihn erreicht, regelt die Firewall "
                                 "(Container-Ports)", f"port:{p['published']}")
        image = str(c.get("image") or "")
        if c.get("build"):
            add("warn", svc, "wird hier gebaut: Aktualisieren holt dafür nichts Neues", "build")
        elif image and (":" not in image.rsplit("/", 1)[-1] or image.endswith(":latest")) and "@sha256:" not in image:
            add("warn", svc, f"{image or 'Image'} ohne feste Version: Aktualisieren holt immer das Neueste", "latest")
        if str(c.get("restart") or "no") == "no":
            add("warn", svc, "startet nach einem Neustart des Rechners nicht von selbst (restart)", "restart")
    for svc, what, src in _host_paths(config):
        if _bad_path(src):
            add("danger", svc or "–", f"bekommt den Ordner {src} des Rechners ({what})", f"{what}:{src}")
        elif _foreign_stack(src, stack_dir, others):
            add("danger", svc or "–", f"bekommt den Ordner {src} ({what}): dort liegen andere Stacks mit ihren Geheimnissen", f"{what}:{src}")
        elif not (_within(src, stack_dir) or any(_within(src, r) for r in OK_BIND_ROOTS)):
            add("warn", svc or "–", f"bekommt den Ordner {src} ({what}, außerhalb des Stacks)", f"{what}:{src}")
    return out


REMOTE = re.compile(r"^(?:[A-Za-z][A-Za-z0-9+.-]*:|[^/]*@|github\.com/)")      # https://…, oci://…, git@…


def _yaml(text: str) -> list:
    """The documents of a YAML text as nodes: every key as written, also doubled ones and those behind anchors."""
    try:
        import yaml                    # python3-yaml; only the stacks need it
    except ImportError:
        raise StackError("Zum Prüfen der Compose-Datei fehlt das Paket python3-yaml.") from None
    try:
        return [n for n in yaml.compose_all(text, Loader=yaml.SafeLoader) if n is not None]
    except (yaml.YAMLError, ValueError, RecursionError):
        raise StackError("Die Compose-Datei lässt sich nicht prüfen: Das ist kein lesbares YAML.") from None


def _pairs(node, seen: frozenset = frozenset()) -> list[tuple[str, object]]:
    """A mapping's keys and values, with what it merges in (<<)."""
    out = []
    if id(node) in seen:
        return out
    if node.id == "sequence":
        for x in node.value:
            out += _pairs(x, seen | {id(node)})
    elif node.id == "mapping":
        for k, v in node.value:
            if k.id == "scalar" and k.value == "<<":
                out += _pairs(v, seen | {id(node)})
            elif k.id == "scalar":
                out.append((k.value, v))
    return out


def _scalars(node) -> list[str]:
    if node.id == "scalar":
        return [node.value]
    return [x.value for x in node.value if x.id == "scalar"] if node.id == "sequence" else []


def file_reads(compose: str, stack_dir: str) -> list[dict]:
    """The files Compose itself reads, as root, while it reads this one: env_file, label_file, extends, include.
    `compose config` has them resolved already and says nothing about them, so this looks at the text, before
    Compose does. Outside the stack's folder each is a danger: what is in it ends up in a container."""
    out: dict[str, dict] = {}
    own = os.path.realpath(stack_dir)

    def look(what: str, path: str, base: str) -> str | None:
        """The file's real path if it is one of the stack's, else a finding."""
        real = os.path.realpath(os.path.join(base, path))
        if not path or (_within(real, own) and "$" not in path and not path.startswith("~") and not REMOTE.match(path)):
            return real if path else None
        text = f"liest {path[:200]} beim Einlesen ({what}): " + ("der Pfad steht erst beim Start fest" if "$" in path else "das liegt außerhalb des Stacks")
        out[f"{what}:{path}"] = {"level": "danger", "service": "–", "text": text, "key": f"–:{what}:{path}"}
        return None

    def follow(real: str | None, base: str | None, depth: int) -> None:
        if real and os.path.isfile(real):
            if depth >= 10 or os.path.getsize(real) > MAX_COMPOSE:
                raise StackError("Die Compose-Datei lässt sich nicht prüfen: Sie bindet zu viel ein.")
            walk(Path(real).read_text(encoding="utf-8", errors="replace"), base or os.path.dirname(real), depth + 1)

    def walk(text: str, base: str, depth: int) -> None:
        todo, seen = _yaml(text), set()
        while todo:
            node = todo.pop()
            if id(node) in seen or node.id == "scalar":
                continue
            seen.add(id(node))
            if node.id == "sequence":
                todo += node.value
                continue
            for k, v in node.value:
                todo += [k, v]
                key = k.value if k.id == "scalar" else ""
                parts = v.value if v.id == "sequence" else [v]
                if key in ("env_file", "label_file"):
                    for p in _scalars(v) + [s for x in parts if x.id == "mapping" for n, y in _pairs(x) if n == "path" for s in _scalars(y)]:
                        look(key, p, base)
                elif key == "extends" and v.id == "mapping":
                    for p in [s for n, y in _pairs(v) if n == "file" for s in _scalars(y)]:
                        follow(look(key, p, base), None, depth)
                elif key == "include":
                    for p in _scalars(v):
                        follow(look(key, p, base), None, depth)
                    for x in (x for x in parts if x.id == "mapping"):
                        got = _pairs(x)
                        dirs = [look(key, s, base) for n, y in got if n == "project_directory" for s in _scalars(y)]
                        for p in [s for n, y in got if n == "path" for s in _scalars(y)]:
                            follow(look(key, p, base), dirs[-1] if dirs else None, depth)

    walk(compose, stack_dir, 0)
    return [out[k] for k in sorted(out)]


def risky(findings: list[dict]) -> list[dict]:
    return [f for f in findings if f["level"] == "danger"]


def fingerprint(findings: list[dict]) -> str:
    return hashlib.sha256("\n".join(sorted(f["key"] for f in risky(findings))).encode()).hexdigest()


def _env_ok(text: str) -> None:
    if len(text.encode()) > MAX_ENV:
        raise StackError(".env ist zu groß (höchstens 64 KB).")
    for n, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        k, sep, _ = s.removeprefix("export ").partition("=")
        if not sep or not ENV_KEY.match(k.strip()):
            raise StackError(f".env, Zeile {n}: so wie NAME=wert.")


def config(name: str, stack_dir: str, compose: str, env: str) -> dict:
    """The Compose file as Compose reads it (variables, defaults, paths resolved), or its own words why not."""
    cmd = _need()
    if len(compose.encode()) > MAX_COMPOSE:
        raise StackError("Die Compose-Datei ist zu groß (höchstens 256 KB).")
    if not compose.strip():
        raise StackError("Die Compose-Datei ist leer.")
    _env_ok(env)
    with tempfile.TemporaryDirectory(prefix="akari-stack-") as tmp:
        os.chmod(tmp, 0o700)
        envf = Path(tmp) / "env"
        envf.write_text(env, encoding="utf-8")
        r = _run([*cmd, "--project-directory", stack_dir, "--env-file", str(envf), "-p", name, "-f", "-", "config", "--format", "json"],
                 stdin=compose, timeout=60)
    if r.returncode != 0:
        raise StackError("Compose nimmt die Datei so nicht an: " + _last_line(r))
    try:
        return json.loads(r.stdout)
    except ValueError:
        raise StackError("Compose gibt nichts Lesbares zurück.") from None


def check(name: str, compose: str, env: str = "", stack_dir: str | None = None, *, from_lucent: bool = False) -> dict:
    """For the editor: would it be taken, and what does it do. From Lucent, Compose does not even read a file
    that names others outside the stack: its error messages quote them."""
    d = stack_dir or str(ROOT / _name(name))
    reads = file_reads(compose, d)               # before Compose opens any of them
    if reads and from_lucent:
        raise StackRisk(reads)
    cfg = config(name, d, compose, env)
    f = reads + audit(cfg, d, tuple(str(s["dir"]) for n, s in load()["stacks"].items() if n != name and s.get("dir")))
    return {"ok": True, "findings": f, "fingerprint": fingerprint(f), "services": sorted((cfg.get("services") or {}).keys())}


# ---------- writing ----------

def _write(path: Path, text: str, mode: int) -> None:
    tmp = path.with_name(f".{path.name}.akari-tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text if text.endswith("\n") or not text else text + "\n")
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def save(name: str, compose: str, env: str = "", *, by: str = "", accept: str | None = None, new: bool = False,
         from_lucent: bool = False) -> dict:
    """A new stack or a changed one. Findings that make it root on the machine need `accept`, the fingerprint
    of exactly those findings (what the editor showed); from Lucent they are refused."""
    _name(name)
    data = load()["stacks"]
    if new and name in data:
        raise StackError("Einen Stack mit diesem Namen gibt es schon.")
    if not new and name not in data:
        raise StackError("Diesen Stack gibt es nicht.")
    s = data.get(name) or {"dir": str(ROOT / name), "adopted": False, "auto_update": False, "backup": False,
                           "created": int(time.time()), "by": by}
    d = Path(s["dir"])
    if new and d.exists() and any(d.iterdir()):
        raise StackError(f"Den Ordner {d} gibt es schon, mit Dateien darin. Übernehmen statt neu anlegen.")
    found = check(name, compose, env, str(d), from_lucent=from_lucent)
    bad = risky(found["findings"])
    if bad:
        if from_lucent:
            raise StackRisk(bad)                        # never from afar: no fingerprint to accept it with
        if accept != found["fingerprint"] and s.get("risky_ok") != found["fingerprint"]:
            raise StackRisk(bad, found["fingerprint"])
    d.mkdir(parents=True, exist_ok=True)
    if not s.get("adopted"):
        os.chmod(d, 0o750)
    f = compose_file(s) if not new else d / FILES[0]
    _write(f, compose, 0o640)
    envf = d / ".env"
    if env.strip() or envf.exists():
        _write(envf, env, 0o600)

    def put(st):
        st["stacks"][name] = {**s, "file": f.name, "risky_ok": found["fingerprint"] if bad else None,
                              "changed": int(time.time()), "changed_by": by}
    _change(put)
    return {"name": name, "findings": found["findings"]}


def adopt(project: str, by: str = "") -> dict:
    """A Compose project that runs here but was started by hand: its folder becomes a stack. Nothing moves;
    its files are never deleted from here."""
    _name(project)
    if project in load()["stacks"]:
        raise StackError("Diesen Stack gibt es schon.")
    rows = [c for c in dockersock.containers(project=project) if AIO_LABEL not in (c.get("Labels") or {})]
    if not rows:
        raise StackError("Ein Compose-Projekt mit diesem Namen läuft hier nicht.")
    labels = rows[0].get("Labels") or {}
    wd = labels.get("com.docker.compose.project.working_dir")
    files = [Path(x).name for x in (labels.get("com.docker.compose.project.config_files") or "").split(",") if x]
    if not wd or not Path(wd).is_dir():
        raise StackError("Den Ordner dieses Projekts gibt es nicht mehr.")
    file = next((f for f in files if (Path(wd) / f).exists()), None) or next((f for f in FILES if (Path(wd) / f).exists()), None)
    if not file:
        raise StackError(f"In {wd} liegt keine Compose-Datei.")

    def put(st):
        st["stacks"][project] = {"dir": wd, "file": file, "adopted": True, "auto_update": False, "backup": False,
                                 "created": int(time.time()), "by": by, "risky_ok": None}
    _change(put)
    return get(project)


def accept(name: str, fingerprint: str, by: str = "") -> dict:
    """Allow the findings of the file as it is now (an adopted stack's, or one changed outside the editor):
    only exactly what the admin was shown, and only until the file changes again."""
    s = get(name)
    f = compose_file(s)
    if not f.exists():
        raise StackError(f"{f} fehlt.")
    env = Path(s["dir"]) / ".env"
    found = check(name, f.read_text(encoding="utf-8"), env.read_text(encoding="utf-8") if env.exists() else "", s["dir"])
    if not fingerprint or fingerprint != found["fingerprint"]:
        raise StackError("Die Datei hat sich seitdem geändert: noch einmal prüfen.")

    def put(st):
        st["stacks"][name]["risky_ok"] = found["fingerprint"] if risky(found["findings"]) else None
        st["stacks"][name]["accepted_by"] = by
    _change(put)
    return found


def settings(name: str, *, auto_update: bool | None = None, backup: bool | None = None) -> dict:
    get(name)

    def put(st):
        if auto_update is not None:
            st["stacks"][name]["auto_update"] = bool(auto_update)
        if backup is not None:
            st["stacks"][name]["backup"] = bool(backup)
    _change(put)
    return get(name)


def forget(name: str, *, delete: bool = False) -> None:
    """Stop it and take it off the list. delete: its folder and its volumes too (never an adopted folder)."""
    cmd = _need()
    s = get(name)
    d = Path(s["dir"])
    if d.exists() and compose_file(s).exists():
        r = _run([*cmd, "--project-directory", str(d), "-p", name, "-f", str(compose_file(s)), "down", "--remove-orphans",
                  *(["--volumes"] if delete and not s.get("adopted") else [])], timeout=300)
        if r.returncode != 0:
            raise StackError("Compose hält ihn nicht an: " + _last_line(r))
    if delete and not s.get("adopted") and d.is_relative_to(ROOT) and d != ROOT:
        shutil.rmtree(d, ignore_errors=True)

    def put(st):
        st["stacks"].pop(name, None)
        st["last"].pop(name, None)
        st["seen_updates"].pop(name, None)
    _change(put)


# ---------- what runs ----------

def _group(rows: list[dict]) -> dict[str, list[dict]]:
    by: dict[str, list[dict]] = {}
    for c in rows:
        labels = c.get("Labels") or {}
        p = labels.get("com.docker.compose.project")
        if p and AIO_LABEL not in labels:
            by.setdefault(p, []).append(c)
    return by


def _container(c: dict) -> dict:
    labels = c.get("Labels") or {}
    status = c.get("Status") or ""
    return {"id": c["Id"][:12], "name": (c.get("Names") or ["/?"])[0].lstrip("/"), "service": labels.get("com.docker.compose.service"),
            "image": c.get("Image", ""), "state": c.get("State", ""), "status": status,
            "health": "unhealthy" if "(unhealthy)" in status else "healthy" if "(healthy)" in status else None,
            "ports": sorted({f"{p.get('IP') + ':' if p.get('IP') not in (None, '', '0.0.0.0', '::') else ''}{p['PublicPort']}→{p['PrivatePort']}"
                             for p in c.get("Ports") or [] if p.get("PublicPort") and p.get("IP") != "::"})}


def updates_for(rows: list[dict]) -> list[str]:
    """The services whose container runs an older image than the one now here under the same name.
    (The list shows a container's image as its ID once the name points elsewhere: so ask each one.)"""
    out, images = [], {}
    for c in rows:
        try:
            info = dockersock.get(f"/containers/{c['Id']}/json")
        except dockersock.DockerUnavailable:
            continue
        ref, running = (info.get("Config") or {}).get("Image") or "", info.get("Image") or ""
        if not ref or ref.startswith("sha256:") or "@sha256:" in ref:
            continue
        if ref not in images:
            try:
                images[ref] = dockersock.get(f"/images/{ref}/json").get("Id")
            except dockersock.DockerUnavailable:
                images[ref] = None
        if images[ref] and running and images[ref] != running:
            out.append((c.get("Labels") or {}).get("com.docker.compose.service") or (c.get("Names") or ["?"])[0].lstrip("/"))
    return sorted(set(out))


def job_running(name: str) -> str | None:
    return jobs_running([name]).get(name)


def jobs_running(names: list[str]) -> dict[str, str]:
    """The job each of these stacks is doing now (name → up, backup, …), from one systemctl call for all:
    the overview asks for every stack each time it is shown."""
    if not names:
        return {}
    units = {f"{UNIT.format(n)}.service": n for n in names}
    r = _run(["systemctl", "show", *units, "-p", "Id", "-p", "ActiveState", "-p", "Description"], timeout=10)
    out = {}
    # one block per unit, blank lines between; key=value in systemctl's own order, not the order asked for
    for block in r.stdout.split("\n\n"):
        p = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
        n = units.get(p.get("Id", "")) or (names[0] if len(names) == 1 and "Id" not in p else None)
        if n and p.get("ActiveState") in ("active", "activating", "deactivating"):
            out[n] = p.get("Description", "").removeprefix("akari stack ").split(" ")[0] or "job"
    return out


def overview(with_updates: bool = True) -> dict:
    """Every stack, how it runs, whether newer images are here, the job it is doing; and Compose projects
    started by hand that can be taken over."""
    st = load()
    try:
        rows = dockersock.containers()
    except dockersock.DockerUnavailable:
        rows = []
    groups = _group(rows)
    jobs = jobs_running(sorted(st["stacks"]))
    out = []
    for name, s in sorted(st["stacks"].items()):
        cs = groups.pop(name, [])
        run = sum(1 for c in cs if c.get("State") == "running")
        state = "empty" if not cs else "running" if run == len(cs) else "stopped" if run == 0 else "partial"
        out.append({"name": name, "dir": s["dir"], "adopted": bool(s.get("adopted")), "auto_update": bool(s.get("auto_update")),
                    "backup": bool(s.get("backup")), "state": state, "running": run, "total": len(cs),
                    "containers": [_container(c) for c in cs], "updates": updates_for(cs) if with_updates else [],
                    "job": jobs.get(name), "last": st["last"].get(name), "unhealthy": sum(1 for c in cs if "(unhealthy)" in (c.get("Status") or ""))})
    foreign = [{"name": p, "running": sum(1 for c in cs if c.get("State") == "running"), "total": len(cs),
                "dir": (cs[0].get("Labels") or {}).get("com.docker.compose.project.working_dir")} for p, cs in sorted(groups.items())]
    loose = [_container(c) for c in rows if not (c.get("Labels") or {}).get("com.docker.compose.project")
             and AIO_LABEL not in (c.get("Labels") or {}) and (c.get("Labels") or {}).get("systems.lucya.akari") != "aio"]
    return {"installed": installed(), "root": str(ROOT), "backups": str(BACKUPS), "stacks": out, "foreign": foreign, "loose": loose}


def backups(name: str) -> list[dict]:
    d = BACKUPS / _name(name)
    if not d.is_dir():
        return []
    return [{"file": f.name, "size": f.stat().st_size, "at": int(f.stat().st_mtime)}
            for f in sorted(d.glob(f"{name}-*.tar.gz"), key=lambda f: f.stat().st_mtime, reverse=True)]


def backup_path(name: str, file: str) -> Path:
    if not re.match(rf"^{re.escape(_name(name))}-\d{{8}}-\d{{6}}\.tar\.gz\Z", file or ""):
        raise StackError("Diese Sicherung gibt es nicht.")
    p = BACKUPS / name / file
    if not p.is_file():
        raise StackError("Diese Sicherung gibt es nicht.")
    return p


def log(name: str, lines: int = 200) -> str:
    """The stack's containers' output, newest last (compose logs)."""
    cmd = _need()
    s = get(name)
    r = _run([*cmd, "--project-directory", s["dir"], "-p", name, "-f", str(compose_file(s)), "logs", "--no-color",
              "--tail", str(max(1, min(lines, 2000)))], timeout=30)
    return (r.stdout or r.stderr)[-200_000:]


def job_log(name: str, lines: int = 60) -> list[str]:
    r = _run(["journalctl", f"_SYSTEMD_UNIT={UNIT.format(name)}.service", "-n", str(lines), "-o", "cat", "--no-pager"], timeout=15)
    return r.stdout.splitlines()[-lines:]


# ---------- jobs: in a unit of their own ----------

def start(name: str, action: str, arg: str = "", by: str = "") -> None:
    """Start a job for a stack (up, down, restart, update, check, backup, restore FILE) in akari-stack-<name>."""
    if action not in JOBS:
        raise StackError("Unbekannte Aufgabe.")
    _need()
    s = get(name)
    if action == "restore":
        backup_path(name, arg)
    if action in ("up", "update", "restore"):
        _gate(name, s)
    if job_running(name):
        raise StackError("Dieser Stack ist schon bei der Arbeit.")
    unit = UNIT.format(name)
    _run(["systemctl", "reset-failed", f"{unit}.service"], timeout=10)
    code = str(Path(__file__).resolve().parents[1])
    r = _run(["systemd-run", f"--unit={unit}", "--quiet", "--service-type=exec", "--property=Nice=5",
              f"--description=akari stack {action} {name}", f"--setenv=AKARI_JOB_BY={by[:80]}",
              sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {code!r}); from akari import stacks; sys.exit(stacks.job_main(sys.argv[1:]))",
              action, name, *([arg] if arg else [])], timeout=30)
    if r.returncode != 0:
        raise StackError("Die Aufgabe startet nicht: " + _last_line(r))


def start_maint(by: str = "") -> None:
    """The night's work, now: check every stack for new images, auto updates, backups."""
    _need()
    code = str(Path(__file__).resolve().parents[1])
    _run(["systemctl", "reset-failed", f"{CHECK_UNIT}.service"], timeout=10)
    r = _run(["systemd-run", f"--unit={CHECK_UNIT}", "--quiet", "--service-type=exec", "--property=Nice=10",
              "--description=akari stacks maint", f"--setenv=AKARI_JOB_BY={by[:80]}", sys.executable, "-I", "-c",
              f"import sys; sys.path.insert(0, {code!r}); from akari import stacks; sys.exit(stacks.job_main(['maint']))"], timeout=30)
    if r.returncode != 0:
        raise StackError("Die Prüfung startet nicht: " + _last_line(r))


def maint_running() -> bool:
    r = _run(["systemctl", "is-active", f"{CHECK_UNIT}.service"], timeout=10)
    return r.stdout.strip() in ("active", "activating")


def _gate(name: str, s: dict) -> None:
    """Before anything is started: the file as it is now has no findings nobody accepted (adopted ones too)."""
    f = compose_file(s)
    if not f.exists():
        raise StackError(f"{f} fehlt.")
    env = Path(s["dir"]) / ".env"
    found = check(name, f.read_text(encoding="utf-8"), env.read_text(encoding="utf-8") if env.exists() else "", s["dir"])
    if risky(found["findings"]) and s.get("risky_ok") != found["fingerprint"]:
        raise StackRisk(risky(found["findings"]), found["fingerprint"])


def _say(text: str) -> None:
    print(text, flush=True)


def _compose(name: str, s: dict, *args: str, timeout: float = 1800) -> subprocess.CompletedProcess:
    cmd = [*_need(), "--project-directory", s["dir"], "-p", name, "-f", str(compose_file(s)), *args]
    _say("$ " + " ".join(["compose", *args]))
    try:
        r = subprocess.run(cmd, text=True, stdout=sys.stdout, stderr=subprocess.STDOUT, timeout=timeout)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 124, "", "dauerte zu lange")
    return r


def _record(name: str, action: str, ok: bool, note: str = "") -> None:
    def put(st):
        st["last"][name] = {"job": action, "ok": ok, "at": int(time.time()), "note": note[:300],
                            "by": os.environ.get("AKARI_JOB_BY", "")}
    with contextlib.suppress(OSError):
        _change(put)


def _tell(kind: str, name: str, data: dict | None = None) -> None:
    with contextlib.suppress(Exception):
        from . import outbox
        outbox.emit(kind, name, {"stack": name, **(data or {})})


def _images(name: str) -> dict[str, str]:
    with contextlib.suppress(dockersock.DockerUnavailable):
        return {(c.get("Labels") or {}).get("com.docker.compose.service") or c["Id"]: c.get("ImageID") or ""
                for c in dockersock.containers(project=name)}
    return {}


def _check_one(name: str, s: dict) -> list[str]:
    """Pull the stack's images (nothing restarts), and say which services now have a newer one here."""
    if _compose(name, s, "pull", "--quiet", "--ignore-buildable", timeout=1800).returncode != 0:
        # not "everything current": the registry did not answer, so nobody knows
        raise StackError("Die Images ließen sich nicht laden (Registry nicht erreichbar?): ob es Updates gibt, ist offen.")
    with contextlib.suppress(dockersock.DockerUnavailable):
        return updates_for(dockersock.containers(project=name))
    return []


def _update_one(name: str, s: dict) -> bool:
    before = _images(name)
    if _compose(name, s, "pull", "--ignore-buildable").returncode != 0:
        return False
    if _compose(name, s, "up", "-d", "--remove-orphans").returncode != 0:
        return False
    after = _images(name)
    changed = sorted(k for k, v in after.items() if before.get(k) and before[k] != v)
    _say(f"neu: {', '.join(changed)}" if changed else "alles war schon aktuell")
    if changed:
        _tell("stack.updated", name, {"services": changed})
    def put(st):
        st["seen_updates"].pop(name, None)
    _change(put)
    return True


def _volumes(name: str) -> list[str]:
    vols = set()
    with contextlib.suppress(dockersock.DockerUnavailable):
        for c in dockersock.containers(project=name):
            for m in c.get("Mounts") or []:
                if m.get("Type") == "volume" and m.get("Name"):
                    vols.add(m["Name"])
    return sorted(vols)


def _backup_one(name: str, s: dict) -> str:
    """The stack's folder and its volumes into one archive, the stack stopped meanwhile."""
    BACKUPS.mkdir(parents=True, exist_ok=True)
    os.chmod(BACKUPS, 0o700)
    d = BACKUPS / name
    d.mkdir(parents=True, exist_ok=True)
    os.chmod(d, 0o700)
    vols = _volumes(name)
    was_running = any(c.get("State") == "running" for c in dockersock.containers(project=name))
    if was_running:
        _compose(name, s, "stop", timeout=600)
    target = d / f"{name}-{time.strftime('%Y%m%d-%H%M%S')}.tar.gz"
    tmp = target.with_suffix(".part")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as raw, tarfile.open(fileobj=raw, mode="w:gz") as tar:
            manifest = json.dumps({"stack": name, "created": int(time.time()), "volumes": vols, "dir": s["dir"],
                                   "file": compose_file(s).name}).encode()
            info = tarfile.TarInfo("akari-backup.json")
            info.size, info.mtime = len(manifest), int(time.time())
            tar.addfile(info, io.BytesIO(manifest))
            tar.add(s["dir"], arcname="stack")
            for v in vols:
                data = VOLUMES / v / "_data"
                if data.is_dir():
                    tar.add(str(data), arcname=f"volumes/{v}")
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)
        if was_running:
            _compose(name, s, "start", timeout=600)
    for old in backups(name)[KEEP:]:
        (d / old["file"]).unlink(missing_ok=True)
    _say(f"gesichert: {target} ({target.stat().st_size // 1024} KB, Volumes: {', '.join(vols) or 'keine'})")
    return str(target)


def _member(m: tarfile.TarInfo, dest: str) -> tarfile.TarInfo:
    """tarfile's filter for a restore: like "tar" (nothing outside its place, no setuid), but owners and
    group write stay, as the containers need them (a database's files belong to its uid). No devices."""
    if m.ischr() or m.isblk() or m.isfifo() or m.isdev():
        raise tarfile.FilterError(f"{m.name}: Gerätedatei")
    name = m.name.lstrip("/")
    if os.path.isabs(m.name) or ".." in Path(name).parts:
        raise tarfile.FilterError(f"{m.name}: außerhalb")
    real = os.path.realpath(os.path.join(dest, name))
    if real != os.path.realpath(dest) and not real.startswith(os.path.realpath(dest) + os.sep):
        raise tarfile.FilterError(f"{m.name}: außerhalb")
    if m.islnk() and (os.path.isabs(m.linkname) or ".." in Path(m.linkname).parts):
        raise tarfile.FilterError(f"{m.name}: Verweis nach außen")
    return m.replace(name=name, mode=m.mode & ~0o6000, deep=False)


def _extract(tar: tarfile.TarFile, prefix: str, dest: Path) -> int:
    """Members under prefix/ into dest, without the prefix; hard links rewritten the same way."""
    out = []
    for m in tar.getmembers():
        if m.name == prefix or not m.name.startswith(prefix + "/"):
            continue
        r = m.replace(name=m.name[len(prefix) + 1:], deep=False)
        if r.islnk():
            if not r.linkname.startswith(prefix + "/"):
                continue
            r = r.replace(linkname=r.linkname[len(prefix) + 1:], deep=False)
        out.append(r)
    dest.mkdir(parents=True, exist_ok=True)
    tar.extractall(dest, members=out, numeric_owner=True, filter=lambda m, d: _member(m, d))
    return len(out)


def _read_member(tar: tarfile.TarFile, path: str, most: int) -> str | None:
    """A text file of the archive as extracting would leave it (the last of that name); None: not a plain file there."""
    found = None
    for m in tar.getmembers():
        if os.path.normpath(m.name) == path:
            found = m
    if found is None or not found.isreg():
        return None
    if found.size > most:
        raise StackError(f"{path.split('/')[-1]} in der Sicherung ist zu groß.")
    return tar.extractfile(found).read().decode("utf-8", errors="replace")


def _own_volumes(name: str) -> tuple[set[str], dict[str, dict]]:
    """The stack's volumes (a container of it has them, or Compose made them for it), and the labels of all there are."""
    there = {v["Name"]: v.get("Labels") or {} for v in (dockersock.get("/volumes") or {}).get("Volumes") or []}
    mounted = {m.get("Name") for c in dockersock.containers(project=name) for m in c.get("Mounts") or [] if m.get("Type") == "volume"}
    return {v for v in there if v in mounted or there[v].get("com.docker.compose.project") == name}, there


def _check_backup(name: str, s: dict, tar: tarfile.TarFile) -> list[str]:
    """Before anything stops: is it this stack's, does its Compose file want nothing nobody allowed, and are the
    volumes it would overwrite the stack's own? Returns the volumes to bring back."""
    try:
        m = json.loads(_read_member(tar, "akari-backup.json", 1024 * 1024) or "")
    except ValueError:
        m = None
    vols = m.get("volumes") or [] if isinstance(m, dict) else None
    if not isinstance(vols, list) or not all(isinstance(v, str) and re.match(r"^[A-Za-z0-9][A-Za-z0-9_.-]*\Z", v) for v in vols):
        raise StackError("Das ist keine Sicherung von Akari.")
    if m.get("stack") != name:
        raise StackError("Diese Sicherung gehört zu einem anderen Stack.")

    compose = _read_member(tar, f"stack/{compose_file(s).name}", MAX_COMPOSE)
    if compose is not None:
        env, now = _read_member(tar, "stack/.env", MAX_ENV), Path(s["dir"]) / ".env"
        if env is None:
            env = now.read_text(encoding="utf-8") if now.is_file() else ""
        _env_ok(env)
        bad = file_reads(compose, s["dir"])
        if not bad or s.get("risky_ok"):         # else Compose does not even read it
            try:
                found = check(name, compose, env, s["dir"])
                bad = risky(found["findings"]) if s.get("risky_ok") != found["fingerprint"] else []
            except StackError as e:              # a file beside it is only in the backup: _gate looks again once it is there
                _say(f"Ganz prüfen lässt sich die Compose-Datei erst nach dem Auspacken: {e}")
                bad = []
        if bad:
            raise StackError("Nichts geändert: Die Compose-Datei der Sicherung will Rechte, die hier niemand erlaubt hat. "
                             "Erst im Editor eintragen und erlauben. " + "; ".join(f"{f['service']}: {f['text']}" for f in bad))

    own, there = _own_volumes(name)
    foreign = [v for v in vols if v in there and v not in own and not re.match(r"^[0-9a-f]{64}\Z", v)]
    if foreign:
        raise StackError(f"Nichts geändert: Diese Volumes gehören nicht zu diesem Stack: {', '.join(foreign)}. "
                         "Benutzt er sie doch, ihn erst starten, dann wiederherstellen.")
    return vols


def _restore_one(name: str, s: dict, file: str) -> None:
    """Back to a backup: the stack down, its folder's files and its volumes as they were, the stack up."""
    src = backup_path(name, file)
    with tarfile.open(src, "r:gz") as tar:
        vols = _check_backup(name, s, tar)
        _compose(name, s, "down", timeout=600)
        _say(f"Ordner: {_extract(tar, 'stack', Path(s['dir']))} Einträge")
        try:
            _gate(name, s)               # the files as they lie there now, with all they include: before Compose makes anything
        except StackRisk as e:
            raise StackError("Der Stack bleibt angehalten, seine Volumes sind unverändert: Die Dateien der Sicherung wollen Rechte, "
                             "die hier niemand erlaubt hat. Erlauben, dann noch einmal wiederherstellen. "
                             + "; ".join(f"{f['service']}: {f['text']}" for f in e.findings)) from None
        if _compose(name, s, "create").returncode != 0:          # the volumes exist again, as Compose makes them
            raise StackError("Compose legt den Stack nicht an.")
        own = _own_volumes(name)[0]
        for v in vols:
            if v not in own:
                _say(f"Volume {v}: übersprungen, der Stack benutzt es nicht mehr")
                continue
            data = VOLUMES / v / "_data"
            data.mkdir(parents=True, exist_ok=True)
            for child in data.iterdir():
                shutil.rmtree(child) if child.is_dir() and not child.is_symlink() else child.unlink()
            _say(f"Volume {v}: {_extract(tar, f'volumes/{v}', data)} Einträge")
    if _compose(name, s, "up", "-d", "--remove-orphans").returncode != 0:
        raise StackError("Compose startet den Stack nicht.")


def job_main(argv: list[str]) -> int:
    """What akari-stack-<name> runs (and `akari compose` at the console)."""
    action, name = argv[0], (argv[1] if len(argv) > 1 else "")
    if action == "maint":
        return maint()
    try:
        s = get(name)
        if action == "up":
            ok = _compose(name, s, "up", "-d", "--remove-orphans").returncode == 0
        elif action == "down":
            ok = _compose(name, s, "down", "--remove-orphans").returncode == 0
        elif action == "restart":
            ok = _compose(name, s, "restart").returncode == 0
        elif action == "update":
            ok = _update_one(name, s)
        elif action == "check":
            new = _check_one(name, s)
            _say(f"neuer: {', '.join(new)}" if new else "alles aktuell")
            ok = True
        elif action == "backup":
            _backup_one(name, s)
            ok = True
        elif action == "restore":
            _restore_one(name, s, argv[2])
            ok = True
        else:
            raise StackError("Unbekannte Aufgabe.")
    except (StackError, OSError, tarfile.TarError, dockersock.DockerUnavailable, KeyError, ValueError) as e:
        _say(f"Fehler: {e}")
        _record(name, action, False, str(e))
        _tell("stack.backup_failed" if action == "backup" else "stack.failed", name, {"job": action, "error": str(e)[:300]})
        return 1
    _record(name, action, ok)
    if not ok:
        _tell("stack.failed", name, {"job": action})
    return 0 if ok else 1


def maint() -> int:
    """Every night (akari-stacks.timer): new images for every stack, auto updates, backups."""
    if not installed():
        return 0
    bad = 0
    for name, s in sorted(load()["stacks"].items()):
        if not compose_file(s).exists():
            continue
        _say(f"== {name}")
        try:
            try:
                new = _check_one(name, s)
            except StackError as e:            # no registry tonight: the backup still runs
                bad += 1
                _say(f"Fehler: {e}")
                new = []
            seen = load()["seen_updates"].get(name) or []
            if new and s.get("auto_update"):
                _gate(name, s)
                if not _update_one(name, s):
                    bad += 1
                    _record(name, "update", False, "automatisches Update")
                    _tell("stack.failed", name, {"job": "update"})
                else:
                    _record(name, "update", True, "automatisch")
            elif new and sorted(new) != sorted(seen):
                _tell("stack.update_available", name, {"services": new})

                def put(st, new=new, name=name):
                    st["seen_updates"][name] = new
                _change(put)
            if s.get("backup"):
                try:
                    _backup_one(name, s)
                except (StackError, OSError, tarfile.TarError) as e:
                    bad += 1
                    _say(f"Sicherung: {e}")
                    _tell("stack.backup_failed", name, {"error": str(e)[:300]})
        except (StackError, dockersock.DockerUnavailable) as e:
            bad += 1
            _say(f"Fehler: {e}")
    return 1 if bad else 0


# ---------- watching, for Lucent ----------

def watch() -> dict:
    """Containers that died (exited with an error while they should run) or are unhealthy: each once."""
    from . import outbox
    try:
        rows = dockersock.containers()
    except dockersock.DockerUnavailable:
        return {"died": [], "unhealthy": []}
    died, sick = [], []
    for c in rows:
        labels = c.get("Labels") or {}
        if AIO_LABEL in labels:
            continue
        name = (c.get("Names") or ["/?"])[0].lstrip("/")
        status = c.get("Status") or ""
        if c.get("State") == "restarting" or (c.get("State") == "exited" and not status.startswith("Exited (0)")):
            died.append(name)
        if "(unhealthy)" in status:
            sick.append(name)
    before = outbox.remember("containers", {"died": died, "unhealthy": sick})
    if isinstance(before, dict):
        for n in sorted(set(died) - set(before.get("died") or [])):
            outbox.emit("container.died", n, {"container": n})
        for n in sorted(set(sick) - set(before.get("unhealthy") or [])):
            outbox.emit("container.unhealthy", n, {"container": n})
    return {"died": died, "unhealthy": sick}
