{ runtime }:
{ pkgs, ... }:
let
  inherit (import ./kun-runtime.nix { inherit pkgs runtime; }) kun surreal ost lifecycle;
  chain = [ "var-lib-kunshared.mount" "kun-database.service" "kun-extension.service" "kun.service" "kun-ready.service" ];
in {
  # Do not expose the business port before the manual VIP gate. The
  # explicit VIP activation service will publish the address separately.
  # No role service below is wanted by boot.
  systemd.mounts = [{
    what = "/dev/drbd0";
    where = "/var/lib/kunshared";
    type = "ext4";
  }];
  systemd.services = {
    kun-database = {
      bindsTo = [ "var-lib-kunshared.mount" ];
      after = [ "var-lib-kunshared.mount" ];
      environment = {
        SURREAL_BUCKET_FOLDER_ALLOWLIST = "${ost}";
        SURREAL_CAPS_ALLOW_EXPERIMENTAL = "surrealism";
      };
      serviceConfig = {
        ExecStart = "${surreal}/bin/surreal start --unauthenticated --bind 127.0.0.1:8000 surrealkv:///var/lib/kunshared/db";
        Restart = "on-failure";
      };
    };
    kun-extension = {
      bindsTo = [ "kun-database.service" ];
      after = [ "kun-database.service" ];
      serviceConfig = { DynamicUser = true; Type = "oneshot"; RemainAfterExit = true; ExecStart = lifecycle; };
    };
    kun = {
      bindsTo = [ "kun-extension.service" ];
      after = [ "kun-extension.service" ];
      unitConfig.ConditionPathExists = [ "!/var/lib/kun-maintenance" ];
      environment = {
        KUN_BIND_ADDRESS = "0.0.0.0:10584";
        KUN_SURREAL_ENDPOINT = "127.0.0.1:8000";
        KUN_SURREAL_NAMESPACE = "kun";
        KUN_SURREAL_DATABASE = "kun";
      };
      serviceConfig = { DynamicUser = true; ExecStart = "${kun}/bin/kun"; Restart = "on-failure"; };
    };
    kun-ready = {
      bindsTo = [ "kun.service" ];
      after = [ "kun.service" ];
      path = [ pkgs.curl pkgs.coreutils ];
      serviceConfig = { Type = "oneshot"; RemainAfterExit = true; TimeoutStartSec = 30; };
      script = ''
        for _ in $(seq 1 20); do
          if [ "$(curl -fsS -m 1 http://127.0.0.1:10584/health/ready)" = ready ]; then exit 0; fi
          sleep 1
        done
        exit 1
      '';
    };
  };
  # Kept as data until the promoter and the manual VIP gate are composed.
  environment.etc."kun/runtime-order".text = builtins.concatStringsSep "\n" chain + "\n";
}
