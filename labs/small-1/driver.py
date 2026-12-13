import json
import os
import pathlib as p
import re
import secrets
import shlex
import socket
import subprocess as sub
import time

if not __debug__:
    raise RuntimeError("the KUN lab requires Python assertions")

os.umask(0o077)
serial_stdout_off()
base = p.Path(os.environ["KUN_LAB_RESULTS"]).resolve()
run = base / ("small1-disk-" + secrets.token_hex(4))
run.mkdir()
print("RUN", run, flush=True)
q = os.environ["KUN_LAB_QEMU"]+"/"
sshpass = os.environ["KUN_LAB_SSHPASS"]
installer = os.environ["KUN_LAB_INSTALLER"]
openssl = os.environ["KUN_LAB_OPENSSL"]
arch = os.environ["KUN_LAB_BSDTAR"]

def run_cmd(argv, **kw):
    return sub.run([str(x) for x in argv], text=True, capture_output=True, **kw)

def need(r):
    if r.returncode:
        raise RuntimeError(f"command rc={r.returncode}: {r.stdout[-1300:]} {r.stderr[-1800:]}")
    return r.stdout

def until(f, seconds=60):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        r = f()
        if r:
            return r
        time.sleep(.6)
    raise RuntimeError("timed out: " + f.__name__)

bundle = p.Path(os.environ["KUN_LAB_BUNDLE"]).resolve()
targets = (bundle / "roots").read_text().split()
assert targets == p.Path(os.environ["KUN_LAB_ROOTS"]).read_text().split()
assert len(targets) == 2 and len(set(targets)) == 2
pub = p.Path(os.environ["KUN_LAB_PUBLIC_KEY"]).read_text().strip()
cache = f"file://{bundle}/cache"
diskplan = next(x for x in targets if x.endswith("-disko"))
iso_store = p.Path(os.environ["KUN_LAB_ISO"])
iso = next((iso_store / "iso").glob("*.iso"))
ents = need(run_cmd([arch, "-tf", iso])).splitlines()

def extract(name):
    part = next(c for c in ents if c.endswith("/" + name))
    dest = run / name
    with dest.open("wb") as out:
        sub.run([arch, "-xOf", str(iso), part], stdout=out, check=True)
    return dest

kernel, initrd = extract("bzImage"), extract("initrd")
cfg = extract("isolinux.cfg" if any(x.endswith("/isolinux.cfg") for x in ents) else "grub.cfg").read_text()
init = re.search(r"init=(/nix/store/[^\s'\"]+/init)", cfg).group(1)
print("INSTALL MEDIA", iso, flush=True)

def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]

def fingerprint(path):
    return need(run_cmd(["ssh-keygen", "-lf", path])).split()[1]

def ssh_options(k):
    return ["StrictHostKeyChecking=yes", "GlobalKnownHostsFile=/dev/null", f"UserKnownHostsFile={k}", "IdentityAgent=none"]

def passwd_ssh(who, password, known, pt, cmd, timeout=55):
    argv = [sshpass, "-e", "ssh", "-F", "/dev/null", "-o", "PreferredAuthentications=password",
            "-o", "PubkeyAuthentication=no", "-o", "NumberOfPasswordPrompts=1", "-o", "ConnectTimeout=4",
            *sum((["-o", op] for op in ssh_options(known)), []), "-p", pt, who+"@127.0.0.1", cmd]
    try:
        return run_cmd(argv, timeout=timeout, env=dict(os.environ, SSHPASS=password))
    except sub.TimeoutExpired:
        return sub.CompletedProcess(argv, 124, "", "controller SSH timed out")

class Node:
    disk_script, signed_cache, trusted_key = diskplan, cache, pub

    def __init__(self, index, target):
        self.index = index
        self.ip = "192.168.91.1"
        self.hostname = "small-1-1"
        assert self.hostname in target
        self.target = target
        self.dir = run / str(index)
        self.dir.mkdir()
        self.disk = self.dir / "target.qcow2"
        need(run_cmd([q+"qemu-img", "create", "-f", "qcow2", self.disk, "16G"]))
        self.live_pw = secrets.token_hex(12)
        self.installed_pw = secrets.token_hex(12)
        self.installed_fp = None
        extra = self.dir / "extra/etc/kun-deployment"
        extra.mkdir(parents=True)
        extra.chmod(0o700)
        (extra / "root.hash").write_text(need(run_cmd([openssl, "passwd", "-6", "-stdin"], input=self.installed_pw+"\n")))
        import shutil
        self.vars = self.dir / "vars.fd"
        self.firmware = p.Path(os.environ["KUN_OVMF"])
        shutil.copyfile(self.firmware / "OVMF_VARS.fd", self.vars)
        self.vm = None
        self.generation = 0

    def start_qemu(self, live):
        self.generation += 1
        pt = port()
        args = [q+"qemu-system-x86_64", "-enable-kvm", "-m", "4096", "-smp", "4", "-display", "none",
                "-machine", "q35",
                "-drive", f"if=pflash,format=raw,readonly=on,file={self.firmware / 'OVMF_CODE.fd'}",
                "-drive", f"if=pflash,format=raw,file={self.vars}",
                "-drive", f"file={self.disk},format=qcow2,if=none,id=target",
                "-device", "virtio-blk-pci,drive=target,serial=kun-small1",
                "-netdev", f"user,id=mgmt,restrict=on,hostfwd=tcp:127.0.0.1:{pt}-:22",
                "-device", f"virtio-net-pci,netdev=mgmt,mac=52:54:00:01:00:{self.index:02x}"]
        if live:
            args += ["-cdrom", str(iso), "-kernel", str(kernel), "-initrd", str(initrd),
                     "-append", f"init={init} boot.shell_on_fail console=ttyS0"]
        else:
            args += ["-netdev", "vde,id=lan,sock=" + os.environ["QEMU_VDE_SOCKET_1"],
                     "-device", f"virtio-net-pci,netdev=lan,mac=52:54:00:02:00:{self.index:02x}"]
            assert all(not x.startswith(("-fsdev","-virtfs")) for x in args)
            assert not any(x in args for x in ["-cdrom", "-kernel", "-initrd"])
        # create_machine appends the upstream QMP, monitor and console options.
        # exec keeps its process handle on QEMU itself, not an intermediate shell.
        self.vm = create_machine("exec " + shlex.join(map(str, args)), name=f"n{self.index}-{self.generation}")
        self.port = pt
        self.vm.start()
        return self.vm

    def scan(self, expected=None):
        def scan_key():
            return run_cmd(["ssh-keyscan", "-T", "2", "-t", "ed25519", "-p", self.port, "127.0.0.1"]).stdout.strip()
        raw = until(scan_key, 40)
        dest = self.dir / f"known-{self.generation}"
        dest.write_text(raw + "\n")
        f = fingerprint(dest)
        if expected is not None:
            assert f == expected, f"{self.hostname} SSH host pin mismatch"
        return dest, f

    def install(self):
        vm = self.start_qemu(True)

        def installer_prompt():
            if "nixos@" in vm.get_console_log():
                return True
            vm.send_console("\n")
            return False

        until(installer_prompt, 120)
        vm.send_console("stty -echo && printf 'KUN_%s\\n' CONSOLE_READY\n")
        until(lambda: "KUN_CONSOLE_READY" in vm.get_console_log(), 20)
        vm.send_console(f"printf 'nixos:%s\\n' '{self.live_pw}' | sudo chpasswd; "
                        "sudo systemctl start sshd; sudo ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub\n")
        def console_pin():
            return re.search(r"SHA256:[A-Za-z0-9+/]{43}", vm.get_console_log())
        self.live_fp = until(console_pin, 90).group()
        known, _ = self.scan(self.live_fp)
        assert "installer" in need(passwd_ssh("nixos",self.live_pw,known,self.port,"cat /etc/os-release"))
        args = [installer, "--env-password", "--build-on", "local", "--no-substitute-on-destination",
                "--option", "substitute", "false", "--option", "trusted-public-keys", self.trusted_key,
                "--from", self.signed_cache, "--store-paths", self.disk_script, self.target, "--extra-files", self.dir/"extra",
                "-p", self.port, *sum((["--ssh-option", op] for op in ssh_options(known)), []), "nixos@127.0.0.1"]
        # Prefix with a distinct TMPDIR/HOME. No inherited SSH agent; password via environment only.
        result = run_cmd(args, timeout=330, env=dict(os.environ, SSHPASS=self.live_pw, HOME=str(self.dir), TMPDIR=str(self.dir)))
        (self.dir/f"install-{self.generation}.log").write_text(result.stdout+result.stderr)
        need(result)
        assert "### Uploading the system closure ###" in result.stdout and "### Rebooting ###" in result.stdout
        assert not re.search(r"### .*kexec", result.stdout, re.I)
        self.crash()
        print(f"PASS {self.hostname}: stock LiveCD, console-verified SSH pin, signed local source, install exit 0", flush=True)

    def boot(self):
        self.start_qemu(False)
        self.known, fp = self.scan(self.installed_fp)
        assert fp != self.live_fp
        self.installed_fp = fp
        expected = shlex.quote(self.target)
        self.succeed(
            f"set -e; test \"$(hostname)\" = {shlex.quote(self.hostname)}; "
            f"test \"$(readlink -f /run/current-system)\" = {expected}; "
            "test \"$(findmnt -n -o FSTYPE /)\" = ext4; "
            "test \"$(findmnt -n -o SOURCE /)\" = /dev/vda2; "
            "test -z \"$(findmnt -n -t 9p,virtiofs)\"; "
            "test ! -s /root/.ssh/authorized_keys; "
            "test \"$(stat -c %a /etc/kun-deployment/root.hash)\" = 600; "
            "test \"$(findmnt -n -o MAJ:MIN -T /nix/store)\" = \"$(findmnt -n -o MAJ:MIN /)\"; "
            f"ip -4 addr show dev eth1 | grep -q '{self.ip}/24'; "
            "echo booted-exact-closure",
            required="booted-exact-closure")
        assert passwd_ssh("root",self.live_pw,self.known,self.port,"true",8).returncode != 0
        assert passwd_ssh("nixos",self.live_pw,self.known,self.port,"true",8).returncode != 0
        print(f"PASS {self.hostname}: booted signed target from local ext4, no ISO/store mount; live credentials rejected", flush=True)

    def execute(self, command, timeout=55):
        assert self.vm and self.vm.process and self.vm.process.poll() is None, f"{self.hostname} not running"
        r=passwd_ssh("root",self.installed_pw,self.known,self.port,command,timeout)
        return r.returncode, r.stdout + r.stderr

    def succeed(self, command, required=None):
        ret, data = self.execute("set -e; "+command)
        if ret or (required is not None and required not in data):
            raise RuntimeError(f"{self.hostname} rc={ret}, command={command!r}, details={data[-2000:]}")
        return data

    def wait_until_succeeds(self, command, timeout=60):
        def ok():
            status, data = self.execute(command, timeout=min(12, timeout))
            return (data or "ok") if status==0 else None
        ok.__name__ = f"{self.hostname} success {command}"
        return until(ok, timeout)

    def wait_until_fails(self, command, timeout=60):
        def failed():
            status, _ = self.execute(command, timeout=min(12,timeout))
            return status not in (0, 255, 124)
        failed.__name__ = f"{self.hostname} failure {command}"
        return until(failed, timeout)

    def wait_for_unit(self, unit):
        return self.wait_until_succeeds("systemctl --quiet is-active "+shlex.quote(unit), 60)

    def crash(self):
        vm = self.vm
        if vm is None or vm.process is None:
            return
        # The upstream crash() uses QEMU monitor quit. Keep SIGKILL here so the
        # failure does not acquire a QEMU shutdown/flush step.
        if vm.process.poll() is None:
            vm.process.kill()
        vm.process.wait(timeout=10)
        vm.wait_for_shutdown()
        if vm.serial_thread is not None:
            vm.serial_thread.join(timeout=5)
        for channel in (vm.shell, vm.monitor, vm.qmp_client):
            if channel is not None:
                channel.close()
        (self.dir / f"console-{self.generation}.log").write_text(vm.get_console_log())
        self.vm = None

peer_dir = p.Path(os.environ["KUN_PEER_HANDOFF"])
peer_pub = (peer_dir / "trust.pub").read_text().strip()
peer_cache = f"file://{peer_dir}/bundle/cache"
peer_roots = (peer_dir / "expected-roots").read_text().split()
assert peer_roots == (peer_dir / "bundle/roots").read_text().split()
peer_diskplan = next(x for x in peer_roots if x.endswith("-disko"))
ims_target = next(x for x in peer_roots if "nixos-system-kun-lab-ims-" in x)

class Peer(Node):
    disk_script, signed_cache, trusted_key = peer_diskplan, peer_cache, peer_pub

    def __init__(self, index, target):
        self.index = index
        self.ip = f"192.168.90.{index}"
        self.hostname = "kun-lab-ims" if index == 10 else f"kun-lab-node{index}"
        assert self.hostname in target
        self.target = target
        self.dir = run / str(index)
        self.dir.mkdir()
        self.disk = self.dir / "target.qcow2"
        need(run_cmd([q+"qemu-img", "create", "-f", "qcow2", self.disk, "16G"]))
        self.live_pw = secrets.token_hex(12)
        self.installed_pw = secrets.token_hex(12)
        self.installed_fp = None
        extra = self.dir / "extra/etc/kun-lab"
        extra.mkdir(parents=True)
        extra.chmod(0o700)
        (extra / "root.hash").write_text(need(run_cmd([openssl, "passwd", "-6", "-stdin"], input=self.installed_pw+"\n")))
        self.vm = None
        self.generation = 0

    def start_qemu(self, live):
        self.generation += 1
        pt = port()
        args = [q+"qemu-system-x86_64", "-enable-kvm", "-m", "6144", "-smp", "4", "-display", "none",
                "-drive", f"file={self.disk},format=qcow2,if=virtio",
                "-netdev", f"user,id=mgmt,restrict=on,hostfwd=tcp:127.0.0.1:{pt}-:22",
                "-device", f"virtio-net-pci,netdev=mgmt,mac=52:54:00:01:00:{self.index:02x}"]
        if live:
            args += ["-cdrom", str(iso), "-kernel", str(kernel), "-initrd", str(initrd),
                     "-append", f"init={init} boot.shell_on_fail console=ttyS0"]
        else:
            args += ["-netdev", "vde,id=lan,sock=" + os.environ["QEMU_VDE_SOCKET_1"],
                     "-device", f"virtio-net-pci,netdev=lan,mac=52:54:00:02:00:{self.index:02x}"]
            assert all(not x.startswith(("-fsdev","-virtfs")) for x in args)
            assert not any(x in args for x in ["-cdrom", "-kernel", "-initrd"])
        # create_machine appends the upstream QMP, monitor and console options.
        # exec keeps its process handle on QEMU itself, not an intermediate shell.
        self.vm = create_machine("exec " + shlex.join(map(str, args)), name=f"n{self.index}-{self.generation}")
        self.port = pt
        self.vm.start()
        return self.vm

    def boot(self):
        self.start_qemu(False)
        self.known, fp = self.scan(self.installed_fp)
        assert fp != self.live_fp
        self.installed_fp = fp
        expected = shlex.quote(self.target)
        self.succeed(
            f"set -e; test \"$(hostname)\" = {shlex.quote(self.hostname)}; "
            f"test \"$(readlink -f /run/current-system)\" = {expected}; "
            "test \"$(findmnt -n -o FSTYPE /)\" = ext4; "
            "test \"$(findmnt -n -o SOURCE /)\" = /dev/vda2; "
            "test -z \"$(findmnt -n -t 9p,virtiofs)\"; "
            "test ! -s /root/.ssh/authorized_keys; "
            "test \"$(stat -c %a /etc/kun-lab/root.hash)\" = 600; "
            "test -x /run/current-system/sw/bin/ikun; "
            "test \"$(findmnt -n -o MAJ:MIN -T /nix/store)\" = \"$(findmnt -n -o MAJ:MIN /)\"; "
            f"ip -4 addr show dev eth1 | grep -q '{self.ip}/24'; "
            "echo booted-exact-closure",
            required="booted-exact-closure")
        assert passwd_ssh("root",self.live_pw,self.known,self.port,"true",8).returncode != 0
        assert passwd_ssh("nixos",self.live_pw,self.known,self.port,"true",8).returncode != 0
        print(f"PASS {self.hostname}: booted signed target from local ext4, no ISO/store mount; live credentials rejected", flush=True)


node = Node(1, next(x for x in targets if "nixos-system-small-1-1-" in x))
ims = Peer(10, ims_target)
try:
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda n: n.install(), (node, ims)))
        list(pool.map(lambda n: n.boot(), (node, ims)))
    node.wait_for_unit("kun.service")
    node.wait_until_succeeds("test \"$(" + shlex.quote(os.environ["KUN_LAB_CURL"]) + " -fsS -m 2 http://192.168.91.1:10584/health/ready)\" = ready", 75)
    node.succeed("test \"$(findmnt -n -o FSTYPE /boot)\" = vfat; test \"$(cat /sys/class/block/vda/serial)\" = kun-small1; test -d /sys/firmware/efi")
    node.succeed("ss -Hln 'sport = :8000' | grep -qw '127.0.0.1:8000'")
    print("PASS: deployed Small-1 booted UEFI/ext4 without ISO and served KUN with signed OST on loopback SurrealKV", flush=True)
    ims.succeed("ip addr add 192.168.91.10/24 dev eth1")
    api = "http://192.168.91.1:10584"
    ims.succeed("test \"$(curl -fsS -m 3 " + api + "/health/ready)\" = ready")
    for path in ("health", "sql"):
        status, result = ims.execute("curl -sS --noproxy '*' --connect-timeout 2 -m 3 -o /dev/null -w 'http=%{http_code}\\n' http://192.168.91.1:8000/" + path, 8)
        assert status in (7, 28) and "http=000" in result, (status, result)
    print("PASS: independent IMS guest reached KUN but could not reach SurrealDB over the LAN", flush=True)

    def iku(*args):
        return "timeout 30s ikun " + shlex.join(args)
    ims.succeed(iku("fabricate", "--directory", "/tmp/small1-curves", "--n-battery", "6"))
    def bat(i, predict=False):
        row = {"barcode": "test-predict" if predict else f"test-ref-{i}",
               "formation_path": f"/tmp/small1-curves/formation_{i}.csv"}
        if not predict:
            row["grading_path"] = f"/tmp/small1-curves/grading_{i}.csv"
        return ["--battery", json.dumps(row)]
    def predict():
        out = json.loads(ims.succeed(iku("predict", api, "small-proof", "42.5", *bat(5, True))))
        row = out[0] if isinstance(out, list) else out
        assert row["barcode"] == "test-predict" and row["capacity"] == 1444.0247 and row["ng_type"] is None, row
        return out
    ims.succeed(iku("store", api, "small-proof", *(piece for i in range(4) for piece in bat(i))))
    result = predict()
    node.succeed("systemctl poweroff --no-block")
    node.vm.wait_for_shutdown()
    node.crash()
    node.boot()
    node.wait_for_unit("kun.service")
    ims.wait_until_succeeds("test \"$(curl -fsS -m 3 " + api + "/health/ready)\" = ready", 70)
    assert predict() == result
    forward = p.Path(os.environ["KUN_UPGRADE_HANDOFF"]).resolve()
    upgrade = (forward / "upgrade-roots").read_text().split()
    assert upgrade == (forward / "upgrade-bundle/roots").read_text().split()
    version_a = node.target
    version_b = next(x for x in upgrade if "nixos-system-small-1-1-" in x)
    assert version_a != version_b and diskplan in upgrade
    stage = node.succeed("mktemp -d /var/tmp/kun-lab-update.XXXXXXXX").strip()
    assert re.fullmatch(r"/var/tmp/kun-lab-update\.[A-Za-z0-9]+", stage), stage
    ssh = [sshpass, "-e", "ssh", "-F", "/dev/null", "-o", "PreferredAuthentications=password",
           "-o", "PubkeyAuthentication=no", "-o", "NumberOfPasswordPrompts=1", "-o", "ConnectTimeout=4",
           *sum((["-o", opt] for opt in ssh_options(node.known)), []), "-p", str(node.port), "root@127.0.0.1"]
    pack = sub.Popen(["tar", "-C", str(forward), "-cf", "-", "upgrade-bundle", "upgrade-trust.pub"],
                     stdout=sub.PIPE)
    try:
        got = sub.run(ssh + ["tar -xf - -C " + shlex.quote(stage)], stdin=pack.stdout,
                      capture_output=True, timeout=210, env=dict(os.environ, SSHPASS=node.installed_pw))
        pack.stdout.close()
        assert got.returncode == 0 and pack.wait(timeout=10) == 0, got.stderr
    finally:
        if pack.poll() is None:
            pack.kill()
            pack.wait()

    def activate(target):
        qtarget = shlex.quote(target)
        node.succeed("test $(findmnt -n -o SOURCE /) = /dev/vda2; "
                     "test $(cat /sys/class/block/vda/serial) = kun-small1; "
                     "nix-env --profile /nix/var/nix/profiles/system --set " + qtarget + "; "
                     + qtarget + "/bin/switch-to-configuration boot")
        node.succeed("systemctl poweroff --no-block")
        node.vm.wait_for_shutdown()
        node.crash()
        node.target = target
        node.boot()
        node.wait_for_unit("kun.service")
        ims.wait_until_succeeds("test \"$(curl -fsS -m 3 " + api + "/health/ready)\" = ready", 70)

    stage_q = shlex.quote(stage)
    target_upgrade_cache = "file://" + stage + "/upgrade-bundle/cache"
    key = shlex.quote((forward / "upgrade-trust.pub").read_text().strip())
    opts = ' --offline --option trusted-public-keys ' + key + ' --option extra-trusted-public-keys "" '
    cmd = "nix --extra-experimental-features nix-command store verify --store " + shlex.quote(target_upgrade_cache) + opts + " --recursive --sigs-needed 1 " + shlex.quote(version_b)
    status, response = node.execute(cmd, 240)
    assert status == 0, response[-4000:]
    node.succeed("cmp " + stage_q + "/upgrade-trust.pub " + stage_q + "/upgrade-bundle/signer.pub")
    cmd = "nix --extra-experimental-features nix-command copy --from " + shlex.quote(target_upgrade_cache) + opts + shlex.quote(version_b)
    status, response = node.execute(cmd, 240)
    assert status == 0, response[-4000:]
    node.succeed("rm -r -- " + stage_q)
    activate(version_b)
    node.succeed("grep -Fxq upgrade-b /etc/kun-small-1-lab-generation")
    assert predict() == result
    activate(version_a)
    node.succeed("test ! -e /etc/kun-small-1-lab-generation")
    assert predict() == result
    print("PASS: authenticated offline NixOS generation upgrade and rollback; local DB and prediction unchanged across actual boots", flush=True)

    # Preserve the baseline Remove checks before destructive synthetic reinstall.
    ims.succeed(iku("remove", api, "small-proof"))
    rc, report = ims.execute(iku("remove", api, "small-proof"))
    assert rc not in (0, 124, 255) and "batch_not_found" in report, (rc, report)
    print("PASS: signed OST from installed Small-1 served Store/Predict over LAN, cold reboot retained the result, and Remove semantics passed", flush=True)
    ims.succeed(iku("store", api, "small-proof", *(piece for i in range(4) for piece in bat(i))))
    assert predict() == result
    node.succeed("test $(findmnt -n -o SOURCE /) = /dev/vda2; test $(cat /sys/class/block/vda/serial) = kun-small1")
    node.succeed("systemctl poweroff --no-block")
    node.vm.wait_for_shutdown()
    node.crash()
    node.installed_fp = None  # Reinstall deliberately creates a new installed host key.
    need(run_cmd(["nix", "--extra-experimental-features", "nix-command", "store", "verify",
                  "--offline", "--recursive", "--sigs-needed", "1", "--store", node.signed_cache,
                  "--option", "trusted-public-keys", node.trusted_key, node.disk_script], timeout=90))
    node.install()
    node.boot()
    node.wait_for_unit("kun.service")
    ims.wait_until_succeeds("test \"$(curl -fsS -m 3 " + api + "/health/ready)\" = ready", 70)
    rc, report = ims.execute(iku("remove", api, "small-proof"))
    assert rc not in (0, 124, 255) and "batch_not_found" in report, (rc, report)
    ims.succeed(iku("store", api, "small-proof", *(piece for i in range(4) for piece in bat(i))))
    assert predict() == result
    print("PASS: same disposable disk reinstalled offline; old business state absent, new registration and prediction work", flush=True)

except Exception:
    if hasattr(node, "known") and node.vm is not None:
        rc, logs = node.execute("journalctl -b --no-pager -n 100 -u kun-database -u kun-extension -u kun; systemctl --no-pager status kun-database kun-extension kun", 15)
        (node.dir/"failure-journal.log").write_text(logs)
        print("FAILURE JOURNAL", rc, logs[-11000:], flush=True)
    raise
finally:
    ims.crash()
    node.crash()
