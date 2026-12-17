{ inventory, nodeName }:
{ pkgs, lib, ... }:
let
  local = inventory.nodes.${nodeName};
  data = local.role == "data";
  source = nodeName == inventory.initialVipNode;
  disk = if data then local.disks.data.byId else "";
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
  environment.systemPackages = with pkgs; [
    (writeShellApplication {
      name = "kun-first-start";
      runtimeInputs = [ coreutils drbd util-linux e2fsprogs gnugrep systemd ];
      text = ''
        if [[ $EUID != 0 ]]; then echo "Run from the installed console as root." >&2; exit 2; fi
        test "$(hostname)" = ${lib.escapeShellArg nodeName}
        case "''${1-}" in
          ${if data then ''
          prepare)
            disk=${lib.escapeShellArg disk}
            [[ $# == 2 && $2 == ${lib.escapeShellArg nodeName} && -b $disk ]]
            ! systemctl is-active --quiet kun-replica.service
            test ! -e /var/lib/kun-replica-enrolled
            # Do not overwrite a volume with existing metadata or a signature.
            # Erasing the confirmed old RAID volume is a separate field step.
            [[ -z "$(wipefs -n --noheadings -o TYPE "$disk")" ]]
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
            ! systemctl is-active --quiet drbd-reactor.service
            state="$(drbdsetup events2 --now r0)"
            grep -Eq '^exists resource [^ ]+ role:Secondary( |$)' <<< "$state" || { echo "Unexpected replication state:" >&2; echo "$state" >&2; exit 1; }
            grep -Eq '^exists device .*disk:Inconsistent( |$)' <<< "$state" || { echo "Unexpected replication state:" >&2; echo "$state" >&2; exit 1; }
            # The peer data node must be newly initialized too, not an
            # existing healthy copy. The diskless witness is never a source.
            grep -Eq '^exists peer-device .*peer-disk:Inconsistent( |$)' <<< "$state" || { echo "Unexpected replication state:" >&2; echo "$state" >&2; exit 1; }
            test "$(grep -Ec '^exists connection .*connection:Connected( |$)' <<< "$state")" -eq 2
            drbdadm primary r0 --force
            drbdsetup events2 --now r0 | grep -E '^exists device .*quorum:yes( |$)' >/dev/null
            test -b /dev/drbd0
            [[ -z "$(wipefs -n --noheadings -o TYPE /dev/drbd0)" ]]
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
    })
  ];
}
