# Synthetic deployment composition only. No credentials and no real inventory.
{ nixpkgs, disko, base, kun, release }:
let
  system = "x86_64-linux";
  pkgs = import nixpkgs { inherit system; };
  lib = pkgs.lib;
  # Reuse the exact KUN artifacts that passed the SurrealKV component check.
  # Copy only the Small-1 executables so PD/TiKV do not enter the node closure.
  binaries = (import (kun + "/environments/deployment/cluster3/components.nix") {
    inherit pkgs;
    inherit (release) artifacts;
  }).binaries;
  runtime = pkgs.runCommand "kun-small-1-runtime" { } ''
    mkdir -p "$out/bin"
    install -m755 ${binaries}/bin/{kun,surreal} "$out/bin/"
  '';
  signed = builtins.path { path = release.ost; name = "kun-small-1-signed-ost.surli"; };
  ost = pkgs.runCommand "kun-small-1-ost" { } ''
    mkdir -p "$out"
    install -m444 ${signed} "$out/order_statistics.surli"
  '';
  provision = pkgs.writeText "kun-small-1-bootstrap.surql" (
    ''DEFINE BUCKET OVERWRITE ost_modules BACKEND "file:${ost}";''
    + "\n"
    + release.definition
    + "\n"
  );
  db = "http://127.0.0.1:8000";
  bootstrap = pkgs.writeShellScript "kun-small-1-bootstrap" ''
    set -eu
    ${pkgs.curl}/bin/curl --fail --silent --show-error --max-time 2 \
      --retry 25 --retry-connrefused --retry-delay 1 ${db}/health >/dev/null
    # This is live provisioning, not bulk import. Validate each statement:
    # /sql can return HTTP 200 even when a statement failed.
    initialized=$(${pkgs.curl}/bin/curl --fail --silent --show-error --max-time 15 \
      -H 'surreal-ns: kun' -H 'surreal-db: kun' -H 'Accept: application/json' \
      --data-binary @${provision} ${db}/sql)
    if ! printf '%s\n' "$initialized" | ${pkgs.jq}/bin/jq -e 'length == 2 and all(.[]; .status == "OK")' >/dev/null; then
      printf '%s\n' "$initialized" >&2
      exit 1
    fi
    actual=$(${pkgs.curl}/bin/curl --fail --silent --show-error --max-time 8 \
      -H 'surreal-ns: kun' -H 'surreal-db: kun' -H 'Accept: application/json' \
      --data-binary 'RETURN array::len(ext::ost::prepare_first_store([[1.0f]]).embeddings) = 1;' \
      ${db}/sql)
    printf '%s\n' "$actual" | ${pkgs.jq}/bin/jq -e 'length == 1 and .[0].status == "OK" and .[0].result == true' >/dev/null
  '';
  node = (import (nixpkgs + "/nixos") {
    inherit system;
    configuration = {
      imports = [
        (disko + "/module.nix")
        (import (base + "/modules/kun") { disk = "/dev/disk/by-id/virtio-kun-small1"; })
      ];
      boot.initrd.availableKernelModules = [ "virtio_pci" "virtio_blk" "virtio_net" ];
      boot.kernelParams = [ "console=ttyS0" "net.ifnames=0" ];
      networking.hostName = "small-1-1";
      networking.interfaces.eth0.useDHCP = true; # restricted controller link only
      networking.interfaces.eth1.ipv4.addresses = [{ address = "192.168.91.1"; prefixLength = 24; }];
      networking.firewall.interfaces.eth1.allowedTCPPorts = [ 10584 ];
      nix.settings.substituters = [ ];
      system.stateVersion = "26.11";
      # A synthetic variant may exercise activation without changing the OST or data format.
      environment.etc = lib.optionalAttrs (release ? labGeneration) {
        "kun-small-1-lab-generation".text = release.labGeneration + "\n";
      };
      systemd.services.kun-database = {
        wantedBy = [ "multi-user.target" ];
        environment = {
          SURREAL_BUCKET_FOLDER_ALLOWLIST = "${ost}";
          SURREAL_CAPS_ALLOW_EXPERIMENTAL = "surrealism";
        };
        serviceConfig = {
          DynamicUser = true;
          StateDirectory = "kun-surreal";
          ExecStart = "${runtime}/bin/surreal start --unauthenticated --bind 127.0.0.1:8000 surrealkv:///var/lib/kun-surreal/db";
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
          ExecStart = bootstrap;
        };
      };
      systemd.services.kun = {
        wantedBy = [ "multi-user.target" ];
        requires = [ "kun-extension.service" ];
        after = [ "kun-extension.service" ];
        environment = {
          KUN_BIND_ADDRESS = "192.168.91.1:10584";
          KUN_SURREAL_ENDPOINT = "127.0.0.1:8000";
          KUN_SURREAL_NAMESPACE = "kun";
          KUN_SURREAL_DATABASE = "kun";
        };
        serviceConfig = {
          DynamicUser = true;
          ExecStart = "${runtime}/bin/kun";
          Restart = "on-failure";
        };
      };
    };
  }).config;
in
assert lib.hasInfix " SIGNER " release.definition && !(lib.hasInfix "UNSIGNED" release.definition);
{
  system = node.system.build.toplevel;
  disk = node.system.build.diskoScript;
}
