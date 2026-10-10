# kun-deployment

KUN site inventory, base host/disk configuration, and signed offline delivery for a single-node Small-1 RocksDB deployment. The KUN repository supplies the versioned application, database module, and runtime configuration.

The v2 `kun-release` package contains one Small-1 system and disko script, a strict-host-key nixos-anywhere installer, a kexec image, and build/verify tools. First installation uses the packaged native installer. Compatible updates and rollback use verified Nix closures, the system profile, and `switch-to-configuration switch`. Database writes survive software rollback. An incompatible rebuild requires an independently approved outage and manual clearing of the data directory.

See the [Small-1 offline runbook](docs/small-1-runbook.md) for the trust boundary, exact commands, failure handling, and local gates. G2 runs the packaging tests in a no-network local QEMU image. The final signed packages must also pass the separate offline lifecycle VM; building the test driver does not run that test. Production operation requires target-specific authorization.
