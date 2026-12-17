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

## Ningfu installation baseline (evaluation only)

`lib.ningfuHardware` takes the site inventory and a node name. It declares
the SSD-only install layout and fixed interface addresses. It does not
configure the HDD/data replica, witness arbitration, VIP, routing, KUN or
maintenance access, and is not exposed by `kun-assemble` or Pages. Do not
apply it to a field server.
