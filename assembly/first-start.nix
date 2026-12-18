{ inventory, nodeName }:
{ pkgs, lib, ... }:
let
  local = inventory.nodes.${nodeName};
  data = local.role == "data";
  source = nodeName == inventory.initialVipNode;
  disk = if data then local.disks.data.byId else "";
  names = builtins.attrNames inventory.nodes;
  peer = if data then builtins.head (builtins.filter (name: name != nodeName && inventory.nodes.${name}.role == "data") names) else "";
  witness = builtins.head (builtins.filter (name: inventory.nodes.${name}.role == "witness") names);
  pending = "/var/lib/kun-new-site-pending";
  matching = pkgs.writeText "kun-first-start-state.sh" (builtins.readFile ./first-start-state.sh);
  manual = pkgs.writeShellApplication {
    name = "kun-first-start";
    runtimeInputs = with pkgs; [ coreutils drbd util-linux e2fsprogs gnugrep gawk systemd ];
    excludeShellChecks = [ "SC1091" ];
    text = ''
        if [[ $EUID != 0 ]]; then echo "Run from the installed console as root." >&2; exit 2; fi
        test "$(uname -n)" = ${lib.escapeShellArg nodeName}
        case "''${1-}" in
          ${if data then ''
          prepare)
            disk=${lib.escapeShellArg disk}
            [[ $# == 2 && $2 == ${lib.escapeShellArg nodeName} && -b $disk ]]
            if systemctl is-active --quiet kun-replica.service; then exit 1; fi
            test ! -e /var/lib/kun-replica-enrolled
            # Do not overwrite a volume with existing metadata or a signature.
            # Erasing the confirmed old RAID volume is a separate field step.
            signatures="$(wipefs --no-act --noheadings --output TYPE "$disk")"
            if [[ -n $signatures ]]; then echo "Designated replica disk is not blank; stop and contact the maintainer." >&2; exit 1; fi
            drbdadm create-md r0 < /dev/null
            touch /var/lib/kun-replica-enrolled
            systemctl start kun-replica.service
            ;;
          '' else ''
          prepare)
            [[ $# == 1 ]]
            touch /var/lib/kun-replica-enrolled
            systemctl start kun-replica.service
            ;;
          ''}
          ${lib.optionalString source ''
          seed)
            [[ $# == 2 && $2 == ${lib.escapeShellArg nodeName} ]]
            if systemctl is-active --quiet drbd-reactor.service; then exit 1; fi
            state="$(drbdsetup events2 --now r0)"
            source ${matching}
            ready_to_seed ${lib.escapeShellArg peer} ${lib.escapeShellArg witness} <<< "$state" || {
              echo "Unexpected replication state; refusing to seed:" >&2
              echo "$state" >&2
              exit 1
            }
            drbdadm primary r0 --force
            state="$(drbdsetup events2 --now r0)"
            grep -E '^exists device .*quorum:yes( |$)' <<< "$state" >/dev/null
            test -b /dev/drbd0
            signatures="$(wipefs --no-act --noheadings --output TYPE /dev/drbd0)"
            [[ -z $signatures ]]
            mkfs.ext4 /dev/drbd0
            drbdadm secondary r0
            ;;
          ''}
          ${lib.optionalString data ''
          activate)
            [[ $# == 1 ]]
            systemctl is-active --quiet kun-replica.service
            touch /var/lib/kun-reactor-enrolled
            systemctl start drbd-reactor.service
            ;;
          ''}

          *)
            echo "Usage: kun-first-start prepare${lib.optionalString data " NODE | activate"}${lib.optionalString source " | seed NODE"}" >&2
            exit 2
            ;;
        esac
      '';
  };
  commission = pkgs.writeShellApplication {
    name = "kun-new-site";
    runtimeInputs = with pkgs; [ manual coreutils drbd util-linux gawk systemd curl iputils ];
    text = ''
      ${builtins.readFile ./first-start-auto.sh}
    '';
  };
in
{
  systemd.tmpfiles.rules = [ "d /var/lib/drbd 0755 root root -" ];
  systemd.services.kun-replica = {
    wantedBy = [ "multi-user.target" ];
    wants = [ "network-online.target" ];
    after = [ "network-online.target" ];
    unitConfig.ConditionPathExists = [ "/var/lib/kun-replica-enrolled" ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
      ExecStart = "${pkgs.drbd}/bin/drbdadm up r0";
      ExecStop = "${pkgs.drbd}/bin/drbdadm down r0";
    };
  };
  systemd.timers.kun-new-site = {
    description = "Wait for peers when commissioning a new KUN site";
    wantedBy = [ "timers.target" ];
    unitConfig.ConditionPathExists = pending;
    timerConfig = {
      OnBootSec = "15s";
      OnUnitInactiveSec = "30s";
      AccuracySec = "5s";
    };
  };
  systemd.services.kun-new-site = {
    description = "Commission an explicitly opted-in blank KUN site";
    wants = [ "network-online.target" ];
    after = [ "network-online.target" ];
    unitConfig.ConditionPathExists = [ pending "!/var/lib/kun-maintenance" ];
    environment = {
      KUN_NODE = nodeName;
      KUN_DATA = if data then "yes" else "no";
      KUN_SOURCE = if source then "yes" else "no";
      KUN_PEER = peer;
      KUN_WITNESS = witness;
      KUN_BUSINESS_NIC = local.interfaces.business.name;
      KUN_VIP = builtins.head (lib.splitString "/" inventory.vip);
      KUN_FIRST_START_STATE = matching;
    };
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${commission}/bin/kun-new-site";
      TimeoutStartSec = "10min";
    };
  };
  environment.systemPackages = [ manual ];
}
