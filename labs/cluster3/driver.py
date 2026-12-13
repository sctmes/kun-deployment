import contextlib
import hashlib
import os
import pathlib as p
import re
import secrets
import shlex
import signal
import socket
import subprocess as sub
import tempfile
import time
import threading

os.umask(0o077)
base = p.Path(os.environ["KUN_LAB_RESULTS"]).resolve()
run = base / ("c3-disk-reusable-signed-" + secrets.token_hex(4))
run.mkdir()
print("RUN", run, flush=True)
q = os.environ["KUN_LAB_QEMU"]+"/"
sshpass = os.environ["KUN_LAB_SSHPASS"]
installer = os.environ["KUN_LAB_INSTALLER"]
openssl = os.environ["KUN_LAB_OPENSSL"]
switch_bin = os.environ["KUN_LAB_VDE"]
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

def console_until(s, pattern, seconds=120):
    end = time.monotonic() + seconds
    data = b""
    while time.monotonic() < end:
        try:
            got = s.recv(8192)
            if not got:
                break
            data += got
            if re.search(pattern, data):
                return data
        except TimeoutError:
            pass
    raise RuntimeError(f"console timed out waiting for {pattern!r}")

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

def stop(proc, hard=False):
    if proc and proc.poll() is None:
        if hard:
            proc.kill()
        else:
            proc.terminate()
        try:
            proc.wait(timeout=10)
        except sub.TimeoutExpired:
            proc.kill()
            proc.wait()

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
        self.proc = None
        self.console = None
        self.generation = 0

    def start_qemu(self, live):
        self.generation += 1
        pt = port()
        serial = socket_dir / f"n{self.index}-{self.generation}"
        args = [q+"qemu-system-x86_64", "-enable-kvm", "-m", "6144", "-smp", "4", "-display", "none",
                "-monitor", "none", "-no-reboot", "-serial", f"unix:{serial},server=on,wait=on",
                "-drive", f"file={self.disk},format=qcow2,if=virtio",
                "-netdev", f"user,id=mgmt,restrict=on,hostfwd=tcp:127.0.0.1:{pt}-:22",
                "-device", f"virtio-net-pci,netdev=mgmt,mac=52:54:00:01:00:{self.index:02x}"]
        if live:
            args += ["-cdrom", str(iso), "-kernel", str(kernel), "-initrd", str(initrd),
                     "-append", f"init={init} boot.shell_on_fail console=ttyS0"]
        else:
            args += ["-netdev", f"vde,id=lan,sock={switch_socket}",
                     "-device", f"virtio-net-pci,netdev=lan,mac=52:54:00:02:00:{self.index:02x}"]
            assert all(not x.startswith(("-fsdev","-virtfs")) for x in args)
            assert not any(x in args for x in ["-cdrom", "-kernel", "-initrd"])
        with (self.dir / f"qemu-{self.generation}.log").open("w") as err:
            self.proc = sub.Popen(args, stdout=sub.DEVNULL, stderr=err)
        self.port = pt

        def connect_serial():
            if self.proc.poll() is not None:
                raise RuntimeError(f"{self.hostname}: QEMU exited; consult qemu log")
            s = socket.socket(socket.AF_UNIX)
            try:
                s.connect(str(serial))
                s.settimeout(1)
                return s
            except (FileNotFoundError, ConnectionRefusedError):
                s.close()
                return None
        self.console = until(connect_serial, 20)
        return self.console

    def drain_console(self):
        proc, s = self.proc, self.console
        def drain():
            while proc.poll() is None:
                try:
                    if not s.recv(8192):
                        break
                except TimeoutError:
                    continue
                except OSError:
                    break
        threading.Thread(target=drain, daemon=True).start()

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
        s = self.start_qemu(True)
        console_until(s, rb"nixos@nixos|nixos@")
        s.sendall(b"\nstty -echo\n")
        time.sleep(.5)
        s.sendall((f"printf 'nixos:%s\\n' '{self.live_pw}' | sudo chpasswd; sudo systemctl start sshd; sudo ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub\n").encode())
        encoded = console_until(s, rb"SHA256:[A-Za-z0-9+/]{43}", 90)
        self.live_fp = re.search(rb"SHA256:[A-Za-z0-9+/]{43}", encoded).group().decode()
        known, _ = self.scan(self.live_fp)
        assert "installer" in need(passwd_ssh("nixos",self.live_pw,known,self.port,"cat /etc/os-release"))
        self.drain_console()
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
        s = self.start_qemu(False)
        console_until(s, (self.hostname+r" login:").encode(), 120)
        self.known, fp = self.scan(self.installed_fp)
        assert fp != self.live_fp
        self.installed_fp = fp
        self.drain_console()
        expected = shlex.quote(self.target)
        self.succeed(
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
        assert self.proc and self.proc.poll() is None, f"{self.hostname} not running"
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
        stop(self.proc, hard=True)
        if self.console:
            self.console.close()
            self.console = None
        self.proc = None

# Unix-domain socket addresses have a short fixed limit. Keep them independent
# of the caller's results path, and private to this process's lab run.
socket_workspace = tempfile.TemporaryDirectory(prefix="kun-c3-", dir="/tmp")
socket_dir = p.Path(socket_workspace.name)
switch_socket = socket_dir / "lan"
nodes = []
switch = None

def interrupt(signum, frame):
    raise KeyboardInterrupt
signal.signal(signal.SIGTERM, interrupt)
try:
    with (run / "switch.log").open("w") as err:
        switch = sub.Popen([switch_bin, "-s", str(switch_socket)], stdin=sub.PIPE, stdout=sub.DEVNULL, stderr=err)
    def switch_ready():
        if switch.poll() is not None:
            raise RuntimeError(f"vde_switch exited with status {switch.returncode}; consult switch.log")
        return (switch_socket / "ctl").exists()
    until(switch_ready, 15)
    nodes = [Node(index,target) for index,target in zip((1,2,3,10),targets)]
    node1,node2,node3,ims = nodes
    # One stock ISO reused serially. The fourth install is only the synthetic IMS client.
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=4) as pool:
        for _ in pool.map(lambda node: node.install(),nodes): pass
        for _ in pool.map(lambda node: node.boot(),nodes): pass
    print("PASS: all installed guests booted without install media or a mounted host store", flush=True)
    def start_all():
        pass
    checks = p.Path(__file__).with_name("checks.py").read_text()
    # The original test uses a unique minority batch; after its negative VIP check,
    # also exercise the node path and observe committed state before ANY replay.
    exec(compile(checks, str(p.Path(__file__).with_name("checks.py")), "exec"), globals())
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
        if n.proc and n.proc.poll() is None and hasattr(n,"known"):
            rc, data=n.execute("journalctl -n 20 -u lab-kun -u lab-surreal -u lab-vip --no-pager",12)
            print(n.hostname, "diagnostic log", rc, data[-4200:], flush=True)
    raise
finally:
    for n in nodes:
        n.crash()
    stop(switch)
    socket_workspace.cleanup()
