"""Compose stacks (stacks.py): what the check calls dangerous, that nothing dangerous is saved or started
without an admin's yes for exactly those findings, and that a restore stays in its place."""
import io
import os
import stat
import tarfile

import pytest

from akari import stacks


def cfg(**svc):
    return {"services": {"app": {"image": "nginx:1.27", "restart": "unless-stopped", **svc}}}


def keys(found, level=None):
    return {f["key"] for f in found if level is None or f["level"] == level}


def test_a_plain_stack_has_nothing_to_say():
    assert stacks.audit(cfg(ports=[{"published": "8080", "target": 80, "host_ip": "127.0.0.1"}]), "/srv/stacks/web") == []


@pytest.mark.parametrize("svc, key", [
    ({"privileged": True}, "app:privileged"),
    ({"network_mode": "host"}, "app:network_mode"),
    ({"pid": "host"}, "app:pid"),
    ({"cap_add": ["CAP_SYS_ADMIN"]}, "app:cap:SYS_ADMIN"),
    ({"devices": [{"source": "/dev/sda", "target": "/dev/sda"}]}, "app:devices"),
    ({"security_opt": ["apparmor:unconfined"]}, "app:secopt:apparmor:unconfined"),
    ({"volumes": [{"type": "bind", "source": "/var/run/docker.sock", "target": "/var/run/docker.sock"}]}, "app:bind:/var/run/docker.sock"),
    ({"volumes": [{"type": "bind", "source": "/etc", "target": "/host-etc"}]}, "app:bind:/etc"),
    ({"volumes": [{"type": "bind", "source": "/", "target": "/host"}]}, "app:bind:/"),
    ({"volumes": [{"type": "bind", "source": "/home/lucy", "target": "/home"}]}, "app:bind:/home/lucy"),
    ({"volumes": [{"type": "bind", "source": "/srv/backups", "target": "/b"}]}, "app:bind:/srv/backups"),
])
def test_what_makes_a_stack_root_on_the_machine_is_a_danger(svc, key):
    assert key in keys(stacks.audit(cfg(**svc), "/srv/stacks/x"), "danger")


@pytest.mark.parametrize("svc, key", [
    ({"volumes": [{"type": "bind", "source": "/var", "target": "/v"}]}, "app:bind:/var"),          # holds /var/lib/docker
    ({"volumes": [{"type": "bind", "source": "/srv", "target": "/s"}]}, "app:bind:/srv"),          # holds the backups
    ({"volumes": [{"type": "bind", "source": "/data", "target": "/d"}]}, "app:bind:/data"),        # holds the homes
    ({"pid": "container:akari"}, "app:pid:container"),
    ({"volumes_from": ["lucent"]}, "app:volumes_from"),
    ({"device_cgroup_rules": ["c 1:3 mr"]}, "app:device_cgroup_rules"),
    ({"build": {"context": "/", "privileged": True}}, "app:build:privileged"),
    ({"build": {"context": "/"}}, "app:build:/"),
    ({"build": {"context": "/srv/stacks/x", "additional_contexts": {"etc": "/etc"}}}, "app:build:etc:/etc"),
])
def test_ways_around_a_bind_mount_are_dangers_too(svc, key):
    assert key in keys(stacks.audit(cfg(**svc), "/srv/stacks/x"), "danger")


@pytest.mark.parametrize("top, key", [
    ({"volumes": {"etc": {"driver": "local", "driver_opts": {"type": "none", "o": "bind", "device": "/etc"}}}}, "–:volume:etc:/etc"),
    ({"secrets": {"shadow": {"file": "/etc/shadow"}}}, "–:secrets:shadow:/etc/shadow"),
    ({"configs": {"keys": {"file": "/root/.ssh/id_ed25519"}}}, "–:configs:keys:/root/.ssh/id_ed25519"),
])
def test_named_volumes_secrets_and_configs_from_system_folders_are_dangers(top, key):
    assert key in keys(stacks.audit({**cfg(), **top}, "/srv/stacks/x"), "danger")


def test_a_build_in_its_own_folder_and_a_secret_beside_it_are_fine():
    found = stacks.audit({**cfg(build={"context": "/srv/stacks/x"}), "secrets": {"pw": {"file": "/srv/stacks/x/pw.txt"}}}, "/srv/stacks/x")
    assert not stacks.risky(found) and not any(f["key"].startswith(("–:secrets", "app:build:")) for f in found)


def test_folders_of_its_own_and_data_folders_are_fine_others_are_worth_a_word():
    found = stacks.audit(cfg(volumes=[
        {"type": "bind", "source": "/srv/stacks/x/data", "target": "/data"},
        {"type": "bind", "source": "/srv/media", "target": "/media"},
        {"type": "bind", "source": "/var/www/site", "target": "/site"},
        {"type": "volume", "source": "db", "target": "/db"}]), "/srv/stacks/x")
    assert keys(found) == {"app:bind:/var/www/site"} and found[0]["level"] == "warn"


# ---------- the folders of other stacks (AUDIT M2) ----------

def bind(src):
    return cfg(volumes=[{"type": "bind", "source": src, "target": "/x"}])


@pytest.mark.parametrize("src", ["/srv/stacks", "/srv/stacks/lucent", "/srv/stacks/lucent/.env", "/srv/stacks/x/../lucent",
                                 "/srv/stacks/xy", "/opt/cloud", "/opt/cloud/data", "/opt"])
def test_the_folders_of_other_stacks_are_a_danger(src):
    assert f"app:bind:{src}" in keys(stacks.audit(bind(src), "/srv/stacks/x", ("/opt/cloud",)), "danger")


def test_other_stacks_are_a_danger_as_a_volume_a_secret_or_a_build_too():
    top = {"volumes": {"v": {"driver_opts": {"type": "none", "o": "bind", "device": "/srv/stacks/lucent"}}},
           "secrets": {"s": {"file": "/srv/stacks/lucent/.env"}}}
    found = keys(stacks.audit({**cfg(build={"context": "/srv/stacks/lucent"}), **top}, "/srv/stacks/x"), "danger")
    assert found == {"–:volume:v:/srv/stacks/lucent", "–:secrets:s:/srv/stacks/lucent/.env", "app:build:/srv/stacks/lucent"}


def test_a_link_in_its_own_folder_does_not_lead_to_another_stack(tmp_path, monkeypatch):
    monkeypatch.setattr(stacks, "ROOT", tmp_path)
    (tmp_path / "x").mkdir()
    (tmp_path / "lucent").mkdir()
    (tmp_path / "x" / "data").symlink_to(tmp_path / "lucent")
    monkeypatch.setattr(stacks, "_bad_path", lambda p: False)
    src = str(tmp_path / "x" / "data")
    assert f"app:bind:{src}" in keys(stacks.audit(bind(src), str(tmp_path / "x")), "danger")


def test_a_stack_keeps_its_own_folder_wherever_it_lies():
    for own in ("/srv/stacks/x", "/opt/cloud"):
        assert not keys(stacks.audit(bind(own + "/data"), own, ("/opt/other", "/srv/stacks/lucent")))
        assert not keys(stacks.audit(bind(own), own, ("/opt/other",)))


def test_opt_is_worth_a_word():
    assert keys(stacks.audit(bind("/opt/tools"), "/srv/stacks/x"), "warn") == {"app:bind:/opt/tools"}


def test_the_check_knows_where_the_other_stacks_are(tmp_path, monkeypatch):
    monkeypatch.setattr(stacks, "STORE", tmp_path / "stacks.json")
    stacks._change(lambda d: d["stacks"].update(cloud={"dir": "/opt/cloud"}, x={"dir": "/opt/x"}))
    monkeypatch.setattr(stacks, "config", lambda *a: cfg(volumes=[{"type": "bind", "source": s, "target": "/t"} for s in ("/opt/cloud", "/opt/x/data")]))
    assert keys(stacks.check("x", "services: {}", "", "/opt/x")["findings"]) == {"app:bind:/opt/cloud"}


# ---------- files Compose reads while it reads the file (AUDIT M3) ----------

@pytest.mark.parametrize("compose, key", [
    ("services: {a: {env_file: /etc/shadow}}", "env_file:/etc/shadow"),
    ("services: {a: {env_file: [.env, ../lucent/.env]}}", "env_file:../lucent/.env"),
    ("services: {a: {env_file: [{path: /etc/shadow, format: raw, required: false}]}}", "env_file:/etc/shadow"),
    ("services: {a: {env_file: '${F}'}}", "env_file:${F}"),
    ("services: {a: {env_file: ~/x}}", "env_file:~/x"),
    ("services: {a: {label_file: [/etc/shadow]}}", "label_file:/etc/shadow"),
    ("services: {a: {extends: {file: ../lucent/compose.yaml, service: a}}}", "extends:../lucent/compose.yaml"),
    ("include: [../lucent/compose.yaml]", "include:../lucent/compose.yaml"),
    ("include: [{path: [a.yaml, /opt/b.yaml]}]", "include:/opt/b.yaml"),
    ("include: [{path: a.yaml, project_directory: /etc}]", "include:/etc"),
    ("include: [{path: a.yaml, env_file: /etc/shadow}]", "env_file:/etc/shadow"),
    ("include: ['https://example.org/x.git']", "include:https://example.org/x.git"),
    ("include: ['oci://example.org/x']", "include:oci://example.org/x"),
    ("include: ['git@example.org:x.git']", "include:git@example.org:x.git"),
    # written so that a search for the word misses it
    ('services: {a: {"env\\x5ffile": /etc/shadow}}', "env_file:/etc/shadow"),
    ("x-a: &a {env_file: /etc/shadow}\nservices: {a: {<<: *a}}", "env_file:/etc/shadow"),
    ("x-p: &p {path: /etc/shadow}\nservices: {a: {env_file: [{<<: *p}]}}", "env_file:/etc/shadow"),
    ("x-p: &p {file: /etc/x.yaml}\nservices: {a: {extends: {<<: [*p], service: b}}}", "extends:/etc/x.yaml"),
    ("services: {a: {env_file: /etc/shadow, env_file: .env}}", "env_file:/etc/shadow"),
    ("services: {}\n---\nservices: {a: {env_file: /etc/shadow}}", "env_file:/etc/shadow"),
    ("services: {a: {env_file: !override [/etc/shadow]}}", "env_file:/etc/shadow"),
])
def test_files_outside_the_stack_that_compose_would_read_are_a_danger(tmp_path, compose, key):
    assert keys(stacks.file_reads(compose, str(tmp_path / "x")), "danger") == {f"–:{key}"}


def test_files_of_the_stack_are_fine(tmp_path):
    assert stacks.file_reads("""
include: [parts/db.yaml, {path: ./web.yaml, project_directory: ./web}]
services:
  a: {env_file: [.env, ./conf/a.env, {path: b.env}], label_file: labels, extends: {file: base.yaml, service: a}}
  b: {extends: a, environment: {PATHS: /etc/shadow}}
  c: {extends: {service: a}}
""", str(tmp_path)) == []


def test_a_file_of_the_stack_does_not_lead_out_of_it(tmp_path):
    d = tmp_path / "x"
    (d / "parts").mkdir(parents=True)
    (d / "parts" / "db.yaml").write_text("services: {a: {env_file: [../.env, ../../lucent/.env]}}")
    (d / "link").symlink_to("/etc/hostname")
    assert keys(stacks.file_reads("include: [parts/db.yaml]", str(d))) == {"–:env_file:../../lucent/.env"}
    assert keys(stacks.file_reads("services: {b: {extends: {file: parts/db.yaml, service: a}}}", str(d))) == {"–:env_file:../../lucent/.env"}
    assert keys(stacks.file_reads("services: {a: {env_file: link}}", str(d))) == {"–:env_file:link"}


@pytest.mark.parametrize("compose", ["services: {a: [", "a: &a [*a]\nservices: {a: {env_file: .env}}"])
def test_what_cannot_be_read_is_refused_and_loops_end(tmp_path, compose):
    if "[*a]" in compose:
        assert stacks.file_reads(compose, str(tmp_path)) == []
        return
    with pytest.raises(stacks.StackError, match="nicht prüfen"):
        stacks.file_reads(compose, str(tmp_path))


def test_a_file_that_includes_itself_is_refused(tmp_path):
    (tmp_path / "a.yaml").write_text("include: [a.yaml]")
    with pytest.raises(stacks.StackError, match="zu viel"):
        stacks.file_reads("include: [a.yaml]", str(tmp_path))


def test_from_lucent_compose_does_not_even_read_such_a_file(tmp_path, monkeypatch):
    monkeypatch.setattr(stacks, "ROOT", tmp_path / "stacks")
    monkeypatch.setattr(stacks, "STORE", tmp_path / "stacks.json")
    asked = []
    monkeypatch.setattr(stacks, "config", lambda *a: asked.append(a) or cfg())
    bad = "services: {a: {image: x, env_file: /etc/shadow}}"
    with pytest.raises(stacks.StackRisk) as e:
        stacks.save("web", bad, new=True, from_lucent=True)
    assert not e.value.fingerprint and not asked and not (stacks.ROOT / "web").exists()
    with pytest.raises(stacks.StackRisk) as e:                       # here an admin may allow it
        stacks.save("web", bad, new=True)
    stacks.save("web", bad, new=True, accept=e.value.fingerprint)
    stacks.save("ok", "services: {a: {image: x, env_file: .env}}", new=True, from_lucent=True)
    assert len(asked) == 3


def test_open_ports_latest_and_no_restart_are_hints():
    found = stacks.audit({"services": {"app": {"image": "nginx", "ports": [{"published": "8080", "target": 80}]}}}, "/srv/stacks/x")
    assert keys(found, "warn") == {"app:port:8080", "app:latest", "app:restart"} and not stacks.risky(found)


def test_the_fingerprint_is_the_dangers_only_in_any_order():
    a = stacks.audit(cfg(privileged=True, network_mode="host"), "/s")
    b = list(reversed(a)) + [{"level": "warn", "key": "app:latest", "service": "app", "text": ""}]
    assert stacks.fingerprint(a) == stacks.fingerprint(b)
    assert stacks.fingerprint(a) != stacks.fingerprint(stacks.audit(cfg(privileged=True), "/s"))


def test_env_lines_must_be_name_value():
    stacks._env_ok("# a comment\nA=1\nexport B_2=x y\n\n")
    with pytest.raises(stacks.StackError, match="Zeile 2"):
        stacks._env_ok("A=1\nnot a line\n")


@pytest.fixture()
def place(tmp_path, monkeypatch):
    monkeypatch.setattr(stacks, "ROOT", tmp_path / "stacks")
    monkeypatch.setattr(stacks, "STORE", tmp_path / "stacks.json")
    found = {"findings": []}

    def check(name, compose, env="", stack_dir=None, **_):
        f = found["findings"]
        return {"ok": True, "findings": f, "fingerprint": stacks.fingerprint(f), "services": ["app"]}
    monkeypatch.setattr(stacks, "check", check)
    return found


DANGER = [{"level": "danger", "service": "app", "text": "läuft privilegiert", "key": "app:privileged"}]


def test_a_new_stack_is_written_with_its_secrets_for_root_only(place):
    stacks.save("web", "services: {}\n", "PASS=x\n", by="lucy", new=True)
    d = stacks.ROOT / "web"
    assert (d / "compose.yaml").read_text() == "services: {}\n"
    assert stat.S_IMODE(os.stat(d / ".env").st_mode) == 0o600
    assert stat.S_IMODE(os.stat(d / "compose.yaml").st_mode) == 0o640
    assert stat.S_IMODE(os.stat(d).st_mode) == 0o750
    with pytest.raises(stacks.StackError, match="gibt es schon"):
        stacks.save("web", "services: {}\n", new=True)


def test_dangers_need_exactly_their_fingerprint(place):
    place["findings"] = DANGER
    with pytest.raises(stacks.StackRisk) as e:
        stacks.save("web", "x", new=True)
    assert e.value.findings == DANGER and e.value.fingerprint
    with pytest.raises(stacks.StackRisk):
        stacks.save("web", "x", new=True, accept="0" * 64)
    stacks.save("web", "x", new=True, accept=e.value.fingerprint)
    assert stacks.get("web")["risky_ok"] == e.value.fingerprint
    # the same dangers again: already allowed; a new one: asked again
    stacks.save("web", "y")
    place["findings"] = DANGER + [{"level": "danger", "service": "app", "text": "", "key": "app:pid"}]
    with pytest.raises(stacks.StackRisk):
        stacks.save("web", "z")


def test_from_lucent_dangers_are_refused_even_with_a_fingerprint(place):
    place["findings"] = DANGER
    with pytest.raises(stacks.StackRisk) as e:
        stacks.save("web", "x", new=True, from_lucent=True, accept=stacks.fingerprint(DANGER))
    assert not e.value.fingerprint
    assert not (stacks.ROOT / "web").exists()


def test_nothing_starts_with_dangers_nobody_allowed(place, monkeypatch):
    stacks.save("web", "x", new=True)
    place["findings"] = DANGER                      # the file changed outside the editor
    monkeypatch.setattr(stacks, "_need", lambda: ["docker", "compose"])
    with pytest.raises(stacks.StackRisk):
        stacks.start("web", "up")
    with pytest.raises(stacks.StackError, match="geändert"):
        stacks.accept("web", "0" * 64)
    stacks.accept("web", stacks.fingerprint(DANGER), by="lucy")
    stacks._gate("web", stacks.get("web"))          # allowed now


def test_names_are_plain():
    for bad in ("", "Web", "../x", "a/b", "-x", "x" * 41):
        with pytest.raises(stacks.StackError):
            stacks._name(bad)


def test_a_backup_file_name_cannot_point_elsewhere(tmp_path, monkeypatch):
    monkeypatch.setattr(stacks, "BACKUPS", tmp_path)
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "web-20261206-043000.tar.gz").write_bytes(b"")
    assert stacks.backup_path("web", "web-20261206-043000.tar.gz").name == "web-20261206-043000.tar.gz"
    for bad in ("../web/web-20261206-043000.tar.gz", "other-20261206-043000.tar.gz", "web-1.tar.gz"):
        with pytest.raises(stacks.StackError):
            stacks.backup_path("web", bad)


def _tar(*members):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        for m, data in members:
            t.addfile(m, io.BytesIO(data) if data is not None else None)
    buf.seek(0)
    return tarfile.open(fileobj=buf, mode="r:gz")


def _file(name, data=b"x", mode=0o644, uid=999):
    m = tarfile.TarInfo(name)
    m.size, m.mode, m.uid, m.gid = len(data), mode, uid, uid
    return m, data


def test_a_restore_keeps_owners_but_drops_setuid(tmp_path):
    t = _tar(_file("volumes/db/data/file", mode=0o4755, uid=os.getuid()))
    assert stacks._extract(t, "volumes/db", tmp_path) == 1
    p = tmp_path / "data" / "file"
    assert p.read_bytes() == b"x"
    assert stat.S_IMODE(os.stat(p).st_mode) == 0o755
    assert os.stat(p).st_uid == os.getuid()


@pytest.mark.parametrize("member", [
    lambda: _file("stack/../../evil"),
    lambda: (_dev("stack/dev"), None),
])
def test_a_restore_refuses_what_leaves_its_place_or_is_a_device(tmp_path, member):
    m, data = member()
    with pytest.raises(tarfile.FilterError):
        stacks._extract(_tar((m, data)), "stack", tmp_path / "out")
    assert not (tmp_path / "evil").exists()


def _dev(name):
    m = tarfile.TarInfo(name)
    m.type, m.devmajor, m.devminor = tarfile.CHRTYPE, 1, 3
    return m


def test_a_restore_does_not_write_through_a_link_to_elsewhere(tmp_path):
    out, outside = tmp_path / "out", tmp_path / "outside"
    outside.mkdir()
    link = tarfile.TarInfo("stack/link")
    link.type, link.linkname = tarfile.SYMTYPE, str(outside)
    with pytest.raises(tarfile.FilterError):
        stacks._extract(_tar((link, None), _file("stack/link/planted")), "stack", out)
    assert not (outside / "planted").exists()


def test_a_running_job_is_seen_whatever_order_systemctl_prints(monkeypatch):
    import subprocess
    out = "Description=akari stack update web\nActiveState=active\n"
    monkeypatch.setattr(stacks, "_run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, out, ""))
    assert stacks.job_running("web") == "update"
    out = "Description=akari stack update web\nActiveState=inactive\n"
    assert stacks.job_running("web") is None


def test_a_failed_pull_is_not_everything_current(monkeypatch):
    import subprocess
    monkeypatch.setattr(stacks, "_compose", lambda *a, **k: subprocess.CompletedProcess(a, 1, "", ""))
    with pytest.raises(stacks.StackError, match="offen"):
        stacks._check_one("web", {})


def test_the_jobs_of_all_stacks_come_from_one_systemctl_call(monkeypatch):
    import subprocess
    calls = []
    out = ("ActiveState=active\nId=akari-stack-web.service\nDescription=akari stack backup web\n\n"
           "Id=akari-stack-db.service\nActiveState=inactive\nDescription=akari stack up db\n\n"
           "Description=akari stack restore wiki\nId=akari-stack-wiki.service\nActiveState=activating\n")
    monkeypatch.setattr(stacks, "_run", lambda cmd, **kw: calls.append(cmd) or subprocess.CompletedProcess(cmd, 0, out, ""))
    assert stacks.jobs_running(["db", "web", "wiki"]) == {"web": "backup", "wiki": "restore"}
    assert len(calls) == 1 and stacks.jobs_running([]) == {} and len(calls) == 1


# ---- a restore checks the backup, not only what is there now (AUDIT N7) ---------
@pytest.fixture()
def restore(place, tmp_path, monkeypatch):
    """A stack web with a volume, another stack's volume beside it, and what Compose is asked to do."""
    import json
    import subprocess
    monkeypatch.setattr(stacks, "BACKUPS", tmp_path / "backups")
    monkeypatch.setattr(stacks, "VOLUMES", tmp_path / "volumes")
    stacks.save("web", "services: {}\n", "A=1\n", new=True)
    d = stacks.ROOT / "web"

    def check(name, compose, env="", stack_dir=None, **_):
        inc = d / "more.yaml"
        if "more.yaml" in compose and not inc.exists():
            raise stacks.StackError("Compose nimmt die Datei so nicht an: more.yaml fehlt")
        f = DANGER if "privileged" in compose or ("more.yaml" in compose and "privileged" in inc.read_text()) else []
        return {"ok": True, "findings": f, "fingerprint": stacks.fingerprint(f), "services": ["app"]}
    monkeypatch.setattr(stacks, "check", check)
    docker = {"web_db": {"com.docker.compose.project": "web"}, "shop_db": {"com.docker.compose.project": "shop"},
              "hand": {}, "f" * 64: {"com.docker.volume.anonymous": ""}}
    mounted = ["web_db"]
    for v in docker:
        (stacks.VOLUMES / v / "_data").mkdir(parents=True)
        (stacks.VOLUMES / v / "_data" / "old").write_text("old")
    monkeypatch.setattr(stacks.dockersock, "get", lambda path, *a, **k: {"Volumes": [{"Name": n, "Labels": x} for n, x in docker.items()]})
    monkeypatch.setattr(stacks.dockersock, "containers", lambda *a, **k: [{"Mounts": [{"Type": "volume", "Name": v} for v in mounted]}])
    asked = []

    def compose(name, s, *args, **_):
        asked.append(args[0])
        return subprocess.CompletedProcess(args, 0, "", "")
    monkeypatch.setattr(stacks, "_compose", compose)
    file = "web-20261224-120000.tar.gz"

    def run(compose="services: {}  # old\n", vols=("web_db",), more=(), manifest=None):
        (stacks.BACKUPS / "web").mkdir(parents=True, exist_ok=True)
        head = json.dumps({"stack": "web", "volumes": list(vols)} if manifest is None else manifest).encode()
        me = os.getuid()
        members = [_file("akari-backup.json", head, uid=me), _file("stack/compose.yaml", compose.encode(), uid=me),
                   *(_file(n, x, uid=me) for n, x in more), *(_file(f"volumes/{v}/new", b"new", uid=me) for v in vols)]
        with tarfile.open(stacks.BACKUPS / "web" / file, "w:gz") as t:
            for m, data in members:
                t.addfile(m, io.BytesIO(data))
        asked.clear()
        ok = stacks.job_main(["restore", "web", file]) == 0
        return ok, stacks.load()["last"]["web"]["note"]
    run.asked, run.mounted, run.docker, run.dir = asked, mounted, docker, d
    run.has = lambda v: sorted(p.name for p in (stacks.VOLUMES / v / "_data").iterdir())
    return run


def test_a_restore_brings_back_files_and_volumes(restore):
    assert restore() == (True, "")
    assert restore.asked == ["down", "create", "up"] and restore.has("web_db") == ["new"]
    assert "# old" in (restore.dir / "compose.yaml").read_text()


def test_a_backup_with_dangers_nobody_allowed_stops_nothing(restore):
    ok, note = restore("services: {app: {privileged: true}}\n")
    assert not ok and "läuft privilegiert" in note
    assert restore.asked == [] and restore.has("web_db") == ["old"]
    assert "privileged" not in (restore.dir / "compose.yaml").read_text()
    stacks._change(lambda st: st["stacks"]["web"].update(risky_ok=stacks.fingerprint(DANGER)))
    assert restore("services: {app: {privileged: true}}\n")[0]                       # allowed: as before


def test_the_last_file_of_a_name_counts_as_in_extracting(restore):
    ok, _ = restore(more=[("stack/./compose.yaml", b"services: {app: {privileged: true}}")])
    assert not ok and restore.asked == []


def test_files_outside_the_stack_are_refused_before_compose_reads_them(restore, monkeypatch):
    monkeypatch.setattr(stacks, "check", lambda *a, **k: pytest.fail("Compose read it"))
    ok, note = restore("services: {app: {image: x, env_file: /etc/shadow}}\n")
    assert not ok and "/etc/shadow" in note and restore.asked == []


def test_what_shows_only_after_unpacking_is_not_started(restore):
    inc = "include: [more.yaml]\nservices: {}\n"
    ok, note = restore(inc, more=[("stack/more.yaml", b"services: {app: {privileged: true}}")])
    assert not ok and "bleibt angehalten" in note
    assert restore.asked == ["down"] and restore.has("web_db") == ["old"]
    (restore.dir / "more.yaml").unlink()
    (restore.dir / "compose.yaml").write_text("services: {}\n")
    assert restore(inc, more=[("stack/more.yaml", b"services: {}")])[0]               # a file only the backup has is no obstacle


@pytest.mark.parametrize("v", ["shop_db", "hand"])
def test_a_backup_cannot_overwrite_the_volumes_of_others(restore, v):
    ok, note = restore(vols=("web_db", v))
    assert not ok and v in note and restore.asked == []
    assert restore.has(v) == ["old"] and restore.has("web_db") == ["old"]
    restore.mounted.append(v)                                                       # the stack really uses it
    assert restore(vols=("web_db", v))[0] and restore.has(v) == ["new"]


def test_volumes_the_stack_no_longer_has_are_left_out(restore):
    gone = "f" * 64
    assert restore(vols=("web_db", gone, "web_never"))[0]
    assert restore.has("web_db") == ["new"] and restore.has(gone) == ["old"]
    assert not (stacks.VOLUMES / "web_never").exists()


@pytest.mark.parametrize("manifest", [[], "x", {"stack": "shop"}, {"stack": "web", "volumes": [7]}, {"stack": "web", "volumes": "web_db"},
                                      {"stack": "web", "volumes": ["../../etc"]}])
def test_a_manifest_that_is_none_stops_nothing(restore, manifest):
    ok, note = restore(manifest=manifest)
    assert not ok and note and restore.asked == []
