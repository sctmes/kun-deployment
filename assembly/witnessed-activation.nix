{ inventory, nodeName, reactor }:
{ lib, pkgs, ... }:
let
  business = inventory.nodes.${nodeName}.interfaces.business.name;
  vip = lib.splitString "/" inventory.vip;
  dataNodes = builtins.filter (name: inventory.nodes.${name}.role == "data") (builtins.attrNames inventory.nodes);
  startup = [
    "var-lib-kunshared.mount"
    "kun-database.service"
    "kun-extension.service"
    "kun.service"
    "kun-ready.service"
  ];
  # The packaged drbd-utils lacks the unit templates Reactor expects.
  companions = pkgs.runCommand "drbd-reactor-companion-units" { } ''
    install -d "$out/lib/systemd/system" "$out/lib/drbd/scripts"
    tar xf ${pkgs.drbd.src}
    cd drbd-utils-*/scripts
    for unit in drbd@ drbd-promote@ drbd-wait-promotable@; do
      substitute "$unit.service.in" "$out/lib/systemd/system/$unit.service" \
        --replace-fail '@libdir@' "$out/lib/drbd"
    done
    install -m644 drbd@.target drbd-services@.target "$out/lib/systemd/system/"
    substitute drbd-service-shim.sh.in "$out/lib/drbd/scripts/drbd-service-shim.sh" \
      --replace-fail '@sbindir@' "${pkgs.drbd}/bin"
    substitute drbd-wait-promotable.sh "$out/lib/drbd/scripts/drbd-wait-promotable.sh" \
      --replace-fail 'exec drbdsetup' 'exec ${pkgs.drbd}/bin/drbdsetup'
    chmod +x "$out"/lib/drbd/scripts/*.sh
    patchShebangs "$out/lib/drbd/scripts"
  '';
  ocf = pkgs.ocf-resource-agents.passthru.inputs.resource-agentsForOCF;
  runVip = action: lib.escapeShellArgs [
    "${pkgs.coreutils}/bin/env"
    "PATH=${lib.makeBinPath (with pkgs; [ iproute2 iputils coreutils gawk gnugrep gnused util-linux which ])}:${ocf}/libexec/heartbeat"
    "OCF_ROOT=${ocf}/lib/ocf"
    "HA_RSCTMP=/run/kun-vip-ocf"
    "OCF_RESOURCE_INSTANCE=kun_ningfu_vip"
    "OCF_RESKEY_ip=${builtins.elemAt vip 0}"
    "OCF_RESKEY_cidr_netmask=${builtins.elemAt vip 1}"
    "OCF_RESKEY_nic=${business}"
    "${ocf}/lib/ocf/resource.d/heartbeat/IPaddr2"
    action
  ];
in
{
  networking.nftables.enable = true;
  networking.firewall.extraInputRules = ''
    iifname "${business}" ip daddr ${builtins.elemAt vip 0} tcp dport 10584 accept
  '';
  systemd.packages = [ companions ];
  systemd.tmpfiles.rules = [
    "L /usr/lib/drbd/scripts/drbd-service-shim.sh - - - - ${companions}/lib/drbd/scripts/drbd-service-shim.sh"
    "d /run/kun-vip-ocf 0755 root root -"
  ];
  systemd.services.drbd-reactor = {
    after = [ "kun-replica.service" ];
    wantedBy = [ "multi-user.target" ];
    unitConfig.ConditionPathExists = [ "/var/lib/kun-reactor-enrolled" ];
    requisite = [ "kun-replica.service" ];
    path = with pkgs; [ drbd systemd coreutils gnugrep ];
    serviceConfig = {
      Type = "notify";
      ExecStart = "${reactor}/bin/drbd-reactor --config /etc/drbd-reactor.toml";
    };
  };
  environment.etc."drbd-reactor.toml".text = ''
    [[promoter]]
    [promoter.resources.r0]
    start = ${builtins.toJSON startup}
    adjust-resource-on-start = false
    preferred-nodes = ${builtins.toJSON dataNodes}
    preferred-nodes-policy = "start-only"
  '';

  # Never start VIP from Reactor or boot. The operator must first establish
  # that any previous owner has released the address or is isolated.
  systemd.services.kun-ready.unitConfig.PropagatesStopTo = "kun-vip.service";
  systemd.services.kun-vip = {
    description = "Publish KUN business address after operator confirms isolation";
    requisite = [ "kun-ready.service" ];
    after = [ "kun-ready.service" ];
    path = with pkgs; [ drbd gnugrep curl ];
    script = ''
      test ! -e /var/lib/kun-maintenance
      drbd_state="$(drbdsetup events2 --now r0)"
      grep -Eq '^exists resource [^ ]+ role:Primary( |$)' <<< "$drbd_state"
      grep -Eq '^exists device [^ ]+ .*disk:UpToDate .*quorum:yes( |$)' <<< "$drbd_state"
      test "$(curl -fsS -m 2 http://127.0.0.1:10584/health/ready)" = ready
      exec ${runVip "start"}
    '';
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
      Restart = "no";
      ExecStopPost = runVip "stop";
    };
  };
}
