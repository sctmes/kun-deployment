# Synthetic only; do not use this disk or address configuration on site.
{ nixpkgs, disko, pkgs, runtime }:
let
  inherit (import ./kun-runtime.nix { inherit pkgs runtime; }) kun surreal ost lifecycle;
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
