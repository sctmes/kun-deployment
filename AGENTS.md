# Working in the deployment repository

- See [Cluster-3 operations lab](labs/cluster3/README.md) for the manual, disposable rehearsal. Humans and agents use the same pinned entry, starting with `nix run ./labs/cluster3#ops-lab -- list`.
- See [Small-1 operations lab](labs/small-1/README.md) for the independent signed install and upgrade/rollback/reinstall path. Start with `nix run ./labs/small-1#ops-lab -- list`.
- Never use a real site's hosts, disks, credentials or signing key for a lab run. A VM pass is not permission to deploy or a field recovery commitment.
- Keep existing Small-1 delivery and its evidence separate. Don't silently replace a deployed pin, reformat site disks, or publish bundles.
