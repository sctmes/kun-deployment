#!/usr/bin/env python3
"""Prepare private runtime media by calling the real release builder twice."""
import argparse
import json
import os
import pathlib
import shutil
import subprocess
import tempfile

OLD = "0af3d7aa2e52a54049d9f6487a9a0cc02709ac63"
NEW = "be072ec5bad2136356ad3922855b23c8fc410aaf"


def run(argv, *, capture=False, input=None, env=None):
    return subprocess.run(argv, check=True, text=True, input=input, env=env,
                          stdout=subprocess.PIPE if capture else None).stdout


def disk(path, label, contents, size):
    with path.open("xb") as stream:
        stream.truncate(size)
    run(["mkfs.ext4", "-q", "-F", "-L", label, "-d", str(contents), str(path)])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    os.umask(0o077)
    runtime = pathlib.Path(args.output).resolve()
    runtime.mkdir(mode=0o700)
    source = pathlib.Path(__file__).resolve().parents[1]
    snapshot = json.loads(run(["nix", "flake", "metadata", "--json", "path:" + str(source)], capture=True))["path"]
    if shutil.disk_usage(runtime).free < 80 * 1024**3:
        raise RuntimeError("at least 80 GiB free space is required for owned test media and staging")
    # These two fixture revisions must differ only in the application, not its inputs.
    for path in ("Cargo.lock", "Cargo.toml", "crates/kun/src/schema.rs", "extensions/order_statistics_module/surrealism.toml"):
        old = run(["git", "-C", "/home/zky/project/kun", "show", OLD + ":" + path], capture=True)
        new = run(["git", "-C", "/home/zky/project/kun", "show", NEW + ":" + path], capture=True)
        if old != new:
            raise RuntimeError("fixture compatibility input changed: " + path)
    delivery = runtime / "delivery"
    delivery.mkdir()
    credentials = runtime / "credentials"
    credentials.mkdir()
    for key in (delivery / "admin", credentials / "host"):
        run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "deployment-lifecycle-test", "-f", str(key)])
    shutil.copyfile(delivery / "admin.pub", credentials / "admin.pub")
    host_public = (credentials / "host.pub").read_text().strip()
    admin_public = (delivery / "admin.pub").read_text().strip()
    (delivery / "known_hosts").write_text("192.0.2.10 " + host_public + "\n")
    with tempfile.TemporaryDirectory(prefix="signing.", dir=runtime) as secret_dir:
        signing_key = pathlib.Path(secret_dir) / "cache.key"
        signing_key.write_text(run(["nix", "key", "generate-secret", "--key-name", "deployment-lifecycle"], capture=True))
        (delivery / "cache.pub").write_text(run(["nix", "key", "convert-secret-to-public"], capture=True, input=signing_key.read_text()))
        for name, commit in (("old", OLD), ("new", NEW)):
            flake = runtime / (name + "-flake")
            flake.mkdir()
            old_input = f'''applicationSource = (builtins.fetchGit {{ url = "file:///home/zky/project/kun"; rev = "{commit}"; }}).outPath;
              applicationCommit = "{commit}";''' if name == "old" else ""
            (flake / "flake.nix").write_text('''{
              inputs.deployment.url = ''' + json.dumps("path:" + snapshot) + ''';
              outputs = { deployment, ... }: deployment.lib.mkRelease {
                inventory = let base = import (deployment.outPath + "/sites/test-small-1.nix"); in base // {
                  ssh = base.ssh // { adminPublicKey = ''' + json.dumps(admin_public) + ''';
                    bootstrapHostPublicKey = ''' + json.dumps(host_public) + '''; };
                };
                ''' + old_input + '''
              };
            }
            ''')
            # Scratch sits on the same disk as the runtime, never the host's small tmpfs.
            scratch = runtime / (name + "-scratch")
            scratch.mkdir()
            with (runtime / (name + "-build.log")).open("w") as log:
                subprocess.run([
                    "deployment-ops", "build", "--flake", "path:" + str(flake),
                    "--cache-signing-key", str(signing_key), "--cache-public-key", str(delivery / "cache.pub"),
                    "--output", str(delivery / (name + ".tar.gz")),
                    "--digest-output", str(delivery / (name + ".sha256")),
                    "--bootstrap-output", str(delivery / (name + "-bootstrap")),
                ], check=True, stdout=log, stderr=subprocess.STDOUT, env=dict(os.environ, TMPDIR=str(scratch)))
    if (delivery / "old-bootstrap").read_bytes() != (delivery / "new-bootstrap").read_bytes():
        raise RuntimeError("fixture bootstrap programs differ")
    shutil.copy2(delivery / "old-bootstrap", delivery / "deployment-bootstrap")
    disk(runtime / "credentials.img", "KUN-CREDS", credentials, 32 * 1024**2)
    total = sum(path.stat().st_size for path in delivery.iterdir())
    disk(runtime / "delivery.img", "KUN-DELIVERY", delivery, total + 1024**3)
    run(["qemu-img", "create", "-f", "qcow2", str(runtime / "target.qcow2"), "32G"])
    print(json.dumps({"runtime": str(runtime), "oldCommit": OLD, "newCommit": NEW,
                      "oldSHA256": (delivery / "old.sha256").read_text().strip(),
                      "newSHA256": (delivery / "new.sha256").read_text().strip()}, sort_keys=True))


if __name__ == "__main__":
    main()
