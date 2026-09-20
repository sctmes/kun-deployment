{
  description = "KUN offline site deployment";
  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/567a49d1913ce81ac6e9582e3553dd90a955875f";
    kun.url = "git+file:///home/zky/project/kun?rev=df804fe93b1ed6719031d43601ecc70f835a7dc2";
    disko = {
      url = "github:nix-community/disko/17d08c65c241b1d65b3ddf79e3fac1ddc870b0f6";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    nixos-anywhere = {
      url = "github:nix-community/nixos-anywhere/bad98b0685cf47eaeadcaf6787da8b51cf025693";
      inputs.nixpkgs.follows = "nixpkgs";
      inputs.disko.follows = "disko";
    };
    nixos-images.url = "github:nix-community/nixos-images/aa38dbbdf0e955baef7e03dfc4265ae3fdac4808";
  };
  outputs =
    inputs@{ nixpkgs, ... }:
    let
      system = "x86_64-linux";
      pkgs = import nixpkgs { inherit system; };
      inventory = import ./sites/test-small-1.nix;
      mkSite = import ./lib/mk-site.nix { inherit inputs; };
      testSmall1 = mkSite { inherit inventory releaseMetadata; };
      kunPackages = inputs.kun.packages.${system};
      packageMaterial = package: {
        name = package.pname;
        version = package.version;
        storePath = builtins.unsafeDiscardStringContext "${package}";
      };
      installer = inputs.nixos-anywhere.packages.${system}.nixos-anywhere.overrideAttrs (old: {
        patches = (old.patches or [ ]) ++ [ ./tools/nixos-anywhere-strict-host-key.patch ];
      });
      kexec = inputs.nixos-images.packages.${system}.kexec-installer-nixos-unstable-noninteractive;
      deploymentTools = pkgs.stdenvNoCC.mkDerivation {
        pname = "kun-deployment-tools";
        version = "1";
        src = ./tools;
        nativeBuildInputs = [ pkgs.makeWrapper ];
        installPhase = ''
          mkdir -p "$out/bin" "$out/share/kun-deployment"
          install -m 0555 ops.py "$out/share/kun-deployment/ops.py"
          install -m 0555 bootstrap.sh "$out/bin/deployment-bootstrap"
          makeWrapper ${pkgs.python3}/bin/python3 "$out/bin/deployment-ops" --add-flags "$out/share/kun-deployment/ops.py" --prefix PATH : ${
            pkgs.lib.makeBinPath [
              pkgs.coreutils
              pkgs.gnutar
              pkgs.gzip
              pkgs.nix
              pkgs.openssh
            ]
          }
        '';
      };
      packagingFixtures = import ./tests/packaging-fixtures.nix { inherit pkgs; };
      infrastructure = {
        nixpkgs = inputs.nixpkgs.rev;
        disko = inputs.disko.rev;
        nixosAnywhere = inputs.nixos-anywhere.rev;
        nixosImages = inputs.nixos-images.rev;
        nixosImagesNixpkgs = inputs.nixos-images.inputs.nixos-unstable.rev;
      };
      mkMetadata = inventory: kunPackage: commit: {
        schemaVersion = 1;
        site = inventory.site;
        node = inventory.node;
        inherit (inventory) disk network ssh;
        software = {
          version = kunPackage.version;
          inherit commit;
          packages = {
            kun = packageMaterial kunPackage;
            surrealdb = packageMaterial kunPackages.surrealdb;
            orderStatistics = packageMaterial kunPackages.kun-order-statistics-module;
            status = packageMaterial kunPackages.kun-status;
          };
        };
        inherit infrastructure;
        compatibility = {
          schema = {
            sourcePath = "crates/kun/src/schema.rs";
            sha256 = builtins.hashFile "sha256" "${inputs.kun}/crates/kun/src/schema.rs";
          };
          ost = {
            sourcePath = "extensions/order_statistics_module";
            manifestSha256 = builtins.hashFile "sha256" "${inputs.kun}/extensions/order_statistics_module/surrealism.toml";
            module = "mod::ost";
            packageStorePath = builtins.unsafeDiscardStringContext "${kunPackages.kun-order-statistics-module}";
            version = kunPackages.kun-order-statistics-module.version;
          };
          database = {
            engine = "surrealdb";
            version = kunPackages.surrealdb.version;
            packageStorePath = builtins.unsafeDiscardStringContext "${kunPackages.surrealdb}";
            backend = "rocksdb";
            inherit (inventory.kun) namespace database;
          };
          infrastructure = infrastructure // {
            inherit system;
          };
          disk = inventory.disk;
          network = inventory.network;
          maintenance = {
            sourcePath = "modules/maintenance.nix";
            sha256 = builtins.hashFile "sha256" ./modules/maintenance.nix;
            targetSha256 = builtins.hashFile "sha256" ./tools/target.py;
            baseSha256 = builtins.hashFile "sha256" ./modules/base.nix;
            diskoSha256 = builtins.hashFile "sha256" ./modules/disko.nix;
            runtime = inventory.kun;
          };
        };
      };
      releaseMetadata = mkMetadata inventory kunPackages.kun inputs.kun.rev;
      lifecycleDriver = import ./tests/lifecycle-driver.nix {
        inherit nixpkgs pkgs inventory;
        kunSource = inputs.kun;
      };
      mkRelease =
        {
          inventory,
          applicationSource ? null,
          applicationCommit ? inputs.kun.rev,
        }:
        let
          source =
            if applicationSource == null then
              null
            else
              /. + builtins.unsafeDiscardStringContext applicationSource;
          kunPackage =
            if applicationSource == null then
              kunPackages.kun
            else
              assert builtins.readFile (source + "/Cargo.lock") == builtins.readFile "${inputs.kun}/Cargo.lock";
              kunPackages.kun.overrideAttrs (_: {
                src = pkgs.lib.fileset.toSource {
                  root = source;
                  fileset = pkgs.lib.fileset.unions [
                    (source + "/Cargo.toml")
                    (source + "/Cargo.lock")
                    (source + "/crates/ikun")
                    (source + "/crates/kun")
                  ];
                };
              });
          metadata = mkMetadata inventory kunPackage applicationCommit;
          site = mkSite {
            inherit inventory kunPackage;
            releaseMetadata = metadata;
          };
        in
        {
          deploymentManifests.test-small-1 = metadata;
          packages.${system} = {
            deployment-tools = deploymentTools;
            nixos-anywhere-strict = installer;
            kexec-installer = kexec;
            test-small-1-system = site.config.system.build.toplevel;
            test-small-1-disko = site.config.system.build.diskoScriptNoDeps;
          };
        };
    in
    {
      lib = { inherit mkSite mkRelease; };
      nixosConfigurations.test-small-1 = testSmall1;
      deploymentManifests.test-small-1 = releaseMetadata;
      packages.${system} = {
        small-1-lifecycle-driver = lifecycleDriver;
        deployment-tools = deploymentTools;
        nixos-anywhere-strict = installer;
        kexec-installer = kexec;
        test-small-1-system = testSmall1.config.system.build.toplevel;
        test-small-1-disko = testSmall1.config.system.build.diskoScriptNoDeps;
        g2-test-image = import ./tests/g2-test-image.nix {
          inherit
            nixpkgs
            pkgs
            deploymentTools
            packagingFixtures
            ;
        };
        default = deploymentTools;
      };
      checks.${system} = {
        release-contract = import ./tests/release-contract.nix {
          inherit
            inputs
            inventory
            pkgs
            testSmall1
            deploymentTools
            installer
            kexec
            releaseMetadata
            ;
        };
        small-1-lifecycle-driver-build = lifecycleDriver;
      };
      formatter.${system} = pkgs.nixfmt-rfc-style;
      devShells.${system}.default = pkgs.mkShellNoCC {
        packages = [
          pkgs.nixfmt-rfc-style
          pkgs.python3
          pkgs.shellcheck
          pkgs.openssh
          pkgs.e2fsprogs
          pkgs.qemu_test
          deploymentTools
        ];
        KUN_TEST_NIXPKGS = nixpkgs.outPath;
        KUN_TEST_TOOLS = deploymentTools;
      };
    };
}
