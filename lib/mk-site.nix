{ inputs }:

{
  inventory,
  releaseMetadata,
  kunPackage ? null,
}:

inputs.nixpkgs.lib.nixosSystem {
  system = "x86_64-linux";
  specialArgs = {
    inherit inputs inventory releaseMetadata;
  };
  modules = [
    inputs.disko.nixosModules.disko
    inputs.kun.nixosModules.kun-small
    ../modules/base.nix
    ../modules/disko.nix
    ../modules/maintenance.nix
    (
      { lib, ... }:
      lib.mkIf (kunPackage != null) {
        systemd.services.kun.serviceConfig.ExecStart = lib.mkForce "${kunPackage}/bin/kun";
      }
    )
  ];
}
