import json
import shlex
import tarfile
import urllib.parse

assert runtime.is_absolute() and runtime.is_dir()
assert (runtime.stat().st_mode & 0o077) == 0
controller.start()
controller.wait_for_unit("multi-user.target")
controller.succeed('test -z "$(ip route show default)"')
controller.succeed('! findmnt -rn -t 9p')
controller.succeed('test -z "$(find /nix/store -maxdepth 1 -name \"*kun*\")"')

with subtest("G5 final archives import on an offline controller"):
    controller.wait_for_unit("mnt-delivery.mount")
    controller.wait_for_unit("growpart.service")
    controller.wait_for_unit("systemd-growfs-root.service")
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
    controller.succeed("mkdir -m 0700 -p '/root/release space' /root/kun-ssh")
    for name in ("old.tar.gz", "old.sha256", "deployment-bootstrap", "cache.pub", "admin", "known_hosts"):
        controller.succeed(shlex.join(["cp", "/mnt/delivery/" + name, "/root/release space/" + name]))
    controller.succeed("chmod 0600 '/root/release space/admin'")
    controller.succeed("ln -s '/root/release space/admin' /root/kun-ssh/identity")
    controller.succeed("ln -s '/root/release space/known_hosts' /root/kun-ssh/known_hosts")
    controller.succeed("cd /; bash '/root/release space/deployment-bootstrap' '/root/release space/old.tar.gz' '/root/release space/old.sha256' '/root/release space/cache.pub'", timeout=900)
    controller.succeed("cd '/root/release space'; tar -xzf old.tar.gz; mv kun-release old")
    old = json.loads(controller.succeed("cat '/root/release space/old/manifest.json'"))
    assert old["schemaVersion"] == 2 and old["topology"] == "small-1"
    assert old["software"]["commit"] != ""

ssh_options = ["-F", "/dev/null", "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes",
               "-o", "StrictHostKeyChecking=yes", "-o", "GlobalKnownHostsFile=/dev/null",
               "-o", "UpdateHostKeys=no", "-o", "UserKnownHostsFile=/root/kun-ssh/known_hosts",
               "-o", "ConnectTimeout=5", "-i", "/root/kun-ssh/identity"]
ssh = ["ssh", *ssh_options, "root@192.0.2.10"]
assert not any(any(char.isspace() for char in arg) for arg in ssh_options)
target.start(allow_reboot=True)
controller.wait_until_succeeds(shlex.join(ssh + ["true"]), timeout=180)


def remote(command: str, *, timeout: int = 60) -> str:
    assert controller.shell is not None
    previous = controller.shell.gettimeout()
    controller.shell.settimeout(timeout + 5)
    try:
        return controller.succeed(shlex.join(ssh + [command]) + " < /dev/null", timeout=timeout)
    finally:
        controller.shell.settimeout(previous)


def reject(command: str, *, expected_code: int = 1) -> None:
    code, output = controller.execute(command + " < /dev/null 2>&1", timeout=120)
    print(f"Rejected command exit={code}: {output[-2048:]}")
    assert code == expected_code, (code, output)


def preflight(manifest: dict) -> str:
    disk = manifest["disk"]
    identity = shlex.quote(manifest["node"]["targetIdentity"])
    path = shlex.quote(disk["stablePath"])
    serial = shlex.quote(disk["serial"])
    size = disk["minimumBytes"]
    return ("set -eu; "
            f"test \"$(cat /etc/kun-deployment-target)\" = {identity}; "
            "test ! -e /etc/kun-deployment/site.json; "
            f"test -b {path}; "
            f"test \"$(udevadm info --query=property --property=ID_SERIAL --value {path})\" = {serial}; "
            f"test \"$(blockdev --getsize64 {path})\" -ge {size}; "
            f"test \"$(lsblk -nrpo NAME {path} | wc -l)\" -eq 1; "
            f"test -z \"$(wipefs -n {path})\"")


def http(path: str, *, body: str | None = None, on_target: bool = False) -> str:
    argv = ["/run/current-system/sw/bin/curl" if on_target else curl,
            "--max-time", "10", "--silent", "--show-error", "--write-out", "\n%{http_code}"]
    if body is not None:
        argv += ["--request", "POST", "--header", "Content-Type: application/json", "--data-raw", body]
    command = shlex.join(argv + ["http://192.0.2.10" + path])
    output = remote(command) if on_target else controller.succeed(command)
    response, _, status = output.rpartition("\n")
    print(f"HTTP {path}: status={status.strip()} body={response[:2048]!r}")
    return status.strip()


def wait_for_readiness() -> None:
    probe = shlex.join([curl, "--max-time", "5", "--silent", "--show-error", "--output", "/dev/null",
                       "--write-out", "%{http_code}", "http://127.0.0.1:10584/health/ready"])
    controller.wait_until_succeeds(shlex.join(ssh + ['test "$(' + probe + ')" = 200']), timeout=180)


def assert_rows(names: tuple[str, ...]) -> None:
    query = " ".join(f"RETURN array::len((SELECT * FROM `store-lifecycle-{name}`));" for name in names)
    result = json.loads(remote(shlex.join([curl, "--max-time", "10", "--fail", "--silent", "--show-error",
                                          "--header", "Surreal-NS: kun", "--header", "Surreal-DB: kun",
                                          "--header", "Accept: application/json", "--data-raw", query,
                                          "http://127.0.0.1:8000/sql"])))
    assert len(result) == len(names) and all(item["status"] == "OK" and item["result"] == 1 for item in result), result


with subtest("G5 strict SSH and pre-install identity, disk, and blank-state guards"):
    before = remote("head -c 1048576 /dev/disk/by-id/virtio-kun-small-1 | sha256sum")
    for section, field, value in (("node", "targetIdentity", "wrong"),
                                  ("disk", "serial", "wrong"),
                                  ("disk", "minimumBytes", 2**60),
                                  ("disk", "stablePath", "/dev/disk/by-id/wrong")):
        changed = json.loads(json.dumps(old))
        changed[section][field] = value
        reject(shlex.join(ssh + [preflight(changed)]))
        assert remote("head -c 1048576 /dev/disk/by-id/virtio-kun-small-1 | sha256sum") == before
    controller.succeed("cp '/root/release space/known_hosts' /root/good_known_hosts")
    controller.succeed("printf '192.0.2.10 ' > '/root/release space/known_hosts'; cat /mnt/delivery/admin.pub >> '/root/release space/known_hosts'")
    reject(shlex.join(ssh + ["true"]), expected_code=255)
    controller.succeed("cp /root/good_known_hosts '/root/release space/known_hosts'")
    remote(preflight(old))
    assert remote("head -c 1048576 /dev/disk/by-id/virtio-kun-small-1 | sha256sum") == before

with subtest("G5 patched installer performs native first install from the final package"):
    installer = old["artifacts"]["installer"]["storePath"] + "/bin/nixos-anywhere"
    roots = old["storeRoots"]
    install = [installer, "--store-paths", roots[1], roots[0], "--kexec", "/root/release space/old/kexec.tar.gz",
               "--build-on", "local", "--no-substitute-on-destination", "--copy-host-keys",
               "-i", "/root/kun-ssh/identity", "--ssh-port", "22"]
    for option in ("UserKnownHostsFile=/root/kun-ssh/known_hosts", "GlobalKnownHostsFile=/dev/null",
                   "StrictHostKeyChecking=yes", "UpdateHostKeys=no", "BatchMode=yes"):
        install += ["--ssh-option", option]
    install.append("root@192.0.2.10")
    controller.succeed(shlex.join(["env", "TMPDIR=/root/kun-ssh", *install]) + " < /dev/null", timeout=1200)
    target.crash()
    (runtime / "installed-boot").touch()
    target.start(allow_reboot=True)
    controller.wait_until_succeeds(shlex.join(ssh + ["true"]), timeout=180)
    assert remote("cat /etc/kun-deployment-target").strip() == old["node"]["targetIdentity"]
    assert json.loads(remote("cat /etc/kun-deployment/release.json"))["software"]["commit"] == old["software"]["commit"]
    assert remote("readlink -f /run/current-system").strip() == roots[0]
    assert remote("readlink -f /nix/var/nix/profiles/system").strip() == roots[0]
    remote("test ! -e /run/current-system/sw/bin/kun-deployment-target")
    wait_for_readiness()
    assert http("/store/lifecycle-old", body=request_body) == "200"
    assert_rows(("old",))

with subtest("G5 new signed package and compatible native switch preserve data"):
    controller.succeed("cp /mnt/delivery/new.tar.gz '/root/release space/'; cp /mnt/delivery/new.sha256 '/root/release space/'")
    controller.succeed("cd /; bash '/root/release space/deployment-bootstrap' '/root/release space/new.tar.gz' '/root/release space/new.sha256' '/root/release space/cache.pub'", timeout=900)
    controller.succeed("cd '/root/release space'; tar -xzf new.tar.gz; mv kun-release new")
    new = json.loads(controller.succeed("cat '/root/release space/new/manifest.json'"))
    assert new["schemaVersion"] == 2 and new["topology"] == "small-1"
    assert old["compatibility"] == new["compatibility"]
    assert old["software"]["commit"] != new["software"]["commit"]
    assert old["software"]["packages"]["kun"]["storePath"] != new["software"]["packages"]["kun"]["storePath"]


def assert_isolated() -> None:
    code, _ = controller.execute(shlex.join([curl, "--max-time", "5", "http://192.0.2.10/status.json"]))
    assert code != 0


def isolate() -> None:
    controller.succeed("iptables -I OUTPUT -d 192.0.2.10 -p tcp --dport 80 -j REJECT")
    assert_isolated()


def release_isolation() -> None:
    controller.succeed("iptables -D OUTPUT -d 192.0.2.10 -p tcp --dport 80 -j REJECT")


def copy_system(manifest: dict) -> None:
    key = manifest["trustedCachePublicKey"]
    query = urllib.parse.urlencode({"remote-store": "local",
        "remote-program": "nix-daemon --option require-sigs true --option trusted-public-keys " + key},
        quote_via=urllib.parse.quote)
    uri = "ssh-ng://root@192.0.2.10?" + query
    controller.succeed(shlex.join(["env", "NIX_SSHOPTS=" + " ".join(ssh_options), "nix", "copy", "--to", uri,
                                    manifest["storeRoots"][0]]), timeout=900)
    remote(shlex.join(["test", "-x", manifest["storeRoots"][0] + "/bin/switch-to-configuration"]))


def switch_system(manifest: dict) -> None:
    system = manifest["storeRoots"][0]
    remote("set -eu; " + shlex.join(["nix-env", "-p", "/nix/var/nix/profiles/system", "--set", system]) + "; "
           + shlex.join([system + "/bin/switch-to-configuration", "switch"]), timeout=600)
    assert_system(manifest)


def assert_system(manifest: dict) -> None:
    system = manifest["storeRoots"][0]
    assert remote("readlink -f /nix/var/nix/profiles/system").strip() == system
    assert remote("readlink -f /run/current-system").strip() == system
    expected = controller.succeed(shlex.join(["cat", system + "/etc/kun-deployment/release.json"]))
    assert expected.strip()
    assert remote("cat /etc/kun-deployment/release.json") == expected
    wait_for_readiness()
    assert remote("systemctl is-active kun.service kun-surrealdb.service kun-status.service nginx.service").splitlines() == ["active"] * 4
    assert http("/status.json", on_target=True) == "200"

with subtest("G5 compatible update and rollback use verified Nix closures and generations"):
    isolate()
    copy_system(new)
    switch_system(new)
    assert_rows(("old",))
    assert http("/store/lifecycle-new", body=request_body, on_target=True) == "200"
    assert_rows(("old", "new"))
    boot_id = remote("cat /proc/sys/kernel/random/boot_id").strip()
    assert boot_id
    target.crash()
    target.start(allow_reboot=True)
    controller.wait_until_succeeds(shlex.join(ssh + ["true"]), timeout=180)
    assert remote("cat /proc/sys/kernel/random/boot_id").strip() not in ("", boot_id)
    assert_system(new)
    assert http("/store/lifecycle-new-boot", body=request_body, on_target=True) == "200"
    assert_rows(("old", "new", "new-boot"))
    assert_isolated()
    print("G5 PASS: isolated new-version boot, system/profile, full release metadata, business request, and retained writes")
    release_isolation()
    isolate()
    copy_system(old)
    switch_system(old)
    assert http("/store/lifecycle-rollback", body=request_body, on_target=True) == "200"
    assert_rows(("old", "new", "new-boot", "rollback"))
    assert_isolated()
    print("G5 PASS: isolated rollback services, full release metadata, business request, and retained update writes")
    release_isolation()
    target.crash()
    target.start(allow_reboot=True)
    controller.wait_until_succeeds(shlex.join(ssh + ["true"]), timeout=180)
    assert_system(old)
    assert_rows(("old", "new", "new-boot", "rollback"))
    print("G5 PASS: rollback boot preserves writes from the update and both booted versions")

with subtest("G5 lost control connection leaves business isolation in place"):
    isolate()
    reject(shlex.join(ssh + ["kill -9 $$"]), expected_code=255)
    assert_isolated()
    assert remote("readlink -f /run/current-system").strip() == old["storeRoots"][0]
    assert remote("readlink -f /nix/var/nix/profiles/system").strip() == old["storeRoots"][0]
    release_isolation()
    assert http("/missing-lifecycle") == "404"
    assert_rows(("old", "new"))

(runtime / "lifecycle-result.json").write_text(json.dumps({
    "result": "PASS", "oldSystem": old["storeRoots"][0], "newSystem": new["storeRoots"][0],
    "oldCommit": old["software"]["commit"], "newCommit": new["software"]["commit"],
    "oldSHA256": (runtime / "delivery/old.sha256").read_text().strip(),
    "newSHA256": (runtime / "delivery/new.sha256").read_text().strip(),
}, sort_keys=True, indent=2) + "\n")
