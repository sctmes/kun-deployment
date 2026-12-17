{
  description = "Source-free KUN site assembly";
  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/567a49d1913ce81ac6e9582e3553dd90a955875f";
    disko = {
      url = "github:nix-community/disko/17d08c65c241b1d65b3ddf79e3fac1ddc870b0f6";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    nixos-anywhere = {
      url = "github:nix-community/nixos-anywhere/bad98b0685cf47eaeadcaf6787da8b51cf025693";
      inputs.nixpkgs.follows = "nixpkgs";
      inputs.disko.follows = "disko";
    };
  };
  outputs = { self, nixpkgs, disko, nixos-anywhere }:
    let
      system = "x86_64-linux";
      pkgs = import nixpkgs { inherit system; };
      installer = nixos-anywhere.packages.${system}.nixos-anywhere.overrideAttrs (old: {
        patches = (old.patches or [ ]) ++ [ ./strict-host-key.patch ];
      });
      inherit (pkgs) lib;
    in {
      lib.ningfuHardware = { inventory, nodeName }:
        import ./ningfu-hardware.nix { inherit nixpkgs disko inventory nodeName; };
      # Staged only; not an operator install profile.
      lib.ningfuReplication = { inventory, nodeName }:
        import ./ningfu-hardware.nix {
          inherit nixpkgs disko inventory nodeName;
          additionalModules = [ (import ./witnessed-replication.nix { inherit inventory nodeName; }) ];
        };
      lib.ningfuCandidate = { inventory, nodeName, runtime }:
        import ./ningfu-hardware.nix {
          inherit nixpkgs disko inventory nodeName;
          additionalModules = [
            (import ./witnessed-replication.nix { inherit inventory nodeName; })
          ] ++ lib.optional (inventory.nodes.${nodeName}.role == "data")
            (import ./witnessed-business.nix { inherit runtime; });
        };
      lib.small1 = runtime:
        let node = import ./small1.nix { inherit nixpkgs disko pkgs runtime; };
        in pkgs.linkFarm "kun-small1-assembly-roots" [
          { name = "system"; path = node.system.build.toplevel; }
          { name = "disko"; path = node.system.build.diskoScript; }
          { name = "installer"; path = installer; }
        ];
      packages.${system}.default = pkgs.writeShellApplication {
        name = "kun-assemble";
        runtimeInputs = with pkgs; [ coreutils curl gnutar zstd ];
        text = ''
          export KUN_ASSEMBLY_FLAKE=${self}
          ${builtins.readFile ./assemble.sh}
        '';
      };
    };
}
