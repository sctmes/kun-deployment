# Installation baseline only: no KUN, DRBD, SSH credentials, or VIP.
{ nixpkgs, disko, inventory, nodeName, additionalModules ? [ ] }:
let
  lib = nixpkgs.lib;
  node = inventory.nodes.${nodeName} or (throw "Unknown Ningfu node: ${nodeName}");
  disk = node.disks.system.byId;
  interfaces = lib.mapAttrs' (_: nic:
    let parts = lib.splitString "/" nic.address;
    in lib.nameValuePair nic.name {
      mtu = nic.mtu;
      ipv4.addresses = [{
        address = builtins.elemAt parts 0;
        prefixLength = lib.toInt (builtins.elemAt parts 1);
      }];
    }
  ) node.interfaces;
in
assert lib.hasPrefix "/dev/disk/by-id/" disk;
nixpkgs.lib.nixosSystem {
  system = "x86_64-linux";
  specialArgs.inventory.disk.stablePath = disk;
  modules = [
    disko.nixosModules.disko
    ./disko.nix
    {
      boot.loader.systemd-boot.enable = true;
      boot.loader.efi.canTouchEfiVariables = true;
      boot.initrd.availableKernelModules = [ "megaraid_sas" "ahci" "nvme" "virtio_blk" "virtio_pci" ];
      networking.hostName = nodeName;
      networking.useDHCP = false;
      services.openssh = {
        enable = true;
        openFirewall = false;
        settings = { PasswordAuthentication = false; KbdInteractiveAuthentication = false; PermitRootLogin = "prohibit-password"; };
        authorizedKeysFiles = [ "/etc/ssh/authorized_keys.d/%u" ];
      };
      networking.firewall.interfaces.${node.interfaces.management.name}.allowedTCPPorts = [ 22 ];
      networking.interfaces = interfaces;
      system.stateVersion = "26.11";
    }
  ] ++ additionalModules;
}
