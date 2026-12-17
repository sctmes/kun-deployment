# Synthetic only; do not use this disk or address configuration on site.
{ nixpkgs, disko, pkgs, runtime }:
let
  kun = pkgs.runCommand "kun-prebuilt-runtime" { nativeBuildInputs = [ pkgs.patchelf ]; } ''
    install -Dm755 ${runtime}/kun "$out/bin/kun"
    patchelf --set-interpreter ${pkgs.stdenv.cc.bintools.dynamicLinker} \
      --set-rpath ${pkgs.lib.makeLibraryPath [ pkgs.glibc pkgs.stdenv.cc.cc.lib ]} "$out/bin/kun"
  '';
  surreal = pkgs.stdenvNoCC.mkDerivation {
    pname = "kun-surrealdb";
    version = "4.0.2";
    src = pkgs.fetchurl {
      url = "https://github.com/surrealdb/surrealdb/releases/download/v4.0.2/surreal-v4.0.2.linux-amd64.tgz";
      sha256 = "e68d53a556a2ab6cfdba2a91caefc9914de9d4f851af969a234ecbd380c77f8c";
    };
    nativeBuildInputs = [ pkgs.autoPatchelfHook ];
    buildInputs = [ pkgs.stdenv.cc.cc.lib ];
    dontUnpack = true;
    installPhase = ''
      tar --no-same-owner -xf "$src"
      install -Dm755 surreal "$out/bin/surreal"
    '';
  };
  ost = pkgs.runCommand "kun-prebuilt-ost" { } ''
    install -Dm444 ${runtime}/order_statistics.surli "$out/order_statistics.surli"
  '';
  sql = pkgs.writeText "kun-init.surql" (
    ''DEFINE BUCKET OVERWRITE ost_modules BACKEND "file:${ost}";''
    + "\n"
    # The release artifact carries its Docker import preamble. This NixOS
    # service already defines the bucket against the installed OST path.
    + (pkgs.lib.concatStringsSep "\n" (builtins.filter (
      line:
      let statement = pkgs.lib.removePrefix " " line;
      in statement != "OPTION IMPORT;"
        && statement != ''DEFINE BUCKET OVERWRITE ost_modules BACKEND "file:/modules";''
    ) (pkgs.lib.splitString "\n" (builtins.readFile (runtime + "/extension.surql")))))
    + "\n"
  );
  lifecycle = pkgs.writeShellScript "kun-init" ''
    set -eu
    db=http://127.0.0.1:8000
    ${pkgs.curl}/bin/curl -fsS --max-time 2 --retry 25 --retry-connrefused --retry-delay 1 "$db/health" >/dev/null
    query() {
      ${pkgs.curl}/bin/curl -fsS --max-time 15 -H 'surreal-ns: kun' -H 'surreal-db: kun' \
        -H 'Accept: application/json' --data-binary "$1" "$db/sql"
    }
    query @${sql} | ${pkgs.jq}/bin/jq -e 'length == 2 and all(.[]; .status == "OK")' >/dev/null
    query 'RETURN array::len(ext::ost::prepare_first_store([[1.0f]]).embeddings) = 1;' \
      | ${pkgs.jq}/bin/jq -e 'length == 1 and .[0].status == "OK" and .[0].result == true' >/dev/null
  '';
in (nixpkgs.lib.nixosSystem {
  system = "x86_64-linux";
  specialArgs.inventory.disk.stablePath = "/dev/disk/by-id/virtio-kun-small1";
  modules = [
    disko.nixosModules.disko
    ./disko.nix
    {
      boot.loader.systemd-boot.enable = true;
      boot.loader.efi.canTouchEfiVariables = true;
      boot.initrd.availableKernelModules = [ "virtio_pci" "virtio_blk" "virtio_net" ];
      boot.kernelParams = [ "console=ttyS0" "net.ifnames=0" ];
      networking.hostName = "small-1-assembly";
      networking.useDHCP = false;
      networking.interfaces.eth0.ipv4.addresses = [{ address = "192.0.2.10"; prefixLength = 24; }];
      networking.firewall.allowedTCPPorts = [ 10584 ];
      nix.settings.substituters = [ ];
      system.stateVersion = "26.11";
      systemd.services.kun-database = {
        wantedBy = [ "multi-user.target" ];
        environment = {
          SURREAL_BUCKET_FOLDER_ALLOWLIST = "${ost}";
          SURREAL_CAPS_ALLOW_EXPERIMENTAL = "surrealism";
        };
        serviceConfig = {
          DynamicUser = true;
          StateDirectory = "kun-surreal";
          ExecStart = "${surreal}/bin/surreal start --unauthenticated --bind 127.0.0.1:8000 surrealkv:///var/lib/kun-surreal/db";
          Restart = "on-failure";
        };
      };
      systemd.services.kun-extension = {
        requires = [ "kun-database.service" ];
        after = [ "kun-database.service" ];
        serviceConfig = {
          DynamicUser = true;
          Type = "oneshot";
          RemainAfterExit = true;
          ExecStart = lifecycle;
        };
      };
      systemd.services.kun = {
        wantedBy = [ "multi-user.target" ];
        requires = [ "kun-extension.service" ];
        after = [ "kun-extension.service" ];
        environment = {
          KUN_BIND_ADDRESS = "192.0.2.10:10584";
          KUN_SURREAL_ENDPOINT = "127.0.0.1:8000";
          KUN_SURREAL_NAMESPACE = "kun";
          KUN_SURREAL_DATABASE = "kun";
        };
        serviceConfig = {
          DynamicUser = true;
          ExecStart = "${kun}/bin/kun";
          Restart = "on-failure";
        };
      };
    }
  ];
}).config
