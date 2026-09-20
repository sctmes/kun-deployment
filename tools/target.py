#!/usr/bin/env python3
"""Small-1 target operations. JSON stdin is data, never a shell program."""
import fcntl
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid

STATE = pathlib.Path("/var/lib/kun-deployment")
RUNTIME = pathlib.Path("/run/kun-deployment")
PROFILE = pathlib.Path("/nix/var/nix/profiles/system")
CURRENT = pathlib.Path("/run/current-system")
ROOTS = pathlib.Path("/nix/var/nix/gcroots/kun-deployment")


class Error(RuntimeError):
    pass


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic_record(path, value):
    fd, name = tempfile.mkstemp(prefix=".record-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
        sync_directory(path.parent)
    finally:
        pathlib.Path(name).unlink(missing_ok=True)


def run(argv, *, timeout=180):
    return subprocess.run(argv, check=True, text=True, stdout=subprocess.PIPE,
                          stderr=sys.stderr, timeout=timeout).stdout.strip()


def emit(value):
    print(json.dumps(value, sort_keys=True), flush=True)


def receive():
    line = sys.stdin.readline()
    if not line:
        raise Error("controller disconnected; maintenance remains isolated")
    value = json.loads(line)
    if not isinstance(value, dict):
        raise Error("expected a JSON object")
    return value


def system_path(manifest):
    path = manifest["artifacts"]["system"]["storePath"]
    if not isinstance(path, str) or not re.fullmatch(r"/nix/store/[a-z0-9]{32}-[A-Za-z0-9+._?=-]+", path):
        raise Error("invalid system store path")
    return pathlib.Path(path)


def check_material(manifest):
    system = system_path(manifest)
    packaged = read(system / "etc/kun-deployment/release.json")
    # The builder adds native NAR evidence after system evaluation. Compare the
    # declaration without those additive fields; cache verification checks them.
    declared = manifest | {"software": manifest["software"] | {"packages": {
        name: {key: value for key, value in package.items()
               if key not in ("narHash", "narSize", "closureSize")}
        for name, package in manifest["software"]["packages"].items()
    }}}
    if any(declared.get(key) != value for key, value in packaged.items()):
        raise Error("manifest does not describe the packaged system")
    if manifest["node"]["targetIdentity"] != pathlib.Path("/etc/kun-deployment-target").read_text().strip():
        raise Error("installed target identity mismatch")
    run(["nix-store", "--query", "--requisites", str(system)])
    return system


def pin(name, system):
    ROOTS.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = ROOTS / ("." + uuid.uuid4().hex)
    temporary.symlink_to(system)
    os.replace(temporary, ROOTS / name)
    sync_directory(ROOTS)


def fence():
    RUNTIME.mkdir(mode=0o755, exist_ok=True)
    RUNTIME.chmod(0o755)
    (RUNTIME / "maintenance").touch(mode=0o644)


def http_code(url, *, timeout=5):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=timeout) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code


def health(manifest, *, isolated):
    site = read(system_path(manifest) / "etc/kun-deployment/site.json")
    ports = site["ports"]
    public = f'http://{site["businessAddress"]}:{ports["http"]}'
    if http_code(public + "/status.json") != 200:
        raise Error("status is not reachable during maintenance")
    if isolated and http_code(public + "/") != 503:
        raise Error("business isolation did not return HTTP 503")
    if http_code(f'http://127.0.0.1:{ports["kun"]}/health/ready') != 200:
        raise Error("application is not ready")


def check_system_identity(manifest):
    system = check_material(manifest)
    if CURRENT.resolve() != system or PROFILE.resolve() != system:
        raise Error("running system and boot profile do not match the requested system")
    # systemd-boot's pinned builder writes an explicit default entry for the profile.
    defaults = [line.split()[1] for line in pathlib.Path("/boot/loader/loader.conf").read_text().splitlines()
                if line.startswith("default ")]
    if len(defaults) != 1 or not re.fullmatch(r"[A-Za-z0-9_.+-]+", defaults[0]):
        raise Error("bootloader has no unambiguous default entry")
    entry = pathlib.Path("/boot/loader/entries") / defaults[0]
    if entry.suffix != ".conf":
        entry = entry.with_suffix(".conf")
    if f"init={system}/init" not in entry.read_text().split():
        raise Error("next boot does not select the requested system")
    return system


def check_system(manifest):
    check_system_identity(manifest)
    pid = run(["systemctl", "show", "--property", "MainPID", "--value", "kun.service"])
    if not pid.isdecimal() or int(pid) == 0:
        raise Error("application has no running process")
    expected = pathlib.Path(manifest["software"]["packages"]["kun"]["storePath"]) / "bin/kun"
    if pathlib.Path(f"/proc/{pid}/exe").resolve() != expected.resolve():
        raise Error("running application executable does not match the release")
    health(manifest, isolated=True)


def wait_for_install(manifest):
    system = check_system_identity(manifest)
    site = read(system / "etc/kun-deployment/site.json")
    public = f'http://{site["businessAddress"]}:{site["ports"]["http"]}'
    ready = f'http://127.0.0.1:{site["ports"]["kun"]}/health/ready'
    expected = (pathlib.Path(manifest["software"]["packages"]["kun"]["storePath"]) / "bin/kun").resolve()
    names = ("kun.service", "kun-surrealdb.service", "kun-module-init.service")
    properties = "Id,LoadState,ActiveState,SubState,Result,ExecMainStatus,MainPID,Job"
    deadline = time.monotonic() + 120
    states = "no service snapshot"

    def remaining():
        seconds = deadline - time.monotonic()
        if seconds <= 0:
            raise Error(f"installation readiness timed out; {states}")
        return seconds

    def status(url):
        try:
            return http_code(url, timeout=min(5, remaining()))
        except urllib.error.URLError as error:
            if not isinstance(error.reason, (ConnectionRefusedError, TimeoutError)):
                raise
        except TimeoutError:
            pass
        return None

    while True:
        remaining()
        if CURRENT.resolve() != system or PROFILE.resolve() != system:
            raise Error("running system and boot profile do not match the requested system")
        try:
            output = run(["systemctl", "show", "--property", properties, *names], timeout=min(5, remaining()))
        except subprocess.TimeoutExpired as error:
            raise Error(f"installation service query timed out; {states}") from error
        units = [dict(line.split("=", 1) for line in block.splitlines()) for block in output.split("\n\n")]
        if len(units) != len(names) or {unit.get("Id") for unit in units} != set(names):
            raise Error("uninterpretable installation service snapshot")
        states = "; ".join(f'{u.get("Id")}={u.get("ActiveState")}/{u.get("SubState")} result={u.get("Result")} pid={u.get("MainPID")}' for u in units)
        for unit in units:
            if (unit.get("LoadState") != "loaded" or unit.get("Result") != "success"
                    or unit.get("ExecMainStatus") != "0"
                    or unit.get("ActiveState") not in ("active", "activating", "inactive")
                    or not unit.get("MainPID", "").isdecimal()
                    or "Job" not in unit
                    or (unit["Job"] != "" and not (unit["Job"].isascii() and unit["Job"].isdecimal()))):
                raise Error(f"installation service failed or has an invalid state; {states}")
        app = next(unit for unit in units if unit["Id"] == "kun.service")
        pid = app["MainPID"]
        if int(pid) and pathlib.Path(f"/proc/{pid}/exe").resolve() != expected:
            raise Error("running application executable does not match the release")
        pending = any(u["ActiveState"] == "activating" or int(u["Job"] or "0") for u in units)
        if not int(pid) and not pending:
            raise Error(f"application has no running process or pending startup; {states}")
        fence_code = status(public + "/")
        if fence_code not in (None, 503):
            raise Error("business isolation did not return HTTP 503")
        status_code = status(public + "/status.json")
        if status_code not in (None, 200, 503):
            raise Error("unexpected status response during installation")
        ready_code = status(ready) if int(pid) else None
        if ready_code not in (None, 200, 503):
            raise Error("unexpected application readiness response")
        remaining()
        if app["ActiveState"] == "active" and int(pid) and (fence_code, status_code, ready_code) == (503, 200, 200):
            return
        time.sleep(min(1, remaining()))


def activate(manifest):
    system = check_material(manifest)
    run(["systemctl", "stop", "kun.service"])
    run(["nix-env", "--profile", str(PROFILE), "--set", str(system)])
    run([str(system / "bin/switch-to-configuration"), "switch"])
    deadline = time.monotonic() + 60
    while True:
        try:
            check_system(manifest)
            return
        except (Error, OSError, subprocess.SubprocessError):
            if time.monotonic() >= deadline:
                raise
            time.sleep(1)


def inspect():
    manifest = STATE / "installed-manifest.json"
    operation = STATE / "maintenance.json"
    return {"installed": read(manifest) if manifest.exists() else None,
            "operation": read(operation) if operation.exists() else None,
            "currentSystem": str(CURRENT.resolve()), "profileSystem": str(PROFILE.resolve())}


def acknowledge(event, operation):
    emit({"event": event, "operationId": operation["id"]})
    response = receive()
    if response != {"action": event, "operationId": operation["id"]}:
        raise Error("invalid controller acknowledgement; maintenance remains isolated")


def complete(manifest, previous):
    pin("current", system_path(manifest))
    if previous is not None:
        pin("previous", system_path(previous))
        atomic_record(STATE / "previous-manifest.json", previous)
    atomic_record(STATE / "installed-manifest.json", manifest)
    (STATE / "maintenance.json").unlink()
    sync_directory(STATE)
    (RUNTIME / "maintenance").unlink(missing_ok=True)


def operate(request):
    kind = request.get("operation")
    if kind not in ("install", "update", "rollback", "recover"):
        raise Error("unsupported operation")
    new = request["manifest"]
    target = check_material(new)
    state = inspect()
    old = state["installed"]
    pending = state["operation"]
    if kind == "install":
        if old is not None or pending is not None:
            raise Error("install cannot overwrite existing deployment state")
    elif kind == "recover":
        if pending is None or pending["oldManifest"] != new:
            raise Error("recovery bundle does not match the unfinished operation")
        if state["currentSystem"] not in (pending["oldSystem"], pending["newSystem"]) or state["profileSystem"] not in (pending["oldSystem"], pending["newSystem"]):
            raise Error("recovery encountered an unrecognized system/profile")
        old = new
    else:
        if pending is not None:
            raise Error("unfinished operation requires explicit rollback --recover")
        if old is None or old.get("compatibility") != new.get("compatibility"):
            raise Error("missing installed record or incompatible release")
        old_system = check_material(old)
        if state["currentSystem"] != str(old_system) or state["profileSystem"] != str(old_system):
            raise Error("installed record does not match runtime and boot profile")
    if old is not None:
        pin("previous", check_material(old))
    pin("pending", target)
    operation = pending if kind == "recover" else {
        "id": uuid.uuid4().hex, "operation": kind, "oldManifest": old,
        "oldSystem": str(system_path(old)) if old else None,
        "newSystem": str(target), "phase": "isolating"}
    atomic_record(STATE / "maintenance.json", operation)
    fence()
    if kind == "install":
        wait_for_install(new)
    else:
        # Verify the public fence before stopping or switching anything.
        site_manifest = old
        site = read(system_path(site_manifest) / "etc/kun-deployment/site.json")
        public = f'http://{site["businessAddress"]}:{site["ports"]["http"]}'
        if http_code(public + "/") != 503 or http_code(public + "/status.json") != 200:
            raise Error("maintenance HTTP gate failed; no switch attempted")
    acknowledge("isolated", operation)
    try:
        if kind != "install":
            operation["phase"] = "switching"
            atomic_record(STATE / "maintenance.json", operation)
            activate(new)
    except subprocess.TimeoutExpired as error:
        raise Error("activation timed out with uncertain state; explicit recovery required") from error
    except (Error, OSError, subprocess.CalledProcessError) as error:
        # A live controller must explicitly authorize deterministic restoration.
        emit({"event": "activation-failed", "operationId": operation["id"], "error": str(error)})
        response = receive()
        if old is None or response != {"action": "restore", "operationId": operation["id"]}:
            raise Error("restoration not acknowledged; maintenance remains isolated")
        activate(old)
        acknowledge("restored", operation)
        complete(old, None)
        emit({"event": "failed-restored", "operationId": operation["id"]})
        return
    operation["phase"] = "awaiting-confirmation"
    atomic_record(STATE / "maintenance.json", operation)
    acknowledge("switched", operation)
    check_system(new)
    complete(new, old if kind != "recover" else None)
    emit({"event": "complete", "operationId": operation["id"]})


def main():
    os.umask(0o077)
    try:
        request = receive()
        if request == {"operation": "inspect"}:
            emit(inspect())
            return 0
        STATE.mkdir(mode=0o700, exist_ok=True)
        with (STATE / "operation.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise Error("another deployment operation holds the target lock") from error
            operate(request)
        return 0
    except (Error, OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print("target deployment error:", error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
