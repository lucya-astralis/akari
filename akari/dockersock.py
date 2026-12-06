"""Docker's API over its socket, synchronous and with the standard library only.

For the core (stacks.py, firewall.py, the akari command), which has no httpx:
akari-web's docker.py keeps its own async client. Whoever holds the socket is
root on the machine, so only root code calls this."""

from __future__ import annotations

import http.client
import json
import os
import socket
import urllib.parse

SOCKET = os.environ.get("AKARI_DOCKER_SOCKET", "/var/run/docker.sock")
API = "/v1.43"


class DockerUnavailable(RuntimeError):
    pass


class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, path: str, timeout: float):
        super().__init__("docker", timeout=timeout)
        self._path = path

    def connect(self):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(self.timeout)
        s.connect(self._path)
        self.sock = s


def available() -> bool:
    return os.path.exists(SOCKET)


def get(path: str, params: dict | None = None, timeout: float = 10):
    """GET a path of the API (without /v1.43), parsed from JSON."""
    if not available():
        raise DockerUnavailable("Docker läuft nicht.")
    q = f"?{urllib.parse.urlencode(params)}" if params else ""
    conn = _UnixConnection(SOCKET, timeout)
    try:
        conn.request("GET", f"{API}{path}{q}")
        r = conn.getresponse()
        body = r.read()
    except OSError as e:
        raise DockerUnavailable(f"Docker antwortet nicht ({e.__class__.__name__}).") from None
    finally:
        conn.close()
    if r.status >= 400:
        try:
            msg = json.loads(body).get("message")
        except ValueError:
            msg = None
        raise DockerUnavailable(msg or f"Docker: Fehler {r.status}")
    return json.loads(body or b"null")


def containers(all_: bool = True, project: str | None = None) -> list[dict]:
    params = {"all": "1" if all_ else "0"}
    if project:
        params["filters"] = json.dumps({"label": [f"com.docker.compose.project={project}"]})
    return get("/containers/json", params)


def published(rows: list[dict] | None = None) -> list[dict]:
    """Every port a container publishes on the host: port/proto, the host address, and who publishes it."""
    out, seen = [], set()
    for c in rows if rows is not None else containers(all_=False):
        labels = c.get("Labels") or {}
        name = (c.get("Names") or ["/?"])[0].lstrip("/")
        for p in c.get("Ports") or []:
            if not p.get("PublicPort"):
                continue
            key = (p["PublicPort"], p.get("Type", "tcp"), p.get("IP") or "")
            if key in seen:
                continue
            seen.add(key)
            out.append({"port": f"{p['PublicPort']}/{p.get('Type', 'tcp')}", "ip": p.get("IP") or "0.0.0.0",
                        "container": name, "private": p.get("PrivatePort"),
                        "stack": labels.get("com.docker.compose.project")})
    return sorted(out, key=lambda x: (int(x["port"].split("/")[0]), x["port"], x["ip"]))
