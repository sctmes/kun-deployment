# Staged unit and firewall only. Initialising backing volumes and starting
# replication are separate explicit operations, not effects of installation.
{ inventory, nodeName }:
{ pkgs, lib, config, ... }:
let
  node = inventory.nodes.${nodeName};
  resource = import ./witness-resource.nix { inherit lib inventory; };
in {
  boot.extraModulePackages = [ config.boot.kernelPackages.drbd ];
  services.drbd = {
    enable = true;
    config = "global { usage-count no; }\n" + resource;
  };
  systemd.services.drbd.wantedBy = lib.mkForce [ ];
  networking.firewall.interfaces.${node.interfaces.business.name}.allowedTCPPorts = [ 7789 ];
}
