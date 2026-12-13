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
run = base / ("c3-disk-reusable-signed-" + secrets.token_hex(4))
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
assert len(targets) == 5 and len(set(targets)) == 5
pub = p.Path(os.environ["KUN_LAB_PUBLIC_KEY"]).read_text().strip()
cache = f"file://{bundle}/cache"
diskplan = targets[-1]
artifact_hashes = {
    name: digest
    for digest, name in (line.split() for line in p.Path(os.environ["KUN_LAB_COMPONENT_HASHES"]).read_text().splitlines())
}
for name in ("ikun", "kun", "surreal-tikv"):
    assert re.fullmatch(r"[a-f0-9]{64}", artifact_hashes[name])
print("INSTALL INPUT: verified ordered closure roots; three nodes, IMS, and disk plan", flush=True)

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
                "--option", "offline", "true", "--option", "trusted-public-keys", pub,
                "--from", cache, "--store-paths", diskplan, self.target, "--extra-files", self.dir/"extra",
                "-p", self.port, *sum((["--ssh-option", op] for op in ssh_options(known)), []), "nixos@127.0.0.1"]
        # Prefix with a distinct TMPDIR/HOME. No inherited SSH agent; password via environment only.
        result = run_cmd(args, timeout=330, env=dict(os.environ, SSHPASS=self.live_pw, HOME=str(self.dir), TMPDIR=str(self.dir)))
        (self.dir/"install.log").write_text(result.stdout+result.stderr)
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
            "test \"$(stat -c %a /etc/kun-lab/root.hash)\" = 600; "
            "test -x /run/current-system/sw/bin/ikun; "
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

nodes = []
try:
    nodes = [Node(index,target) for index,target in zip((1,2,3,10),targets)]
    node1,node2,node3,ims = nodes
    # One stock ISO reused serially. The fourth install is only the synthetic IMS client.
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=4) as pool:
        for _ in pool.map(lambda node: node.install(),nodes): pass
        for _ in pool.map(lambda node: node.boot(),nodes): pass
    print("PASS: all installed guests booted without install media or a mounted host store", flush=True)
    checks = (p.Path(os.environ["KUN_LAB_SOURCE"]) / "checks.py").read_text()
    # The original test uses a unique minority batch; after its negative VIP check,
    # also exercise the node path and observe committed state before ANY replay.
    exec(compile(checks, str(p.Path(os.environ["KUN_LAB_SOURCE"]) / "checks.py"), "exec"), globals())
    args = [part for i in range(4) for part in battery(i)]
    status, response = ims.execute(ikun("store", f"http://{new_primary.ip}:10584", "minority-direct", *args) + " 2>&1")
    assert status != 0, response
    category = "client-timeout/outcome-unknown" if status == 124 or "timed out" in response.lower() else (
        "HTTP failure/outcome not assumed" if "KUN returned HTTP" in response else "transport failure/outcome not assumed")
    print("MINORITY direct request:", category, "rc", status, flush=True)

    cold.boot()
    cold.wait_for_unit("nftables.service")
    for service in ("lab-pd","lab-tikv","lab-surreal","lab-kun","lab-vip"):
        cold.succeed("systemctl start --no-block "+service)
    import concurrent.futures
    def cold_ready_snapshot(n):
        cmd="systemctl --no-pager --plain is-active lab-pd lab-tikv lab-surreal lab-kun lab-vip; curl -sS -m 2 http://"+n.ip+":2379/pd/api/v1/leader | jq -r .name; curl -sS -m 3 -w ' local_http=%{http_code}' http://127.0.0.1:10584/health/ready"
        return n.hostname,*n.execute(cmd,8)
    for attempt in range(1,10):
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            observations=list(pool.map(cold_ready_snapshot,(new_primary,cold)))
        print("RESTORE DIAGNOSTIC",attempt,observations,flush=True)
        if all(rc==0 and 'ready local_http=200' in output for _,rc,output in observations):
            break
        time.sleep(2)
    wait_vip()
    # Ensures KUN requests are actually making database progress after quorum returns.
    ims.succeed(ikun("store",vip,"after-quorum-control",*args))
    q = 'curl -fsS -m 10 -H "Surreal-NS: kun" -H "Surreal-DB: cluster_lab" -H "Accept: application/json" --data-binary @- http://127.0.0.1:8000/sql'
    def batch_state(n, batch):
        sql = f"SELECT VALUE id FROM `store-{batch}`; SELECT VALUE id FROM ONLY scaling_factors:['{batch}'];"
        out = n.succeed("printf '%s\\n' " + shlex.quote(sql) + " | " + q)
        rows, factors = json.loads(out)
        if rows["status"] == "OK":
            assert isinstance(rows["result"], list), (n.hostname, batch, rows)
            count = len(rows["result"])
        else:
            assert rows["status"] == "ERR" and rows.get("kind") == "NotFound" and ("store-"+batch) in rows["result"], (n.hostname,batch,rows)
            count = 0
        assert factors["status"] == "OK", (n.hostname,batch,factors)
        return count, factors["result"] is not None

    for n in (new_primary, cold):
        reject_physical(n)
        n.wait_until_succeeds("curl -fsS -m 3 http://127.0.0.1:10584/health/ready", 75)
        # The early Store was sent only once. Report its actual state, not an inference from the client.
        count, scaled = batch_state(n, early)
        print("EARLY_STORE_READBACK", n.hostname, "rows", count, "scaling_record", scaled, flush=True)
        if early_ok:
            assert (count, scaled) == (4, True), (n.hostname, count, scaled)
        for batch in ("minority-proof","minority-direct"):
            assert batch_state(n, batch) == (0, False), (n.hostname, batch)
    print("PASS: quorum recovered, control Store succeeded and both unique minority records/derived state absent before any replay",flush=True)
    print("FUNCTIONAL_RECOVERY PASS: signed blank-disk Cluster-3 installation and fault rehearsal",flush=True)
except BaseException:
    for n in nodes:
        if n.vm and n.vm.process and n.vm.process.poll() is None and hasattr(n,"known"):
            rc, data=n.execute("journalctl -n 20 -u lab-kun -u lab-surreal -u lab-vip --no-pager",12)
            print(n.hostname, "diagnostic log", rc, data[-4200:], flush=True)
    raise
finally:
    for n in nodes:
        n.crash()
