{
  description = "KUN Cluster-3 disposable offline rehearsal";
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
    kun = {
      url = "git+ssh://git@github.com/sctmes/kun.git?ref=feat/issue-22-offline-deployment&rev=e7984a0e3d6aab6d7e32fb23900d833215bde891";
      flake = false;
    };
  };
  outputs = { self, nixpkgs, disko, nixos-anywhere, kun }:
    let
      system = "x86_64-linux";
      pkgs = import nixpkgs { inherit system; };
      strictInstaller = nixos-anywhere.packages.${system}.nixos-anywhere.overrideAttrs (old: {
        patches = (old.patches or [ ]) ++ [ ../../tools/nixos-anywhere-strict-host-key.patch ];
      });
      stockLive = (pkgs.nixos [
        "${nixpkgs}/nixos/modules/installer/cd-dvd/installation-cd-minimal.nix"
      ]).config.system.build.isoImage;
      testDriverConfig = pkgs.writeText "kun-cluster3-test-driver.json" (builtins.toJSON {
        vms = { };
        containers = { };
        vlans = [ 1 ];
        global_timeout = 1200;
        enable_ssh_backdoor = false;
        test_script = "${self}/driver.py";
      });
      app = pkgs.writeShellApplication {
        name = "ops-lab";
        runtimeInputs = with pkgs; [
          bash coreutils gawk gnugrep git jq nix openssh
        ];
        text = ''
          export KUN_LAB_SOURCE="${self}"
          export KUN_LAB_STOCK_ISO="${builtins.unsafeDiscardStringContext (toString stockLive)}"
          export KUN_LAB_NIXPKGS="${nixpkgs}"
          export KUN_LAB_DISKO="${disko}"
          export KUN_LAB_KUN="${kun}"
          export KUN_LAB_KUN_REV="${kun.rev}"
          export KUN_LAB_DRIVER="${pkgs.nixos-test-driver.override { qemu_pkg = pkgs.qemu_test; }}/bin/nixos-test-driver"
          export KUN_LAB_DRIVER_CONFIG="${testDriverConfig}"
          export KUN_LAB_QEMU="${pkgs.qemu_test}/bin"
          export KUN_LAB_SSHPASS="${pkgs.sshpass}/bin/sshpass"
          export KUN_LAB_INSTALLER="${strictInstaller}/bin/nixos-anywhere"
          export KUN_LAB_OPENSSL="${pkgs.openssl}/bin/openssl"
          export KUN_LAB_BSDTAR="${pkgs.libarchive}/bin/bsdtar"
          ${builtins.readFile ./ops-lab.sh}
        '';
      };
    in {
      packages.${system}.stock-live = stockLive;
      apps.${system}.ops-lab = { type = "app"; program = "${app}/bin/ops-lab"; };
    };
}
