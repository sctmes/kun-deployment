{
  inventory,
  releaseMetadata,
  lib,
  pkgs,
  ...
}:

{
  assertions = [
    {
      assertion = inventory.node.system == pkgs.stdenv.hostPlatform.system;
      message = "inventory node system must match the evaluated host platform";
    }
    {
      assertion = inventory.ssh.user == "root";
      message = "the offline installer currently requires the root bootstrap account";
    }
  ];

  networking = {
    hostName = inventory.node.name;
    useDHCP = false;
    defaultGateway = inventory.network.gateway;
    nameservers = inventory.network.nameservers;
    interfaces.${inventory.network.interface}.ipv4.addresses = [
      {
        address = inventory.network.address;
        prefixLength = inventory.network.prefixLength;
      }
    ];
  };

  services.openssh = {
    enable = true;
    settings = {
      KbdInteractiveAuthentication = false;
      PasswordAuthentication = false;
      PermitRootLogin = "prohibit-password";
    };
  };
  users.users.root.openssh.authorizedKeys.keys = [ inventory.ssh.adminPublicKey ];

  services.kun.small = {
    enable = true;
    nodeAddress = inventory.network.address;
    businessAddress = inventory.kun.businessAddress;
    networkInterface = inventory.network.interface;
    inherit (inventory.kun) database namespace ports;
  };

  environment.etc."kun-deployment/site.json".text = builtins.toJSON {
    site = inventory.site;
    node = inventory.node.name;
    targetIdentity = inventory.node.targetIdentity;
    inherit (inventory.kun) businessAddress ports;
  };
  environment.etc."kun-deployment-target".text = inventory.node.targetIdentity + "\n";
  environment.etc."kun-deployment/release.json".text = builtins.toJSON releaseMetadata;

  boot.loader.systemd-boot.enable = true;
  boot.initrd.availableKernelModules = [
    "virtio_pci"
    "virtio_blk"
    "virtio_scsi"
  ];
  boot.loader.efi.canTouchEfiVariables = true;
  system.stateVersion = "25.11";

  nix.settings.experimental-features = [
    "flakes"
    "nix-command"
  ];

  time.timeZone = lib.mkDefault "Asia/Shanghai";
}
