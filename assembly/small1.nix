# Synthetic only; do not use this disk or address configuration on site.
{ nixpkgs, disko, dotfiles, pkgs, runtime, payload }:
(nixpkgs.lib.nixosSystem {
  system = "x86_64-linux";
  modules = [
    (import (runtime + "/modules/small1.nix") { runtime = payload; bindAddress = "192.0.2.10:10584"; })
    disko.nixosModules.disko
    (import (dotfiles + "/modules/kun/hardware.nix") { disk = "/dev/disk/by-id/virtio-kun-small1"; })
    {
      boot.initrd.availableKernelModules = [ "virtio_pci" "virtio_blk" "virtio_net" ];
      boot.kernelParams = [ "console=ttyS0" "net.ifnames=0" ];
      services.openssh.enable = false;
      networking.hostName = "small-1-assembly";
      networking.useDHCP = false;
      networking.interfaces.eth0.ipv4.addresses = [{ address = "192.0.2.10"; prefixLength = 24; }];
      networking.firewall.allowedTCPPorts = [ 10584 ];
      nix.settings.substituters = [ ];
      system.stateVersion = "26.11";

    }
  ];
}).config
