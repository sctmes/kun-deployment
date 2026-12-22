{
  description = "Source-free KUN site assembly";
  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/567a49d1913ce81ac6e9582e3553dd90a955875f";
    dotfiles = {
      url = "github:sctmes/dotfiles/35adfe1a439af6ee6ac912afec7da7ecfba56b92";
      flake = false;
    };
    reactor-src = {
      url = "github:LINBIT/drbd-reactor/21f8d5705a037e6c160fcc07c6fcad81bc0b06f1";
      flake = false;
    };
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
  outputs = { self, nixpkgs, disko, nixos-anywhere, reactor-src, dotfiles }:
    let
      system = "x86_64-linux";
      pkgs = import nixpkgs { inherit system; };
      installer = nixos-anywhere.packages.${system}.nixos-anywhere.overrideAttrs (old: {
        patches = (old.patches or [ ]) ++ [ ./strict-host-key.patch ];
      });
      fieldInstaller = pkgs.symlinkJoin {
        name = "kun-field-installer";
        paths = [ installer pkgs.sshpass pkgs.mkpasswd ];
      };
      inherit (pkgs) lib;
    in {
      # Keep the executable payload's store identity independent of deployment modules.
      lib.payload = runtime: builtins.path {
        path = runtime;
        name = "kun-runtime-input";
        filter = path: type: type != "directory" || builtins.baseNameOf path != "modules";
      };
      lib.ningfuCandidate = { inventory, nodeName, runtime }:
        let reactor = self.lib.reactorForTest runtime; in import ./ningfu-hardware.nix {
          inherit nixpkgs disko dotfiles inventory nodeName;
          additionalModules = [
            (import ./maintenance-login.nix {
              management = inventory.nodes.${nodeName}.interfaces.management;
              bastion = inventory.maintenanceBastion or null;
            })
            (import (runtime + "/modules/first-start.nix") { inherit inventory nodeName; })
            (import (runtime + "/modules/witnessed-replication.nix") { inherit inventory nodeName; })
          ] ++ lib.optionals (inventory.nodes.${nodeName}.role == "data") [
            (import (runtime + "/modules/witnessed-business.nix") { runtime = self.lib.payload runtime; })
            (import (runtime + "/modules/witnessed-activation.nix") { inherit inventory nodeName reactor; })
          ];
        };
      lib.bundleRoots = { site, runtime }:
        let
          inventory = builtins.fromJSON (builtins.readFile ./ningfu-inventory.json);
          synthetic = site == "test-small-1";
          nodes =
            if synthetic then {
              standalone = {
                config = import ./small1.nix { inherit nixpkgs disko dotfiles pkgs runtime; payload = self.lib.payload runtime; };
              };
            } else if site == inventory.site then
              lib.mapAttrs (nodeName: node: {
                config = (self.lib.ningfuCandidate { inherit inventory nodeName runtime; }).config;
                identity = pkgs.writeText "kun-${nodeName}-identity.tsv" (
                  lib.concatStringsSep "\t" [
                    (builtins.head (lib.splitString "/" node.interfaces.business.address))
                    node.disks.system.byId
                    (node.disks.data.byId or "")
                  ] + "\n"
                );
              }) inventory.nodes
            else throw "Unknown site: ${site}";
        in pkgs.linkFarm "kun-${site}-roots" (
          lib.concatLists (lib.mapAttrsToList (name: node: [
            { name = "${name}/system"; path = node.config.system.build.toplevel; }
            { name = "${name}/disko"; path = node.config.system.build.diskoScript; }
          ] ++ lib.optional (!synthetic && (inventory.nodes.${name}.disks ? data)) {
            name = "${name}/fresh-disko";
            path = import ./fresh-disko.nix {
              inherit pkgs;
              systemDisk = inventory.nodes.${name}.disks.system.byId;
              dataDisk = inventory.nodes.${name}.disks.data.byId;
              disko = node.config.system.build.diskoScript;
            };
          } ++ lib.optional (!synthetic) {
            name = "${name}/identity.tsv"; path = node.identity;
          }) nodes) ++ [
            { name = "installer"; path = if synthetic then installer else fieldInstaller; }
          ] ++ lib.optionals (!synthetic) [
            { name = "install.sh"; path = ./install.sh; }
            {
              name = "site.tsv";
              path = pkgs.writeText "kun-site.tsv" (
                lib.concatStringsSep "\t" [
                  inventory.site
                  (inventory.displayName or inventory.site)
                  (toString (inventory.deliveryRevision or 1))
                ] + "\n"
              );
            }
          ]
        );
      lib.reactorForTest = runtime: import (runtime + "/modules/reactor.nix") { inherit pkgs reactor-src; };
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
