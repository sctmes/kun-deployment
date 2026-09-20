#!/usr/bin/env python3
"""Build and operate one fail-closed Small-1 offline release."""
import argparse, hashlib, json, os, pathlib, re, shutil, stat, subprocess, sys, tarfile, tempfile, time, urllib.parse

class Error(RuntimeError): pass
def run(argv, *, capture=False, input=None, env=None):
    completed = subprocess.run(argv, check=True, text=True, input=input, env=env,
                               stdout=subprocess.PIPE if capture else None)
    return completed.stdout if capture else None
def load(path):
    with open(path, encoding="utf-8") as f: return json.load(f)
def dump(path, value):
    pathlib.Path(path).write_text(json.dumps(value, sort_keys=True, indent=2)+"\n", encoding="utf-8")
def sha(path):
    h=hashlib.sha256()
    with open(path,"rb") as f:
        for block in iter(lambda:f.read(1024*1024),b""): h.update(block)
    return h.hexdigest()
def flake_base(ref): return ref.split("#",1)[0]
ROLES = ("system", "disko", "tools", "installer", "kexec")
def attrs(ref):
    base=flake_base(ref)
    return dict(zip(ROLES, (f"{base}#test-small-1-system", f"{base}#test-small-1-disko",
                            f"{base}#deployment-tools", f"{base}#nixos-anywhere-strict",
                            f"{base}#kexec-installer"), strict=True))

def file_cache_uri(path, signing_key=None):
    uri=pathlib.Path(path).resolve().as_uri()
    if signing_key is not None:
        uri += "?secret-key=" + urllib.parse.quote(str(signing_key), safe="/")
    return uri

def path_material(paths, store=None):
    argv=["nix","path-info"]
    if store is not None: argv.extend(["--store",store])
    raw=json.loads(run([*argv,"--json",*paths],capture=True))
    by_path=raw if isinstance(raw,dict) else {entry["path"]:entry for entry in raw}
    result={}
    for path in paths:
        if path not in by_path or not by_path[path].get("narHash"):
            raise Error("Nix path info omitted material identity: "+path)
        entry=by_path[path]
        result[path]={key:entry[key] for key in ("narHash","narSize","closureSize") if key in entry}
    return result

def remove_tree(path):
    path=pathlib.Path(path)
    if path.is_symlink(): raise Error("refusing to remove a symlink tree")
    for directory,_,_ in os.walk(path,followlinks=False):
        os.chmod(directory,0o700)
    shutil.rmtree(path)

def build(a):
    key=pathlib.Path(a.cache_signing_key).resolve()
    if not key.is_file(): raise Error("cache signing key is not a regular external file")
    if pathlib.Path("/nix/store") in (key,*key.parents): raise Error("cache signing key must be outside the Nix store")
    if stat.S_IMODE(key.stat().st_mode)&0o077: raise Error("cache signing key permissions must be private")
    public_path=pathlib.Path(a.cache_public_key).resolve()
    public=public_path.read_text(encoding="utf-8").strip()
    if not re.fullmatch(r"[^\s:]+:[A-Za-z0-9+/]+={0,2}",public): raise Error("invalid trusted cache public key")
    bootstrap_source=pathlib.Path(__file__).resolve().parents[2]/"bin"/"deployment-bootstrap"
    if not bootstrap_source.is_file(): bootstrap_source=pathlib.Path(__file__).with_name("bootstrap.sh").resolve()
    requested={"archive":pathlib.Path(a.output),"digest":pathlib.Path(a.digest_output),"bootstrap":pathlib.Path(a.bootstrap_output)}
    if any(path.is_symlink() for path in requested.values()): raise Error("release output must not be a symlink")
    publication_paths={name:path.resolve() for name,path in requested.items()}
    if len(set(publication_paths.values()))!=len(publication_paths): raise Error("release output paths must be distinct")
    if set(publication_paths.values())&{key,public_path,pathlib.Path(__file__).resolve(),bootstrap_source}: raise Error("release output collides with a build input")
    if any(path.exists() and not path.is_file() for path in publication_paths.values()): raise Error("release output must be a regular file path")
    roots={}
    for role,attr in attrs(a.flake).items():
        build_outputs=run(["nix","build","--no-link","--print-out-paths",attr],capture=True).splitlines()
        if len(build_outputs)!=1: raise Error(f"{role} build did not produce exactly one output")
        roots[role]=build_outputs[0]
    metadata=json.loads(run(["nix","eval","--json",f"{flake_base(a.flake)}#deploymentManifests.test-small-1"],capture=True))
    staging=pathlib.Path(tempfile.mkdtemp(prefix="kun-release."))
    try:
        root=staging/"kun-small-1"; cache=root/"cache"; root.mkdir(); cache.mkdir()
        run(["nix","copy","--to",file_cache_uri(cache,key),*roots.values()])
        (root/"store-roots").write_text("".join(f"{role}\t{roots[role]}\n" for role in ROLES),encoding="utf-8")
        (root/"cache-public-key").write_text(public+"\n",encoding="utf-8")
        kexec=pathlib.Path(roots["kexec"]); images=list(kexec.glob("*.tar.gz"))
        if len(images)!=1: raise Error("pinned kexec output does not contain exactly one tarball")
        shutil.copy2(images[0],root/"kexec.tar.gz")
        all_material=path_material(list(dict.fromkeys([*roots.values(),*(item["storePath"] for item in metadata["software"]["packages"].values())])))
        artifacts={role:{"storePath":path,**all_material[path]} for role,path in roots.items()}
        for item in metadata["software"]["packages"].values(): item.update(all_material[item["storePath"]])
        metadata.update({"artifacts":artifacts,"storeRoots":[roots[role] for role in ROLES],"trustedCachePublicKey":public,"payloads":{}})
        for path in sorted(p for p in root.rglob("*") if p.is_file()): metadata["payloads"][path.relative_to(root).as_posix()]=sha(path)
        dump(root/"manifest.json",metadata)
        safe_bundle(root)
        verify_native(root,metadata,public,False)
        archive=staging/"kun-small-1.tar.gz"
        with tarfile.open(archive,"w:gz",format=tarfile.PAX_FORMAT) as tf: tf.add(root,arcname=root.name,recursive=True)
        validate_archive(archive)
        if any(path==staging or staging in path.parents for path in publication_paths.values()): raise Error("release outputs must be outside the staging directory")
        output=publication_paths["archive"]; output.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(archive,output)
        digest=sha(output)
        digest_output=publication_paths["digest"]; digest_output.parent.mkdir(parents=True,exist_ok=True)
        digest_output.write_text(digest+"\n",encoding="ascii")
        if digest_output.read_text(encoding="ascii")!=digest+"\n" or sha(output)!=digest:
            raise Error("release archive digest validation failed")
        bootstrap_output=publication_paths["bootstrap"]; bootstrap_output.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(bootstrap_source,bootstrap_output); bootstrap_output.chmod(0o555)
        if sha(bootstrap_output)!=sha(bootstrap_source): raise Error("bootstrap output validation failed")
    except Exception:
        print("preserved release staging:",staging,file=sys.stderr)
        raise
    remove_tree(staging)

def validate_archive(path):
    seen=set()
    with tarfile.open(path,"r:gz") as tf:
        for member in tf.getmembers():
            rel=pathlib.PurePosixPath(member.name)
            parts=member.name.rstrip("/").split("/")
            if member.name in seen or rel.is_absolute() or not parts or parts[0]!="kun-small-1" or any(part in ("",".","..") for part in parts):
                raise Error("unsafe or duplicate archive member")
            if not (member.isfile() or member.isdir()): raise Error("archive contains an abnormal node")
            seen.add(member.name)

def store_roots(root):
    result={}
    for line in (root/"store-roots").read_text(encoding="utf-8").splitlines():
        fields=line.split("\t")
        if len(fields)!=2 or fields[0] in result: raise Error("invalid store-roots inventory")
        result[fields[0]]=fields[1]
    if tuple(result)!=ROLES or any(not p.startswith("/nix/store/") for p in result.values()): raise Error("invalid store roots")
    return result

def safe_bundle(path):
    root=pathlib.Path(path).absolute()
    if root.is_symlink() or not root.is_dir(): raise Error("bundle root is not a safe directory")
    manifest_path=root/"manifest.json"
    if manifest_path.is_symlink() or not manifest_path.is_file(): raise Error("missing or unsafe manifest")
    manifest=load(manifest_path)
    allowed={"schemaVersion","site","node","disk","network","ssh","software","infrastructure","compatibility","artifacts","storeRoots","trustedCachePublicKey","payloads"}
    if manifest.get("schemaVersion")!=1 or set(manifest)!=allowed: raise Error("invalid manifest shape")
    roots=store_roots(root)
    if manifest["storeRoots"]!=[roots[role] for role in ROLES]: raise Error("manifest store roots do not match inventory")
    if set(manifest["artifacts"])!=set(ROLES) or any(manifest["artifacts"][role].get("storePath")!=roots[role] for role in ROLES): raise Error("invalid artifact role mapping")
    actual=set(); directories=set()
    for directory,names,files in os.walk(root,followlinks=False):
        for name in [*names,*files]:
            item=pathlib.Path(directory)/name; mode=item.lstat().st_mode
            if stat.S_ISLNK(mode) or not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
                raise Error("bundle contains an unsafe node")
            if stat.S_ISDIR(mode): directories.add(item.relative_to(root).as_posix())
            if stat.S_ISREG(mode):
                if item.stat().st_nlink!=1: raise Error("bundle contains a hard-linked file")
                rel=item.relative_to(root).as_posix()
                if rel!="manifest.json": actual.add(rel)
    payloads=manifest.get("payloads")
    if not isinstance(payloads,dict) or set(payloads)!=actual: raise Error("payload inventory does not exactly match bundle")
    fixed={"cache-public-key","store-roots","kexec.tar.gz","cache/nix-cache-info"}
    allowed_directories={"cache","cache/nar","cache/log","cache/realisations"}
    if not {"cache","cache/nar"}<=directories or directories-allowed_directories: raise Error("bundle contains an unexpected directory")
    if not fixed<=actual or not any(name.endswith(".narinfo") and name.startswith("cache/") for name in actual) or not any(name.startswith("cache/nar/") for name in actual): raise Error("required bundle material is missing")
    if any(name not in fixed and not (name.startswith("cache/") and (name.endswith(".narinfo") or name.startswith("cache/nar/"))) for name in actual): raise Error("bundle contains an unexpected payload")
    for name,want in payloads.items():
        rel=pathlib.PurePosixPath(name)
        if rel.is_absolute() or any(part in ("",".","..") for part in rel.parts) or not re.fullmatch(r"[0-9a-f]{64}",want): raise Error("invalid payload inventory")
        item=root/rel
        if sha(item)!=want: raise Error("payload checksum mismatch: "+name)
    embedded=(root/"cache-public-key").read_text(encoding="utf-8").strip()
    if embedded!=manifest["trustedCachePublicKey"]: raise Error("embedded cache key does not match manifest")
    return root,manifest

def verify_native(root,manifest,key,import_store):
    roots=manifest["storeRoots"]; uri=file_cache_uri(root/"cache")
    packages=manifest["software"].get("packages",{})
    paths=list(dict.fromkeys([*roots,*(item["storePath"] for item in packages.values())]))
    material=path_material(paths,uri)
    for role,path in zip(ROLES,roots,strict=True):
        if any(manifest["artifacts"][role].get(field)!=value for field,value in material[path].items()):
            raise Error("artifact material identity does not match native cache: "+role)
    for name,item in packages.items():
        if any(item.get(field)!=value for field,value in material[item["storePath"]].items()):
            raise Error("software material identity does not match native cache: "+name)
    run(["nix","store","verify","--store",uri,"--recursive","--sigs-needed","1","--trusted-public-keys",key,*roots])
    destination=[]; validation=None
    if not import_store:
        validation=pathlib.Path(tempfile.mkdtemp(prefix="kun-cache-verify."))
        destination=["--to",f"local?root={validation}"]
    try:
        run(["nix","copy","--option","trusted-public-keys",key,"--from",uri,*destination,*roots])
    except Exception:
        if validation is not None: print("preserved cache verification store:",validation,file=sys.stderr)
        raise
    if validation is not None: remove_tree(validation)

def verify(a):
    root,m=safe_bundle(a.bundle)
    key=pathlib.Path(a.cache_public_key).read_text(encoding="utf-8").strip()
    if key!=m["trustedCachePublicKey"]: raise Error("trusted cache public key does not match manifest")
    verify_native(root,m,key,a.import_store)
    print(json.dumps({"site":m["site"],"system":m["artifacts"]["system"]["storePath"]},sort_keys=True))
    return root,m

PROBE_SCRIPT = r'''set -eu
identity=$(cat /etc/kun-deployment-target)
installed=0
if test -e /etc/kun-deployment/site.json; then installed=1; fi
printf '%s\000%s\000' "$identity" "$installed"
for disk in /dev/disk/by-id/*; do
    test -b "$disk" || continue
    serial=$(udevadm info --query=property --property=ID_SERIAL --value "$disk")
    size=$(blockdev --getsize64 "$disk")
    printf '%s\000%s\000%s\000' "$disk" "$serial" "$size"
done
'''


class SSHConnection:
    """Fixed remote programs; all operation data travels over stdin.

    nixos-anywhere and Nix join SSH options into NIX_SSHOPTS. Private aliases
    keep those options whitespace-free without changing the caller's files.
    """
    def __init__(self, args):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.:-]*", args.host):
            raise Error("invalid SSH host")
        if args.user != "root" or not 1 <= args.port <= 65535:
            raise Error("offline deployment requires root and a valid SSH port")
        self.args = args

    def __enter__(self):
        self.temp = tempfile.TemporaryDirectory(prefix="kun-ssh.", dir="/tmp")
        self.directory = pathlib.Path(self.temp.name)
        try:
            for name, source in (("identity", self.args.identity_file), ("known_hosts", self.args.known_hosts)):
                source = pathlib.Path(source).resolve(strict=True)
                if not source.is_file():
                    raise Error("SSH credential path is not a regular file")
                (self.directory / name).symlink_to(source)
        except Exception:
            self.temp.cleanup()
            raise
        self.options = ["-F", "/dev/null", "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes",
                        "-o", f"UserKnownHostsFile={self.directory / 'known_hosts'}",
                        "-o", "GlobalKnownHostsFile=/dev/null", "-o", "StrictHostKeyChecking=yes",
                        "-o", "UpdateHostKeys=no", "-o", "ConnectTimeout=10",
                        "-i", str(self.directory / "identity"), "-p", str(self.args.port)]
        self.destination = f"{self.args.user}@{self.args.host}"
        return self

    def __exit__(self, *exc):
        self.temp.cleanup()

    def wait_for_ssh(self):
        # nixos-anywhere returns when the old SSH endpoint goes away, not when
        # the installed system is ready. Retry only transport unavailability.
        deadline = time.monotonic() + 180
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0: raise Error("installed SSH did not become reachable within 180 seconds")
            try:
                result = subprocess.run(["ssh", *self.options, "--", self.destination, "true"],
                                        stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                        timeout=min(15, remaining), env=dict(os.environ, LC_ALL="C"))
            except subprocess.TimeoutExpired as e:
                raise Error("post-install SSH probe timed out without a classified transport refusal") from e
            if result.returncode == 0: return
            if result.returncode != 255 or not re.fullmatch(
                r"ssh: connect to host [^\n]+ port [0-9]+: (Connection refused|Connection timed out|No route to host|Network is unreachable)\s*",
                result.stderr,
            ):
                raise Error("post-install SSH failed: " + result.stderr.strip())
            time.sleep(min(1, max(0, deadline - time.monotonic())))

    def probe(self, manifest):
        raw = run(["ssh", *self.options, "--", self.destination, "sh -s"],
                  capture=True, input=PROBE_SCRIPT)
        fields = raw.split("\0")
        if fields[-1] != "" or len(fields) < 3 or (len(fields) - 3) % 3:
            raise Error("invalid target probe response")
        if fields[0] != manifest["node"]["targetIdentity"]:
            raise Error("target identity mismatch")
        if fields[1] not in ("0", "1"):
            raise Error("invalid installed-state probe")
        disk = manifest["disk"]
        matches = [fields[i:i+3] for i in range(2, len(fields)-1, 3) if fields[i] == disk["stablePath"]]
        if len(matches) != 1:
            raise Error("stable target disk is missing or ambiguous")
        _, serial, size = matches[0]
        if serial != disk["serial"]:
            raise Error("disk serial mismatch")
        if not size.isdecimal() or int(size) < disk["minimumBytes"]:
            raise Error("disk is too small or has invalid capacity")
        return fields[1] == "1"

    def target(self, request):
        return json.loads(run(["ssh", *self.options, "--", self.destination,
                               "/run/current-system/sw/bin/kun-deployment-target"],
                              capture=True, input=json.dumps(request) + "\n"))

    def copy_system(self, path, key):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*:[A-Za-z0-9+/]{43}=", key):
            raise Error("invalid trusted cache public key")
        # Only fixed, whitespace-free options are serialized for Nix's native SSH transport.
        env = dict(os.environ, NIX_SSHOPTS=" ".join(self.options))
        # Receive directly into the local store so this connection's trust is
        # not lost by forwarding to the system daemon. No persistent config edit.
        params = urllib.parse.urlencode({
            "remote-store": "local",
            "remote-program": "nix-daemon --option require-sigs true --option trusted-public-keys " + key,
        }, quote_via=urllib.parse.quote)
        run(["nix", "copy", "--to", f"ssh-ng://{self.destination}?{params}", path], env=env)

    def operate(self, operation, manifest):
        argv = ["ssh", *self.options, "--", self.destination,
                "/run/current-system/sw/bin/kun-deployment-target"]
        with subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as process:
            def send(value):
                process.stdin.write(json.dumps(value) + "\n")
                process.stdin.flush()
            send({"operation": operation, "manifest": manifest})
            restored = False
            for line in process.stdout:
                event = json.loads(line)
                name, identity = event.get("event"), event.get("operationId")
                if not isinstance(identity, str) or not re.fullmatch(r"[0-9a-f]{32}", identity):
                    raise Error("invalid operation acknowledgement")
                print(json.dumps(event), flush=True)
                if name in ("isolated", "switched", "restored"):
                    send({"action": name, "operationId": identity})
                elif name == "activation-failed":
                    restored = True
                    send({"action": "restore", "operationId": identity})
                elif name in ("complete", "failed-restored"):
                    process.stdin.close()
                    code = process.wait(timeout=30)
                    if code or restored or name == "failed-restored":
                        raise Error("requested operation failed; previous release was restored")
                    return
                else:
                    raise Error("unexpected target event; maintenance state must be inspected")
            raise Error("target operation ended without completion; preserve maintenance for explicit recovery")

def install(a):
    root,m=verify(argparse.Namespace(bundle=a.bundle,cache_public_key=a.cache_public_key,import_store=True))
    installer=m["storeRoots"][3]+"/bin/nixos-anywhere"
    with SSHConnection(a) as connection:
        if connection.probe(m): raise Error("target is already installed; refusing to erase it")
        run([installer,"--store-paths",m["storeRoots"][1],m["storeRoots"][0],"--kexec",str(root/"kexec.tar.gz"),"--build-on","local","--no-substitute-on-destination","--copy-host-keys","-i",str(connection.directory/"identity"),"--ssh-port",str(a.port),"--ssh-option",f"UserKnownHostsFile={connection.directory/'known_hosts'}","--ssh-option","GlobalKnownHostsFile=/dev/null","--ssh-option","StrictHostKeyChecking=yes","--ssh-option","UpdateHostKeys=no","--ssh-option","BatchMode=yes",connection.destination], env=dict(os.environ, TMPDIR=str(connection.directory)))
        connection.wait_for_ssh()
        if not connection.probe(m): raise Error("target did not boot the installed system")
        connection.operate("install", m)

def compatible(old,new):
    keys=("schema","ost","database","infrastructure","disk","network","maintenance")
    return (set(old.get("compatibility",{})) == set(keys)
            and old["compatibility"] == new.get("compatibility"))
def switch(a,rollback=False):
    _,new=verify(argparse.Namespace(bundle=a.bundle,cache_public_key=a.cache_public_key,import_store=True))
    with SSHConnection(a) as connection:
        if not connection.probe(new): raise Error("target is not installed")
        state=connection.target({"operation":"inspect"})
        old=state["installed"]
        recover=rollback and a.recover
        if recover:
            pending=state["operation"]
            if pending is None or pending["oldManifest"]!=new:
                raise Error("recovery bundle does not match the unfinished operation")
        else:
            if state["operation"] is not None: raise Error("unfinished operation requires rollback --recover")
            if old is None or not compatible(old,new): raise Error("release compatibility boundary changed")
            if state["currentSystem"]!=old["storeRoots"][0] or state["profileSystem"]!=old["storeRoots"][0]:
                raise Error("installed record does not match runtime and boot profile")
        connection.copy_system(new["storeRoots"][0], new["trustedCachePublicKey"])
        connection.operate("recover" if recover else "rollback" if rollback else "update",new)

def parser():
    p=argparse.ArgumentParser(); sub=p.add_subparsers(dest="command",required=True)
    b=sub.add_parser("build"); b.add_argument("--flake",required=True); b.add_argument("--cache-signing-key",required=True); b.add_argument("--cache-public-key",required=True); b.add_argument("--output",required=True); b.add_argument("--digest-output",required=True); b.add_argument("--bootstrap-output",required=True); b.set_defaults(func=build)
    v=sub.add_parser("verify"); v.add_argument("--bundle",required=True); v.add_argument("--cache-public-key",required=True); v.add_argument("--import-store",action="store_true"); v.set_defaults(func=verify)
    def target(name,func):
        q=sub.add_parser(name); q.add_argument("--bundle",required=True); q.add_argument("--cache-public-key",required=True); q.add_argument("--known-hosts",required=True); q.add_argument("--identity-file",required=True); q.add_argument("--host",required=True); q.add_argument("--user",default="root"); q.add_argument("--port",type=int,default=22); q.set_defaults(func=func)
        return q
    target("install",install); target("update",lambda a:switch(a)); target("rollback",lambda a:switch(a,True)).add_argument("--recover",action="store_true"); return p
def main():
    try:
        args=parser().parse_args(); args.func(args)
    except (Error,OSError,ValueError,json.JSONDecodeError,subprocess.CalledProcessError) as e: print("deployment error:",e,file=sys.stderr); return 1
    return 0
if __name__=="__main__": raise SystemExit(main())
