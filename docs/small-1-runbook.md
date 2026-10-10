# Small-1 offline runbook

This release serves one RocksDB node. Its v2 archive has the fixed `kun-release` root and `topology=small-1`; v1 archives and Small-2 packages are not accepted. A compatible update keeps the database. A rollback changes the NixOS generation and leaves writes made after the update in the database.

The archive SHA-256 must arrive through an authenticated delivery channel. The independent cache public key and SSH host key must be authenticated separately. Keep the cache signing key outside the repository, Nix store, archive, and logs. This runbook is for an approved target; the local VM test does not authorize a production installation.

## Build and verify

On the build host:

```sh
tools=$(nix build --no-link --print-out-paths path:/path/to/kun-deployment#deployment-tools)
"$tools/bin/deployment-ops" build --flake path:/path/to/kun-deployment \
  --cache-signing-key /secure/cache.sec --cache-public-key /secure/cache.pub \
  --output /delivery/kun-release.tar.gz \
  --digest-output /delivery/kun-release.tar.gz.sha256 \
  --bootstrap-output /delivery/deployment-bootstrap
```

The outputs must be distinct regular files. Build validates the archive shape, hashes all payloads, checks Nix closure content and signatures, and retains nonsecret staging on failure. The package contains the system, disko script, patched nixos-anywhere, kexec image, and build/verify tools. It has no install, update, rollback, recovery, or target operation CLI.

On a prepared x86_64 Linux controller with Nix, Bash, coreutils, tar, gzip, OpenSSH, awk (for example, GNU gawk), and cmp (GNU diffutils), import from the delivered archive. cmp is not part of coreutils. Check awk and cmp in the controller's actual Bash PATH before bootstrap; do not rely on tools available only inside a development shell or the deployment-tools wrapper. Python is supplied in the verified tools closure; it need not be installed beforehand. Invoke Bash explicitly because the script's Nix store shebang may not exist yet:

```sh
for required_command in awk cmp; do
  if ! command -v "$required_command" >/dev/null 2>&1; then
    printf 'STOP: required controller command is unavailable: %s\n' \
      "$required_command" >&2
    exit 1
  fi
done
bash /delivery/deployment-bootstrap /delivery/kun-release.tar.gz \
  /delivery/kun-release.tar.gz.sha256 /secure/cache.pub
mkdir -m 0700 /delivery/unpacked
tar --no-same-owner --no-same-permissions -xzf /delivery/kun-release.tar.gz -C /delivery/unpacked
bundle=/delivery/unpacked/kun-release
awk -F '\t' '{ print $1, $2 }' "$bundle/store-roots"
tools=$(awk -F '\t' '$1 == "tools" { print $2 }' "$bundle/store-roots")
system=$(awk -F '\t' '$1 == "system" { print $2 }' "$bundle/store-roots")
disko=$(awk -F '\t' '$1 == "disko" { print $2 }' "$bundle/store-roots")
installer=$(awk -F '\t' '$1 == "installer" { print $2 }' "$bundle/store-roots")
"$tools/bin/deployment-ops" verify --bundle "$bundle" --cache-public-key /secure/cache.pub
```

Bootstrap checks the archive digest before extraction or packaged code execution. It rejects abnormal tar members, verifies the signed Nix cache recursively, imports the closure, and runs the packaged verifier. The verifier checks the five `store-roots` roles against `manifest.json`; the installer uses the extracted `kexec.tar.gz` from the verified kexec root. Rerun the verify command before each use of an unpacked bundle. Keep the original archive and digest for provenance. If any check fails, stop.

## First installation

Before opening SSH, obtain the target's ED25519 host public key through an authenticated channel and put it in `/secure/known_hosts` for the exact target address. Confirm `/secure/install_key` is the approved login key. Create private aliases without spaces: nixos-anywhere and Nix join SSH options into a string, so a path containing spaces can silently break host-key verification.

```sh
ssh_dir=$(mktemp -d /tmp/kun-ssh.XXXXXXXX)
ln -s /secure/install_key "$ssh_dir/identity"
ln -s /secure/known_hosts "$ssh_dir/known_hosts"
ssh_opts=(-F /dev/null -o BatchMode=yes -o IdentitiesOnly=yes \
  -o StrictHostKeyChecking=yes -o GlobalKnownHostsFile=/dev/null \
  -o UpdateHostKeys=no -o "UserKnownHostsFile=$ssh_dir/known_hosts" \
  -i "$ssh_dir/identity")
ssh "${ssh_opts[@]}" root@192.0.2.10 true
```

Compare `manifest.json` to the approved target, including `site`, `node.name`, `node.targetIdentity`, `network.address`, `ssh.user`, `ssh.port`, `disk.stablePath`, `disk.serial`, and `disk.minimumBytes`. Confirm the preflight below succeeds before running the installer. It checks the exact target identity, stable block device, serial, capacity, absence of the installed site marker, partitions, and disk signatures. This example uses the `test-small-1` inventory values; substitute only values from an approved manifest. A failed or uncertain check means no install.

```sh
ssh "${ssh_opts[@]}" root@192.0.2.10 'sh -s' <<'SH'
set -eu
target_identity=$(cat /etc/kun-deployment-target)
test "$target_identity" = kun-small-1-blank-vm
test ! -e /etc/kun-deployment/site.json
disk=/dev/disk/by-id/virtio-kun-small-1
test -b "$disk"
disk_serial=$(udevadm info --query=property --property=ID_SERIAL --value "$disk")
test "$disk_serial" = kun-small-1
disk_bytes=$(blockdev --getsize64 "$disk")
test "$disk_bytes" -ge 17179869184
disk_names=$(lsblk -nrpo NAME "$disk")
test -n "$disk_names"
test "$(printf '%s\n' "$disk_names" | wc -l)" -eq 1
signatures=$(wipefs -n "$disk")
test -z "$signatures"
SH
```

Set these paths to the exact values in `store-roots`, after verifying the bundle again. The installer uses only the packaged system, disko script and kexec image. Keep the controller's first SSH check and all installer SSH options strict. `--copy-host-keys` preserves the authenticated target host key across kexec and first boot. Ensure the installation login public key is present in a kexec-readable root authorized-keys location, such as `/etc/ssh/authorized_keys.d/root`.

```sh
TMPDIR="$ssh_dir" "$installer/bin/nixos-anywhere" \
  --store-paths "$disko" "$system" --kexec "$bundle/kexec.tar.gz" \
  --build-on local --no-substitute-on-destination --copy-host-keys \
  -i "$ssh_dir/identity" --ssh-port 22 \
  --ssh-option "UserKnownHostsFile=$ssh_dir/known_hosts" \
  --ssh-option GlobalKnownHostsFile=/dev/null \
  --ssh-option StrictHostKeyChecking=yes --ssh-option UpdateHostKeys=no \
  --ssh-option BatchMode=yes root@192.0.2.10
```

After the installed boot, authenticate SSH again. Require `/etc/kun-deployment/release.json` to match the file generated in the verified `$system` root; the archive's `manifest.json` also contains package-only fields. This check rejects missing or empty files and any SSH, read, or comparison failure:

```sh
expected_release=${system:-}/etc/kun-deployment/release.json
if [ -z "${system:-}" ] || [ ! -s "$expected_release" ]; then
  echo 'STOP: verified system release metadata is missing or empty' >&2
  exit 1
fi
if ! (
  set -o pipefail
  ssh "${ssh_opts[@]}" root@192.0.2.10 \
    'test -s /etc/kun-deployment/release.json && cat /etc/kun-deployment/release.json' |
    cmp -s "$expected_release" -
); then
  echo 'STOP: installed release metadata check failed' >&2
  exit 1
fi
```

Compare `site`, `node`, and `targetIdentity` in `/etc/kun-deployment/site.json` with the manifest's `site`, `node.name`, and `node.targetIdentity`, and check its business address and ports against the approved inventory. Require both `readlink -f /run/current-system` and `readlink -f /nix/var/nix/profiles/system` to equal `$system`. Check `systemctl is-active kun.service kun-surrealdb.service`, `/health/ready`, the public status page, and a real business request before admitting upstream traffic. Any missing or empty result, failed SSH/read, or mismatch is STOP; keep upstream isolated. Do not rerun installation against a disk whose state is unknown.

## Compatible update and rollback

Before each switch, verify the destination bundle and compare its `compatibility` object exactly to the currently running package's manifest. This includes schema, `mod::ost`, database engine and RocksDB backend, infrastructure, host module hashes, disk, and network. The installed system and profile must match the recorded current bundle. Confirm the destination system is the verified `system` root in its package. A missing or different compatibility field blocks this procedure.

Arrange an upstream maintenance window and keep business traffic isolated throughout copy, switch, health checks, and business validation. The VM test models this using a controller firewall rule; a site operator uses the site's actual upstream control. The target SSH and status paths remain reachable. From a controller that has imported the destination package, set `system` to its verified system root and `key` to the trusted cache public key. The Python binary below is the one in the verified tools closure; it only percent-encodes the Nix SSH store URL.

```sh
key=$(cat /secure/cache.pub)
uri=$("$tools/bin/python3" - "$key" <<'PY'
import sys, urllib.parse
query = urllib.parse.urlencode({
    "remote-store": "local",
    "remote-program": "nix-daemon --option require-sigs true --option trusted-public-keys " + sys.argv[1],
}, quote_via=urllib.parse.quote)
print("ssh-ng://root@192.0.2.10?" + query)
PY
)
NIX_SSHOPTS="${ssh_opts[*]}" nix copy --to "$uri" "$system"
ssh "${ssh_opts[@]}" root@192.0.2.10 \
  "test -x '$system/bin/switch-to-configuration'"
ssh "${ssh_opts[@]}" root@192.0.2.10 \
  "nix-env -p /nix/var/nix/profiles/system --set '$system' && '$system/bin/switch-to-configuration' switch"
```

The `system` path must match the signed Nix store root, with no shell metacharacters. The target check confirms that system's switch script is available before profile selection. Nix's receiving daemon is scoped to this connection with `require-sigs true` and the authenticated public key; do not disable signature or host-key checks. Check the command's original exit status, both system/profile symlinks, selected generation, service readiness, status, and a real business request. Only then lift upstream isolation. For rollback, verify and select the previous complete bundle and repeat the same native copy/profile/switch sequence. Rollback does **not** restore older database contents; verify records written before and after the update still exist.

If SSH disconnects, a switch fails, or the target state is uncertain, keep upstream isolation. Do not automatically retry, remove isolation, roll back, or erase data. Inspect the running system, system profile, boot generation, Nix store paths, services, and database state locally; decide the next command with an approved operator. There is no maintenance record to delete.

## Incompatible update or disaster recovery

This is a separate approved outage. Keep upstream isolated and stop the application and database. Identify the exact RocksDB data directory from the running module (`/var/lib/kun-surrealdb/data`), confirm the target and any required evidence or backup retention, and verify both services are stopped. Only then may an authorized operator remove that directory and rebuild an empty database by starting the target generation's SurrealDB, module initialization, and KUN services. Verify readiness and real business behavior before restoring traffic. Do not use this destructive path for a compatible update or rollback. Small-2's two-node clear-and-rebuild procedure belongs to its later plan.

## Local gates

From one exact candidate, run `nix flake check path:.`, the `release-contract` check, Python tests, nixfmt and shellcheck. Build `g2-test-image`, then run its same image without a NIC in a fresh private directory:

```sh
image=$(nix build --no-link --print-out-paths path:.#g2-test-image)
run_dir=$(mktemp -d /home/zky/.cache/codex-shell/deployment-002-vm/run.XXXXXXXX)
nix develop path:. --command bash tests/run-g2-local.sh "$image/nixos.qcow2" "$run_dir"
```

Require runner exit zero, `G2_GUEST_EXIT=0`, guest result `exitCode=0`, the full serial log, and the image hash. A built image or QEMU exit alone is not a pass. Preserve disks and logs privately. Then prepare two real signed packages, build the lifecycle driver, and run it in a new driver directory with `XDG_RUNTIME_DIR` and `KUN_LIFECYCLE_DIR` set only for that process. Require driver exit zero, a complete log, and `lifecycle-result.json` with both archive hashes and system paths. These VM tests require local KVM, 80 GiB free on the runtime filesystem, no VM network interface, and no host store/source mount.
