# Small-1 disposable offline lab

Run by hand on x86-64 Linux with KVM. Humans and agents use the same entry.
It creates new virtual disks, never opens a real site's inventory, and does
not grant deployment approval or qualify a recovery SLA.

```sh
nix run ./labs/small-1#ops-lab -- list
iso=$(nix build ./labs/small-1#stock-live --no-link --print-out-paths)
nix run --offline ./labs/small-1#ops-lab -- run "$small1" "$ims" "$iso" "$new_results_dir"
```

Use a durable private results filesystem with room for two guest disks and
the handoffs. The results directory must not exist. Keep results private:
the VM disks and installation support files hold disposable credentials.

## Inputs and acceptance

- `small1` is an authenticated lab handoff containing `fixed-bundle`,
  `fixed-roots`, `fixed-trust.pub` and the equivalent `upgrade-bundle`,
  `upgrade-roots`, `upgrade-trust.pub`. The roots and public keys must come
  from the authorized lab builder independently of the cache they validate.
  Both packages use the same disk plan, database, KUN executable, and signed
  OST. The upgrade closure adds `labGeneration = "upgrade-b"` only.
- `ims` is the signed handoff from the adjacent Cluster-3 lab, used here
  only to boot the independent iKUN client. Do not substitute a real client.
- The release composer is this flake's `lib.install release`. Provide the
  exact pinned KUN release artifact directory, an upstream SSH-signed OST
  file and its canonical signed SurrealQL definition as `artifacts`, `ost`
  and `definition`. Build its two outputs, `system` and `disk`. Use KUN's
  pinned `environments/deployment/cluster3/package.sh export` to export and
  recursively sign each pair; keep all signing private keys outside the repo,
  Nix store, handoff, and logs. Never substitute unsigned OST or cache data.

Check both the driver exit code and the final `PASS` lines in
`scenario.log`. The sequence tests stock LiveCD install, strict SSH host
verification, independent UEFI boot, KUN reachable from iKUN while SurrealDB
is not reachable on the LAN, Store/Predict/Remove, cold reboot, compatible
boot-generation upgrade and rollback without database rollback, and a
same-disk reinstall that discards the old synthetic data. Fresh registration
and prediction must work after reinstall.

This does not test the older key-based site runbook, interrupted activation
recovery, schema migrations, production signing governance, or real hardware.
