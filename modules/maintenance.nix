{
  config,
  lib,
  pkgs,
  ...
}:
let
  state = "/var/lib/kun-deployment";
  target = pkgs.writeShellApplication {
    name = "kun-deployment-target";
    runtimeInputs = [
      pkgs.python3
      pkgs.nix
      pkgs.systemd
    ];
    text = ''exec python3 ${../tools/target.py} "$@"'';
  };
in
{
  options.services.kun.deploymentMaintenance.enable =
    lib.mkEnableOption "persistent KUN maintenance isolation"
    // {
      default = true;
    };
  config = lib.mkIf config.services.kun.deploymentMaintenance.enable {
    environment.systemPackages = [ target ];
    systemd.tmpfiles.rules = [ "d ${state} 0700 root root -" ];
    systemd.services.kun-maintenance-isolation = {
      requiredBy = [ "nginx.service" ];
      before = [ "nginx.service" ];
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
      };
      script = ''
        install -d -m 0755 /run/kun-deployment
        if test -e ${state}/maintenance.json || ! test -f ${state}/installed-manifest.json; then
          touch /run/kun-deployment/maintenance
          chmod 0644 /run/kun-deployment/maintenance
        else
          rm -f /run/kun-deployment/maintenance
        fi
      '';
    };
    services.nginx.virtualHosts."kun-small".locations."/".extraConfig = lib.mkBefore ''
      if (-f /run/kun-deployment/maintenance) { return 503; }
    '';
  };
}
