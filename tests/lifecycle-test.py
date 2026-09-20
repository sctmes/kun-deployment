import json
import shlex
import tarfile
from test_driver.errors import RequestedAssertionFailed

assert runtime.is_absolute() and runtime.is_dir()
assert (runtime.stat().st_mode & 0o077) == 0
controller.start()
controller.wait_for_unit("multi-user.target")
controller.succeed("test -z \"$(ip route show default)\"")
controller.succeed("! findmnt -rn -t 9p")
controller.succeed("test -z \"$(find /nix/store -maxdepth 1 -name '*kun*')\"")

with subtest("G2 current artifacts bootstrap on a clean offline controller"):
    controller.wait_for_unit("mnt-delivery.mount")
    controller.wait_for_unit("growpart.service")
    controller.wait_for_unit("systemd-growfs-root.service")
    # Budget both archive copies, retained extraction plus bootstrap scratch,
    # and all imported NARs. Counting shared store paths twice is conservative.
    required_space = 0
    for name in ("old", "new"):
        archive = runtime / "delivery" / (name + ".tar.gz")
        required_space += archive.stat().st_size
        with tarfile.open(archive, "r:gz") as bundle:
            for member in bundle:
                if member.isfile():
                    required_space += 2 * member.size
                if member.name.endswith(".narinfo"):
                    info = bundle.extractfile(member)
                    assert info is not None
                    required_space += int(next(line.split(b":", 1)[1] for line in info if line.startswith(b"NarSize:")))
    capacity = controller.succeed("df -B1 --output=size,avail,target /root /nix/store /tmp")
    print(f"Controller capacity before import; required bytes={required_space}\n{capacity}")
    for row in capacity.splitlines()[1:]:
        size, available, mount = row.split(maxsplit=2)
        assert int(available) >= required_space, (mount, size, available, required_space)
    controller.succeed("mkdir -m 0700 -p '/root/release space'")
    for name in ("old.tar.gz", "old.sha256", "deployment-bootstrap", "cache.pub", "admin", "known_hosts"):
        controller.succeed(shlex.join(["cp", "/mnt/delivery/" + name, "/root/release space/" + name]))
    controller.succeed("chmod 0600 '/root/release space/admin'")
    controller.succeed("cd /; bash '/root/release space/deployment-bootstrap' '/root/release space/old.tar.gz' '/root/release space/old.sha256' '/root/release space/cache.pub'", timeout=900)
    controller.succeed("cd '/root/release space'; tar -xzf old.tar.gz; mv kun-small-1 old")
    manifest = json.loads(controller.succeed("cat '/root/release space/old/manifest.json'"))
    tools = manifest["artifacts"]["tools"]["storePath"] + "/bin/deployment-ops"

target.start(allow_reboot=True)
ssh = ["ssh", "-F", "/dev/null", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
       "-o", "GlobalKnownHostsFile=/dev/null", "-o", 'UserKnownHostsFile="/root/release space/known_hosts"',
       "-o", "ConnectTimeout=5", "-i", "/root/release space/admin", "root@192.0.2.10"]
controller.wait_until_succeeds(shlex.join(ssh + ["true"]), timeout=180)

def operation(command: str, bundle: str) -> str:
    return shlex.join([tools, command, "--bundle", "/root/release space/" + bundle,
                      "--cache-public-key", "/root/release space/cache.pub",
                      "--identity-file", "/root/release space/admin",
                      "--known-hosts", "/root/release space/known_hosts", "--host", "192.0.2.10"])

def remote(command: str) -> str:
    assert controller.shell is not None
    previous_timeout = controller.shell.gettimeout()
    controller.shell.settimeout(65)
    try:
        return controller.succeed(shlex.join(ssh + [command]) + " < /dev/null", timeout=60)
    finally:
        controller.shell.settimeout(previous_timeout)

def reject(command: str, reason: str, *, timeout: int = 300, expected_code: int = 1) -> None:
    code, output = controller.execute(command + " 2>&1", timeout=timeout)
    print(f"Rejection exit={code}, expected={expected_code}, reason={reason}")
    assert code == expected_code and reason in output, (code, reason, output)

def target_state() -> dict:
    return json.loads(controller.succeed(shlex.join(ssh + ["/run/current-system/sw/bin/kun-deployment-target"]) + " <<'JSON'\n{\"operation\":\"inspect\"}\nJSON"))

def http(path: str, *, body: str | None = None) -> str:
    argv = [curl, "--max-time", "10", "--silent", "--show-error", "--write-out", "\n%{http_code}"]
    if body is not None:
        argv += ["--request", "POST", "--header", "Content-Type: application/json", "--data-raw", body]
    output = controller.succeed(shlex.join(argv + ["http://192.0.2.10" + path]))
    response, _, status = output.rpartition("\n")
    print(f"HTTP {path}: status={status.strip()} body={response[:2048]!r}")
    return status.strip()

def wait_for_readiness() -> None:
    probe = shlex.join([curl, "--max-time", "5", "--silent", "--show-error", "--output", "/dev/null",
                       "--write-out", "%{http_code}", "http://127.0.0.1:10584/health/ready"])
    controller.wait_until_succeeds(shlex.join(ssh + ['test "$(' + probe + ')" = 200']), timeout=180)

def assert_rows(names: tuple[str, ...] = ("old", "new")) -> None:
    query = " ".join(f"RETURN array::len((SELECT * FROM `store-lifecycle-{name}`));" for name in names)
    result = json.loads(remote(shlex.join([curl, "--max-time", "10", "--fail", "--silent", "--show-error",
                                          "--header", "Surreal-NS: kun", "--header", "Surreal-DB: kun",
                                          "--header", "Accept: application/json", "--data-raw", query,
                                          "http://127.0.0.1:8000/sql"])))
    assert len(result) == len(names) and all(item["status"] == "OK" and item["result"] == 1 for item in result), result

with subtest("SSH remote helper preserves stdin ownership, output, and failure status"):
    assert remote("timeout 2 sh -c 'if IFS= read -r line; then exit 9; fi'") == ""
    assert remote("printf 'remote-roundtrip\\n'") == "remote-roundtrip\n"
    try:
        remote("exit 7")
    except RequestedAssertionFailed as error:
        assert "(exit code 7)" in str(error), str(error)
    else:
        raise AssertionError("remote command unexpectedly succeeded: exit 7")

with subtest("G3 strict SSH and node/disk guards reject before touching the disk"):
    controller.succeed("cp '/root/release space/old/manifest.json' /root/original-manifest.json")
    before = remote("head -c 1048576 /dev/disk/by-id/virtio-kun-small-1 | sha256sum")
    for section, field, value, reason in (
        ("node", "targetIdentity", "wrong", "target identity mismatch"),
        ("disk", "serial", "wrong", "disk serial mismatch"),
        ("disk", "minimumBytes", 2**60, "disk is too small or has invalid capacity"),
        ("disk", "stablePath", "/dev/disk/by-id/wrong", "stable target disk is missing or ambiguous"),
    ):
        controller.succeed(shlex.join([python, "-c", "import pathlib,sys,json; m=json.load(open('/root/original-manifest.json')); m[sys.argv[1]][sys.argv[2]]=json.loads(sys.argv[3]); pathlib.Path('/root/release space/old/manifest.json').write_text(json.dumps(m))",
                                      section, field, json.dumps(value)]))
        reject(operation("install", "old"), reason)
        assert remote("head -c 1048576 /dev/disk/by-id/virtio-kun-small-1 | sha256sum") == before
    controller.succeed("cp /root/original-manifest.json '/root/release space/old/manifest.json'")
    controller.succeed("cp '/root/release space/known_hosts' /root/good_known_hosts; printf '192.0.2.10 ' > '/root/release space/known_hosts'; cat /mnt/delivery/admin.pub >> '/root/release space/known_hosts'")
    reject(shlex.join(ssh + ["true"]), "Host key verification failed", expected_code=255)
    reject(operation("install", "old"), "Host key verification failed")
    installer = manifest["artifacts"]["installer"]["storePath"] + "/bin/nixos-anywhere"
    controller.succeed("cp '/root/release space/admin' /root/admin; cp '/root/release space/known_hosts' /root/bad_known_hosts")
    # Upstream retries enrollment forever. Complete real enrollment with the
    # trusted key, then change only this invocation's host-key fixture so the
    # installer's real fact-gathering SSH must reject it and terminate.
    real_copy_id = controller.succeed("command -v ssh-copy-id").strip()
    enrollment = "#!/run/current-system/sw/bin/bash\nset -eu\n" + shlex.quote(real_copy_id) + ' "$@"\ncp /root/bad_known_hosts /root/installer_known_hosts\n'
    controller.succeed("mkdir -m 0700 /root/g3-enrollment-bin; cp /root/good_known_hosts /root/installer_known_hosts")
    controller.succeed(shlex.join(["printf", "%s", enrollment]) + " > /root/g3-enrollment-bin/ssh-copy-id; chmod 0700 /root/g3-enrollment-bin/ssh-copy-id")
    reject(shlex.join(["env", "PATH=/root/g3-enrollment-bin:/run/current-system/sw/bin", installer,
                                "--store-paths", manifest["storeRoots"][1], manifest["storeRoots"][0],
                                "--kexec", "/root/release space/old/kexec.tar.gz", "--phases", "kexec", "-i", "/root/admin",
                                "--ssh-option", "UserKnownHostsFile=/root/installer_known_hosts", "--ssh-option", "StrictHostKeyChecking=yes",
                                "--ssh-option", "GlobalKnownHostsFile=/dev/null", "--ssh-option", "UpdateHostKeys=no",
                                "--ssh-option", "BatchMode=yes", "root@192.0.2.10"]) + " < /dev/null",
           "Host key verification failed", timeout=120)
    controller.succeed("cmp /root/installer_known_hosts /root/bad_known_hosts")
    controller.succeed("cp /root/good_known_hosts '/root/release space/known_hosts'")
    assert remote("head -c 1048576 /dev/disk/by-id/virtio-kun-small-1 | sha256sum") == before

with subtest("G4 real offline install followed by boot without bootstrap media"):
    remote("cmp /etc/ssh/authorized_keys.d/root /run/kun-bootstrap-credentials/admin.pub")
    # The driver exposes a terminal; this unattended installer must not claim it.
    controller.succeed(operation("install", "old") + " < /dev/null", timeout=1200)
    target.crash()
    (runtime / "installed-boot").touch()
    target.start(allow_reboot=True)
    controller.wait_until_succeeds(shlex.join(ssh + ["true"]), timeout=180)
    # The installed image has no test backdoor; all checks cross real SSH.
    state = target_state()
    assert state["installed"] == manifest
    assert state["currentSystem"] == state["profileSystem"] == manifest["storeRoots"][0]
    controller.wait_until_succeeds(shlex.join([curl, "--max-time", "10", "--fail", "--silent", "http://192.0.2.10/status.json"]), timeout=180)
    wait_for_readiness()
    assert http("/store/lifecycle-old", body=request_body) == "200"
    assert_rows(("old",))

with subtest("G5 real app-only update and rollback retain old and newly written data"):
    controller.succeed("cp /mnt/delivery/new.tar.gz '/root/release space/'; cp /mnt/delivery/new.sha256 '/root/release space/'")
    controller.succeed("cd /; bash '/root/release space/deployment-bootstrap' '/root/release space/new.tar.gz' '/root/release space/new.sha256' '/root/release space/cache.pub'", timeout=900)
    controller.succeed("cd '/root/release space'; tar -xzf new.tar.gz; mv kun-small-1 new")
    updated = json.loads(controller.succeed("cat '/root/release space/new/manifest.json'"))
    assert manifest["compatibility"] == updated["compatibility"]
    assert manifest["software"]["commit"] != updated["software"]["commit"]
    assert manifest["software"]["packages"]["kun"]["storePath"] != updated["software"]["packages"]["kun"]["storePath"]
    controller.succeed(operation("update", "new"), timeout=900)
    assert http("/store/lifecycle-new", body=request_body) == "200"
    assert_rows()
    controller.succeed(operation("rollback", "old"), timeout=900)
    target.crash()
    target.start(allow_reboot=True)
    controller.wait_until_succeeds(shlex.join([curl, "--max-time", "10", "--fail", "--silent", "http://192.0.2.10/status.json"]), timeout=180)
    assert remote("readlink -f /run/current-system").strip() == manifest["storeRoots"][0]
    wait_for_readiness()
    assert_rows()

def interrupted_switch(stop_at: str) -> None:
    # This disposable controller uses the same target protocol, stopping before
    # the chosen acknowledgement. EOF therefore models real controller loss.
    script = r'''
import json, os, subprocess, sys
ssh, manifest, stop = json.loads(sys.argv[1]), json.load(open(sys.argv[2])), sys.argv[3]
p = subprocess.Popen(ssh + ["/run/current-system/sw/bin/kun-deployment-target"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
p.stdin.write(json.dumps({"operation": "update", "manifest": manifest}) + "\n"); p.stdin.flush()
for line in p.stdout:
    event = json.loads(line)
    if event["event"] == stop:
        os._exit(42)
    p.stdin.write(json.dumps({"action": event["event"], "operationId": event["operationId"]}) + "\n"); p.stdin.flush()
raise RuntimeError("target never reached the requested fault point")
'''
    status, _ = controller.execute(shlex.join([python, "-c", script, json.dumps(ssh), "/root/release space/new/manifest.json", stop_at]), timeout=300)
    assert status == 42, status

for phase in ("isolated", "switched"):
    with subtest("G5 controller loss at " + phase + " persists isolation across reboot and requires explicit recovery"):
        interrupted_switch(phase)
        assert http("/") == "503"
        assert http("/status.json") == "200"
        pending = target_state()
        reject(operation("update", "new"), "unfinished operation requires rollback --recover")
        assert target_state() == pending
        target.crash()
        target.start(allow_reboot=True)
        controller.wait_until_succeeds(shlex.join([curl, "--max-time", "10", "--fail", "--silent", "http://192.0.2.10/status.json"]), timeout=180)
        assert http("/") == "503"
        controller.succeed(operation("rollback", "old") + " --recover", timeout=900)
        assert http("/status.json") == "200"
        assert http("/missing-lifecycle") == "404"
        assert_rows()

with subtest("G5 incompatible supplied release is rejected before isolation"):
    controller.succeed("cp '/root/release space/new/manifest.json' /root/new-manifest.json")
    controller.succeed(shlex.join([python, "-c", "import pathlib,json; p=pathlib.Path('/root/release space/new/manifest.json'); m=json.loads(p.read_text()); m['compatibility']['schema']['sha256']='0'*64; p.write_text(json.dumps(m))"]))
    before_state = target_state()
    reject(operation("update", "new"), "release compatibility boundary changed")
    assert target_state() == before_state
    controller.succeed("cp /root/new-manifest.json '/root/release space/new/manifest.json'")
    assert http("/missing-lifecycle") == "404"
    assert remote("readlink -f /run/current-system").strip() == manifest["storeRoots"][0]

protocol_script = r'''
import json, pathlib, subprocess, sys, time
ssh = json.loads(sys.argv[1])
manifest = json.load(open('/root/release space/new/manifest.json'))
p = subprocess.Popen(ssh + ['/run/current-system/sw/bin/kun-deployment-target'], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
p.stdin.write(json.dumps({'operation': 'update', 'manifest': manifest}) + '\n'); p.stdin.flush()
for line in p.stdout:
    event = json.loads(line)
    name = event['event']
    if name == 'isolated':
        pathlib.Path('/root/held').touch()
        deadline = time.monotonic() + 300
        while not pathlib.Path('/root/release-held').exists():
            if time.monotonic() > deadline:
                raise RuntimeError('controller hold timed out')
            time.sleep(0.2)
    if name == 'complete':
        p.stdin.close()
        assert p.wait(timeout=30) == 0
        sys.exit(0)
    p.stdin.write(json.dumps({'action': name, 'operationId': event['operationId']}) + '\n'); p.stdin.flush()
raise RuntimeError('target operation did not complete')
'''

with subtest("G5 concurrent modifier is rejected while the target lock is held"):
    command = shlex.join([python, "-c", protocol_script, json.dumps(ssh)])
    controller.succeed("(hold_status=0; " + command + " || hold_status=$?; printf '%s\\n' \"$hold_status\" > /root/hold.exit) < /dev/null > /root/hold.log 2>&1 &")
    controller.wait_until_succeeds("test -e /root/held", timeout=180)
    held = target_state()
    reject(operation("update", "new"), "unfinished operation requires rollback --recover")
    assert target_state() == held
    assert http("/") == "503"
    controller.succeed("touch /root/release-held")
    controller.wait_until_succeeds("test -e /root/hold.exit", timeout=300)
    assert controller.succeed("cat /root/hold.exit").strip() == "0"
    controller.succeed(operation("rollback", "old"), timeout=900)

with subtest("G5 deterministic activation failure restores runtime and boot profile with a live controller"):
    failure = "/run/systemd/system/kun.service.d/lifecycle-failure.conf"
    drop_in = "[Service]\nExecStartPre=/run/current-system/sw/bin/test ! /etc/systemd/system/kun.service -ef " + updated["storeRoots"][0] + "/etc/systemd/system/kun.service\n"
    remote(shlex.join(["test", "!", manifest["storeRoots"][0] + "/etc/systemd/system/kun.service", "-ef", updated["storeRoots"][0] + "/etc/systemd/system/kun.service"]))
    remote("mkdir -p /run/systemd/system/kun.service.d; " + shlex.join(["printf", "%s", drop_in]) + " > " + shlex.quote(failure) + "; systemctl daemon-reload")
    reject(operation("update", "new"), "requested operation failed; previous release was restored", timeout=600)
    remote(shlex.join(["rm", "--", failure]) + "; systemctl daemon-reload")
    remote(shlex.join(["test", "!", "-e", failure]))
    assert remote("readlink -f /run/current-system").strip() == manifest["storeRoots"][0]
    assert remote("readlink -f /nix/var/nix/profiles/system").strip() == manifest["storeRoots"][0]
    assert http("/missing-lifecycle") == "404"
    assert_rows()
    target.crash()
    target.start(allow_reboot=True)
    controller.wait_until_succeeds(shlex.join(ssh + ["true"]), timeout=180)
    controller.wait_until_succeeds(shlex.join([curl, "--max-time", "10", "--fail", "--silent", "http://192.0.2.10/status.json"]), timeout=180)
    state = target_state()
    assert state["installed"] == manifest
    assert state["currentSystem"] == state["profileSystem"] == manifest["storeRoots"][0]
    wait_for_readiness()
    assert http("/missing-lifecycle") == "404"
    assert_rows()

with subtest("G5 explicit recovery rejects a nonmatching old bundle without switching"):
    interrupted_switch("isolated")
    pending = target_state()
    reject(operation("rollback", "missing-old-bundle") + " --recover", "bundle root is not a safe directory", timeout=30)
    assert target_state() == pending
    reject(operation("rollback", "new") + " --recover", "recovery bundle does not match the unfinished operation")
    assert target_state() == pending
    assert http("/") == "503"
    assert remote("readlink -f /run/current-system").strip() == manifest["storeRoots"][0]
    controller.succeed(operation("rollback", "old") + " --recover", timeout=900)
    assert_rows()

(runtime / "lifecycle-result.json").write_text(json.dumps({
    "result": "PASS", "oldSystem": manifest["storeRoots"][0], "newSystem": updated["storeRoots"][0],
    "oldCommit": manifest["software"]["commit"], "newCommit": updated["software"]["commit"],
    "oldSHA256": (runtime / "delivery/old.sha256").read_text().strip(),
    "newSHA256": (runtime / "delivery/new.sha256").read_text().strip(),
}, sort_keys=True, indent=2) + "\n")
