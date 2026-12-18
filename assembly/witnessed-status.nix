{ inventory, nodeName }:
{ lib, pkgs, ... }:
let
  nodes = builtins.attrNames inventory.nodes;
  idOf = name: toString (lib.lists.findFirstIndex (x: x == name) 0 nodes);
  peer = lib.findFirst (name: name != nodeName && inventory.nodes.${name}.role == "data") null nodes;
  witness = lib.findFirst (name: inventory.nodes.${name}.role == "witness") null nodes;
  business = inventory.nodes.${nodeName}.interfaces.business.name;
  vip = builtins.head (lib.splitString "/" inventory.vip);
  port = 10585;
  snapshot = "/run/kun-site-status/latest.json";
  script = pkgs.writeText "kun-witnessed-status.py" (builtins.readFile ./witnessed-status.py);
  runner = args: lib.escapeShellArgs ([ "${pkgs.python3}/bin/python3" script ] ++ args);
in {
  networking.firewall.extraInputRules = ''
    iifname "${business}" ip daddr ${vip} tcp dport ${toString port} accept
  '';
  systemd.tmpfiles.rules = [ "d /run/kun-site-status 0755 root root -" ];
  systemd.timers.kun-status-sample = {
    wantedBy = [ "timers.target" ];
    timerConfig = { OnBootSec = "1s"; OnUnitInactiveSec = "3s"; AccuracySec = "1s"; };
  };
  # Only the bounded local collector has DRBD privileges; never the web service.
  systemd.services.kun-status-sample = {
    description = "Sample local KUN readiness and DRBD state";
    serviceConfig = {
      Type = "oneshot";
      ExecStart = runner [ "sample" snapshot "${pkgs.drbd}/bin/drbdsetup" (idOf nodeName) (idOf peer) (idOf witness) ];
      TimeoutStartSec = 5;
      NoNewPrivileges = true;
      CapabilityBoundingSet = [ "CAP_NET_ADMIN" ];
      ProtectSystem = "strict";
      ReadWritePaths = [ "/run/kun-site-status" ];
      ProtectHome = true;
      PrivateTmp = true;
    };
  };
  systemd.services.kun-status = {
    description = "Read-only status page via KUN business address";
    wantedBy = [ "multi-user.target" ];
    serviceConfig = {
      ExecStart = runner [ "serve" snapshot vip (toString port) ];
      DynamicUser = true;
      NoNewPrivileges = true;
      ProtectSystem = "strict";
      ProtectHome = true;
      PrivateTmp = true;
      Restart = "on-failure";
      RestartSec = "2s";
    };
  };
}
