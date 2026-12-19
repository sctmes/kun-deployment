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
      lib.ningfuHardware = { inventory, nodeName }:
        import ./ningfu-hardware.nix { inherit nixpkgs disko dotfiles inventory nodeName; };
      # Staged only; not an operator install profile.
      lib.ningfuReplication = { inventory, nodeName, runtime }:
        import ./ningfu-hardware.nix {
          inherit nixpkgs disko dotfiles inventory nodeName;
          additionalModules = [ (import (runtime + "/modules/witnessed-replication.nix") { inherit inventory nodeName; }) ];
        };
      lib.ningfuCandidate = { inventory, nodeName, runtime }:
        let reactor = self.lib.reactorForTest runtime; in import ./ningfu-hardware.nix {
          inherit nixpkgs disko dotfiles inventory nodeName;
          additionalModules = [
            (import ./maintenance-login.nix { management = inventory.nodes.${nodeName}.interfaces.management; })
            (import (runtime + "/modules/first-start.nix") { inherit inventory nodeName; })
            (import (runtime + "/modules/witnessed-replication.nix") { inherit inventory nodeName; })
          ] ++ lib.optionals (inventory.nodes.${nodeName}.role == "data") [
            (import (runtime + "/modules/witnessed-business.nix") { runtime = self.lib.payload runtime; })
            (import (runtime + "/modules/witnessed-activation.nix") { inherit inventory nodeName reactor; })
          ];
        };
      lib.ningfuInstallIdentity = name:
        let
          inventory = builtins.fromJSON (builtins.readFile ./ningfu-inventory.json);
          node = inventory.nodes.${name};
          ip = nic: builtins.head (lib.splitString "/" nic.address);
        in lib.concatStringsSep "\t" [
          inventory.site name node.disks.system.byId
          (ip node.interfaces.management) (ip node.interfaces.business)
        ] + "\n";
      lib.bundleRoots = { site, nodeName, runtime }:
        let
          inventory = builtins.fromJSON (builtins.readFile ./ningfu-inventory.json);
          node = if site == "test-small-1" && nodeName == "standalone" then
            import ./small1.nix { inherit nixpkgs disko dotfiles pkgs runtime; payload = self.lib.payload runtime; }
          else if site == inventory.site then
            (self.lib.ningfuCandidate { inherit inventory nodeName runtime; }).config
          else throw "Unknown site or node: ${site}/${nodeName}";
        in pkgs.linkFarm "kun-${site}-${nodeName}-roots" [
          { name = "system"; path = node.system.build.toplevel; }
          { name = "disko"; path = node.system.build.diskoScript; }
          { name = "installer"; path = if site == "test-small-1" then installer else fieldInstaller; }
        ];
      lib.reactorForTest = runtime: import (runtime + "/modules/reactor.nix") { inherit pkgs reactor-src; };
      packages.${system}.default = pkgs.writeShellApplication {
        name = "kun-assemble";
        runtimeInputs = with pkgs; [ coreutils curl gnutar zstd ];
        text = ''
          export KUN_ASSEMBLY_FLAKE=${self}
          export KUN_FIELD_INSTALLER=${./install.sh}
          ${builtins.readFile ./assemble.sh}
        '';
      };
    };
}
