# Source-free assembly experiment

This entry point is separate from the legacy Small-1 packager. It has only
public Nix inputs and builds a **synthetic Small-1** site, not a field bundle.
Do not use the resulting disk configuration on real equipment.

On an x86_64 Linux Nix installation:

```sh
nix --extra-experimental-features 'nix-command flakes' run \
  --no-write-lock-file path:./assembly \
  -- test-small-1 /absolute/path/runtime.tar.zst "$PWD/site.tar.zst"
```

A pinned public HTTPS release asset URL can replace the local archive path.
The archive has three top-level files: `kun`, `order_statistics.surli`,
and `extension.surql`. Build these from the same KUN release on an authorized
build host; the assembly host does not need the KUN checkout. The OST's
runtime registration metadata is separate from the site package policy.

The command needs working Nix and write permission on the output directory.
It does not start SSH, install packages into the host profile, ask for
credentials, or write a target disk. It emits a closure export and a list
of system, disk and installer roots; no site-level key or checksum is
required. The output is published only once it is complete. This prototype
does not define field installation, laptop/WSL2 acceptance or rollback.

## Ningfu node bundles

Use the command from the deployment page to select the site and node. Assembly
needs Nix on x86-64 Linux or WSL2 and network access for public dependencies,
but no GitHub account, no KUN source, and no elevated privileges. Installation
uses the resulting node bundle and does not fetch dependencies.

For the offline installation laptop, have Bash, GNU tar, Zstandard, OpenSSH,
Nix and sudo available before leaving. Boot the target with stock NixOS install
media in UEFI mode, give the LiveCD its assigned static IP, and put the laptop
on the same subnet. Set the LiveCD's temporary nixos password locally.
No manual host fingerprint or known_hosts file is required. The installer uses a
temporary trust-on-first-use record on the onsite LAN and discards it after
the run. Create the maintenance key on the laptop if needed; the private key
stays on the laptop. Only its public key is installed.

```sh
tar --zstd -xOf NODE.tar.zst install.sh > install.sh
bash install.sh NODE.tar.zst LIVECD_IP NODE OPERATOR_PUBLIC_KEY
```

The installer shows the configured system disk and asks for the node name.
It erases the configured system disk, not a guessed drive or the replica
disk. It does not reboot the machine. Power off, remove the installer media,
and cold boot from the configured SSD.

The data nodes' replica disks must be prepared separately and intentionally.
Work from the management LAN after verifying local admin access. The sealed
site inventory supplies disk identifiers; never enter a replacement ID.
Once the designated replica volumes have been cleared and the previous
service endpoint is confirmed inactive, run `kun-first-start prepare NODE`
on both data nodes and `kun-first-start prepare` on the witness. Run
`kun-first-start seed server-01` only on server-01 and wait until the peer
replica is UpToDate. Run `kun-first-start activate` on both data nodes.
The witness never runs KUN. Publish the VIP only on the ready data node
after confirming the old endpoint is isolated: `systemctl start kun-vip`.
The VIP is not published automatically on boot.
