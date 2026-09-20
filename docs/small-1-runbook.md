# Small-1 offline runbook

Packaging checks do not qualify the installation, update, or rollback commands below. Those lifecycle paths still require separate end-to-end acceptance before use on a site.

The archive SHA-256 is authenticated by the trusted delivery channel; it is not a publisher signature. The cache public key and SSH host key are independently trusted inputs. Keep the cache private key outside the repository, Nix store, archive, and logs.

Build from any directory:

```sh
tools=$(nix build --no-link --print-out-paths path:/path/to/kun-deployment#deployment-tools)
"$tools/bin/deployment-ops" build --flake path:/path/to/kun-deployment --cache-signing-key /secure/cache.sec --cache-public-key /secure/cache.pub --output /delivery/kun-small-1.tar.gz --digest-output /delivery/kun-small-1.tar.gz.sha256 --bootstrap-output /delivery/deployment-bootstrap
```

The three output paths must be distinct regular-file paths. A successful build has validated the archive shape, copied archive digest, and bootstrap before removing its private staging directory. The signing key is external input and is never copied into those outputs. A failed build prints and retains its owned non-secret staging path for diagnosis.

## Packaging checks

Two gates are required against the same source candidate:

```sh
nix build --no-link path:.#checks.x86_64-linux.release-contract
nix build --no-link --print-out-paths path:.#g2-test-image
```

The first command checks fixed inputs and packaged tools; it does not run G2. The second builds a BIOS-bootable QCOW2 test disk, not a site release or a controller installer. After verifying the image hash and disk ownership, import it into the explicitly authorized PVE test VM with 2 CPUs, 4 GiB RAM, QEMU guest agent enabled, and no network interface. Existing VM data must be approved for destruction before replacement. Do not change the PVE host network or other VMs.

Run `/run/current-system/sw/bin/deployment-g2-check` through `qm guest exec` in that VM. Require the guest process to finish with exit code zero, then retrieve `/var/lib/deployment-g2/result.json` and `tests.log` without truncation. A successful outer SSH or `qm` command alone is not a test PASS. Retain the image hash, VM identity, source/tool store paths, complete log, and guest exit code. Keep the test disk for inspection; runtime signing keys are generated and removed by the tests.

The VM runs the same tests as the local focused command:

```sh
nix develop path:. --command python3 -B -m unittest discover -s tests -p 'test_packaging*.py' -v
```

The devShell and test image provide the pinned `KUN_TEST_NIXPKGS` and actual `KUN_TEST_TOOLS` paths. Fixture inputs and outputs are prepared before the VM boots; the guest needs neither network access nor the developer's KUN checkout. Native trust checks and imports into fresh isolated stores still run inside the guest. Fixture results do not replace building and verifying a real Small-1 release archive.

## Bootstrap and lifecycle commands

Transfer the archive, digest, and bootstrap over the authenticated delivery channel. On the prepared x86_64 Linux control host with Nix, Bash, coreutils, tar, gzip, and OpenSSH, run the external bootstrap with the host's Bash; the host does not need deployment tools or Python preinstalled. Use the explicit `bash` invocation because the packaged script's shebang refers to a Nix store interpreter that may not exist before import:

```sh
bash /delivery/deployment-bootstrap /delivery/kun-small-1.tar.gz /delivery/kun-small-1.tar.gz.sha256 /secure/cache.pub
```

Bootstrap checks the whole archive SHA-256 before extraction or packaged execution, rejects abnormal nodes and path escapes, verifies the independently trusted native Nix cache signatures and content, imports every recorded closure, and runs the imported packaged verifier. After it succeeds, extract the already validated archive into an operator-owned directory for the subsequent command and use the imported tool root recorded in `store-roots`. `known_hosts` must be provisioned from an authenticated host key, never fresh `ssh-keyscan` output. Installation checks node identity, stable disk serial, and size before invoking the patched installer:

```sh
mkdir -m 0700 /delivery/unpacked
tar --no-same-owner --no-same-permissions -xzf /delivery/kun-small-1.tar.gz -C /delivery/unpacked
tools=/nix/store/REPLACE-WITH-STORE-ROOTS-TOOLS-PATH
"$tools/bin/deployment-ops" install --bundle /delivery/unpacked/kun-small-1 --cache-public-key /secure/cache.pub --known-hosts /secure/known_hosts --identity-file /secure/install_key --host 192.0.2.10
```

The target must start with `/etc/kun-deployment-target` matching the inventory identity and a separately authenticated SSH host key. Installation uses the packaged system and disko store paths, a local kexec image, and copied SSH host keys. It does not evaluate a flake or fetch dependencies on site. The first installed boot keeps business traffic isolated until the controller confirms the running program, readiness, system profile, and next boot entry and writes the installation record. Repeating `install` on an installed target is rejected before the installer runs.

Host keys authenticate the server; an authorized login public key permits the controller to log in. The pinned kexec image collects root login keys from `/root/.ssh/authorized_keys`, `/root/.ssh/authorized_keys2`, and `/etc/ssh/authorized_keys.d/root`. Provision the installation identity's public key in one of those locations before installation. A custom `AuthorizedKeysFile` can allow the initial login without making that key available after kexec. The installer uses `BatchMode=yes` and does not prompt for a password; keep strict host-key verification enabled when diagnosing a failed reconnection.

Use the same target arguments with `update` or `rollback`. The supplied bundle selects the destination release; rollback requires the old bundle, not the currently installed one. Both commands require matching schema, OST, database, infrastructure, disk, network, and maintenance material. Missing compatibility fields are not treated as compatible.

Each target modification holds a local lock, persists an operation record, and verifies HTTP 503 for business traffic before switching. `/status`, `/status.json`, their resources, and SSH remain available. Success requires an explicit controller acknowledgement before committing the installed record and removing isolation. The previous release record and Nix root remain available. Database state is never rolled back or cleared.

A deterministic activation failure can restore the previous program and boot profile while the controller remains connected; the original command still reports failure. A controller disconnect, uncertain timeout, or target power loss leaves persistent isolation. New updates cannot overwrite the unfinished operation. After checking the recorded target and old/new systems, supply the matching old bundle:

```sh
"$tools/bin/deployment-ops" rollback --recover --bundle /delivery/old/kun-small-1 --cache-public-key /secure/cache.pub --known-hosts /secure/known_hosts --identity-file /secure/install_key --host 192.0.2.10
```

Recovery rechecks the unfinished record and actual system/profile before restoring the old software. It does not restore old database contents. Do not delete the maintenance record or marker to bypass a failed recovery check.

## Local lifecycle acceptance

The native NixOS test driver is built separately from its runtime test. `nix flake check` checks the driver build and static contracts; it does not claim G3–G5 runtime acceptance. The standalone test uses an offline controller VM and a target with separate bootstrap media and a blank production disk. Delivery files are on read-only virtual media; neither VM mounts the host store or source checkout. PVE G2 artifacts are not changed by this test.

From this candidate, with local KVM available and at least 80 GiB free on the chosen runtime filesystem:

```sh
nix develop path:. --command python3 -B -m unittest discover -s tests -p 'test_operations*.py' -v
driver=$(nix build --no-link --print-out-paths path:.#small-1-lifecycle-driver)
nix develop path:. --command python3 -B tests/prepare-lifecycle.py --output /private/new-lifecycle-directory
runtime=/private/new-lifecycle-directory
run_dir=$(mktemp -d /private/d001vm.XXXXXX)
(
  cd "$run_dir"
  XDG_RUNTIME_DIR="$run_dir" KUN_LIFECYCLE_DIR="$runtime" \
    "$driver/bin/nixos-test-driver" --keep-machine-state -o "$run_dir" \
    > "$run_dir/driver.log" 2>&1
)
```

The preparation script requires the pinned KUN checkout at `/home/zky/project/kun`. It captures one immutable source snapshot, uses the existing application build recipe for both fixture revisions, and calls the real release builder twice. Runtime signing keys are removed when preparation exits. SSH keys and VM disks stay private; retain logs and package hashes, and remove the temporary credentials after the test. Never publish a test disk containing host keys.

Use an existing private parent for the short run directory. The driver stores VM state and network sockets under `XDG_RUNTIME_DIR`; `-o` alone does not isolate them. Set that variable only for this process, not globally, and retain the subshell exit code. The controller boots its disk through UEFI and systemd-boot, without a host-store mount or direct host-kernel boot.

For an approved continuation, reuse the recorded archives and read-only media after checking their hashes, source mapping, and target disk state. Do not repeat preparation or unchanged passing tests merely because the driver changed. If the target never started, its recorded blank disk can be reused; otherwise follow the recorded scenario state or stop. Always use a new controller run directory, not a failed controller disk. Test media can contain required private-key copies even after loose key files have been removed; keep the media private.

A change to the packaged deployment tools requires new release archives and affected verification against their recorded tool roots. Retain older PASS results with their original input identities; they do not qualify the new archives. Changes confined to the test driver do not by themselves invalidate product packages.

Require exit code zero plus `lifecycle-result.json` and the full driver log. A driver build, a partial scenario log, or fixture-only tests are not a complete lifecycle PASS. Retain old/new package hashes and software/system identities with the evidence.
