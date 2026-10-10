{
  inputs,
  inventory,
  pkgs,
  testSmall1,
  deploymentTools,
  installer,
  kexec,
  releaseMetadata,
}:
let
  config = testSmall1.config;
  lock = builtins.fromJSON (builtins.readFile ../flake.lock);
  expected = {
    nixpkgs = "567a49d1913ce81ac6e9582e3553dd90a955875f";
    kun = "be072ec5bad2136356ad3922855b23c8fc410aaf";
    disko = "17d08c65c241b1d65b3ddf79e3fac1ddc870b0f6";
    "nixos-anywhere" = "bad98b0685cf47eaeadcaf6787da8b51cf025693";
    "nixos-images" = "aa38dbbdf0e955baef7e03dfc4265ae3fdac4808";
  };
  rootInputs = lock.nodes.${lock.root}.inputs;
  inputNode = name: rootInputs.${name};
  rev = name: lock.nodes.${inputNode name}.locked.rev or null;
  imageNode = lock.nodes.${inputNode "nixos-images"};
  imageNixpkgs = lock.nodes.${imageNode.inputs.nixos-unstable}.locked.rev or null;
in
assert inputs.kun.rev == expected.kun;
assert builtins.all (name: rev name == expected.${name}) (builtins.attrNames expected);
assert imageNixpkgs == "e4b09e47ace7d87de083786b404bf232eb6c89d8";
assert config.disko.devices.disk.system.device == inventory.disk.stablePath;
assert config.services.kun.small.enable;
assert config.services.kun.small.namespace == inventory.kun.namespace;
assert config.services.kun.small.database == inventory.kun.database;
assert releaseMetadata.schemaVersion == 2 && releaseMetadata.topology == "small-1";
assert !(builtins.hasAttr "kun-maintenance-isolation" config.systemd.services);
assert releaseMetadata.software.commit == expected.kun;
assert releaseMetadata.compatibility.disk == inventory.disk;
assert releaseMetadata.compatibility.network == inventory.network;
assert
  releaseMetadata.compatibility.schema.sha256
  == builtins.hashFile "sha256" "${inputs.kun}/crates/kun/src/schema.rs";
assert
  releaseMetadata.compatibility.ost.packageStorePath
  == builtins.unsafeDiscardStringContext "${inputs.kun.packages.x86_64-linux.kun-order-statistics-module
  }";
assert
  releaseMetadata.compatibility.database.packageStorePath
  == builtins.unsafeDiscardStringContext "${inputs.kun.packages.x86_64-linux.surrealdb}";
assert releaseMetadata.compatibility.ost.module == "mod::ost";
assert
  releaseMetadata.compatibility.host.baseSha256 == builtins.hashFile "sha256" ../modules/base.nix;
assert
  releaseMetadata.compatibility.host.diskoSha256 == builtins.hashFile "sha256" ../modules/disko.nix;
pkgs.runCommand "deployment-release-contract"
  {
    nativeBuildInputs = [
      pkgs.python3
      pkgs.gnugrep
    ];
  }
  ''
    python3 -c 'compile(open("${../tools/ops.py}", encoding="utf-8").read(), "ops.py", "exec")'
    ${deploymentTools}/bin/deployment-ops --help >/dev/null
    ! grep -F 'StrictHostKeyChecking=no' ${installer}/libexec/nixos-anywhere/nixos-anywhere.sh
    ! grep -F 'UserKnownHostsFile=/dev/null' ${installer}/libexec/nixos-anywhere/nixos-anywhere.sh
    grep -F 'NIX_SSHOPTS="''${sshArgs[*]}" nix copy' ${installer}/libexec/nixos-anywhere/nixos-anywhere.sh
    test -n ${kexec}
    touch "$out"
  ''
