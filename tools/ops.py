#!/usr/bin/env python3
"""Build and verify a signed Small-1 offline release."""
import argparse, hashlib, json, os, pathlib, re, shutil, stat, subprocess, sys, tarfile, tempfile, urllib.parse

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
    if metadata.get("schemaVersion") != 2 or metadata.get("topology") != "small-1": raise Error("release manifest must be Small-1 v2")
    staging=pathlib.Path(tempfile.mkdtemp(prefix="kun-release."))
    try:
        root=staging/"kun-release"; cache=root/"cache"; root.mkdir(); cache.mkdir()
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
        archive=staging/"kun-release.tar.gz"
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
            if member.name in seen or rel.is_absolute() or not parts or parts[0]!="kun-release" or any(part in ("",".","..") for part in parts):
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
    if root.name!="kun-release" or root.is_symlink() or not root.is_dir(): raise Error("bundle root is not a safe directory")
    manifest_path=root/"manifest.json"
    if manifest_path.is_symlink() or not manifest_path.is_file(): raise Error("missing or unsafe manifest")
    manifest=load(manifest_path)
    allowed={"schemaVersion","site","topology","node","disk","network","ssh","software","infrastructure","compatibility","artifacts","storeRoots","trustedCachePublicKey","payloads"}
    if manifest.get("schemaVersion")!=2 or manifest.get("topology")!="small-1" or set(manifest)!=allowed: raise Error("invalid manifest shape or topology")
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

def parser():
    p=argparse.ArgumentParser(); sub=p.add_subparsers(dest="command",required=True)
    b=sub.add_parser("build"); b.add_argument("--flake",required=True); b.add_argument("--cache-signing-key",required=True); b.add_argument("--cache-public-key",required=True); b.add_argument("--output",required=True); b.add_argument("--digest-output",required=True); b.add_argument("--bootstrap-output",required=True); b.set_defaults(func=build)
    v=sub.add_parser("verify"); v.add_argument("--bundle",required=True); v.add_argument("--cache-public-key",required=True); v.add_argument("--import-store",action="store_true"); v.set_defaults(func=verify)
    return p

def main():
    try:
        args=parser().parse_args(); args.func(args)
    except (Error,OSError,ValueError,json.JSONDecodeError,subprocess.CalledProcessError) as e: print("deployment error:",e,file=sys.stderr); return 1
    return 0
if __name__=="__main__": raise SystemExit(main())
