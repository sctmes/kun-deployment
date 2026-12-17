# Replication and firewall. Initialising backing volumes and enrolling
# replication are separate explicit operations, not effects of installation.
{ inventory, nodeName }:
{ lib, config, ... }:
let
  node = inventory.nodes.${nodeName};
  resource = import ./witness-resource.nix { inherit lib inventory; };
in {
  boot.extraModulePackages = [ config.boot.kernelPackages.drbd ];
  systemd.services.drbd.wantedBy = lib.mkForce [ ];
  services.drbd = {
    enable = true;
    config = "global { usage-count no; }\n" + resource;
  };
  networking.firewall.interfaces.${node.interfaces.business.name}.allowedTCPPorts = [ 7789 ];
}
