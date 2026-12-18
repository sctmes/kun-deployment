# Run with: nix-build --impure tests/automatic-commissioning.nix --no-out-link
# Actual DRBD, Reactor, IPaddr2 and status, isolated KUN readiness stub.
let
  flake = builtins.getFlake (toString ../assembly);
  inherit (flake.inputs) nixpkgs;
  pkgs = import nixpkgs { system = "x86_64-linux"; };
  inherit (pkgs) lib;
  source = ../assembly;
  reactor = flake.packages.x86_64-linux.reactor;
  inventory = {
    initialVipNode = "dataa";
    vip = "192.168.111.100/32";
    nodes = builtins.mapAttrs (_: { ip, role }: {
      inherit role;
      interfaces.business = { name = "eth1"; address = "192.168.111.${toString ip}/24"; };
      disks = lib.optionalAttrs (role == "data") { data.byId = "/dev/vdb"; };
    }) {
      dataa = { ip = 11; role = "data"; };
      datab = { ip = 12; role = "data"; };
      witness = { ip = 13; role = "witness"; };
    };
  };
  boot = ipv4: {
    virtualisation.vlans = [ 1 ];
    virtualisation.memorySize = 1536;
    networking.useDHCP = false;
    networking.interfaces.eth1.ipv4.addresses = lib.mkForce [{ address = ipv4; prefixLength = 24; }];
    environment.systemPackages = with pkgs; [ curl iproute2 drbd util-linux e2fsprogs jq ];
  };
  vm = nodeName: {
    imports = [
      (boot (builtins.head (lib.splitString "/" inventory.nodes.${nodeName}.interfaces.business.address)))
      (import (source + "/first-start.nix") { inherit inventory nodeName; })
      (import (source + "/witnessed-replication.nix") { inherit inventory nodeName; })
    ] ++ lib.optionals (nodeName != "witness") [
      (import (source + "/witnessed-activation.nix") { inherit inventory nodeName reactor; })
      (import (source + "/witnessed-status.nix") { inherit inventory nodeName; })
      {
        virtualisation.emptyDiskImages = [ 128 ];
        systemd.mounts = [{ what = "/dev/drbd0"; where = "/var/lib/kunshared"; type = "ext4"; }];
        systemd.services = {
          kun-database.script = "true";
          kun-database.serviceConfig = { Type = "oneshot"; RemainAfterExit = true; };
          kun-extension.script = "true";
          kun-extension.serviceConfig = { Type = "oneshot"; RemainAfterExit = true; };
          kun.script = let doc = pkgs.writeTextDir "health/ready" "ready"; in
            "exec ${pkgs.busybox}/bin/busybox httpd -f -p 10584 -h ${doc}";
          kun-ready = {
            bindsTo = [ "kun.service" ];
            after = [ "kun.service" ];
            path = with pkgs; [ curl coreutils ];
            serviceConfig = { Type = "oneshot"; RemainAfterExit = true; };
            script = ''
              for i in $(seq 20); do
                if [ "$(curl -fsS -m 1 http://127.0.0.1:10584/health/ready)" = ready ]; then exit 0; fi
                sleep 1
              done
              exit 1
            '';
          };
        };
      }
    ];
  };
in pkgs.testers.runNixOSTest {
  name = "kun-automatic-first-commissioning";
  globalTimeout = 800;
  nodes = {
    dataa = vm "dataa";
    datab = vm "datab";
    witness = vm "witness";
    client = boot "192.168.111.20";
  };
  testScript = ''
    start_all()
    for node in [dataa, datab, witness]:
        node.wait_for_unit("multi-user.target")
        node.fail("systemctl is-active --quiet kun-new-site.timer")
        node.fail("systemctl is-active --quiet kun-replica.service")

    datab.succeed("mkfs.ext4 -F /dev/vdb; touch /var/lib/kun-new-site-pending")
    datab.fail("systemctl start kun-new-site.service")
    datab.succeed("blkid /dev/vdb | grep 'TYPE=\"ext4\"'")
    datab.fail("test -f /var/lib/kun-replica-enrolled")
    datab.succeed("dd if=/dev/zero of=/dev/vdb bs=1M count=128 conv=fsync status=none")

    dataa.succeed("touch /var/lib/kun-new-site-pending; systemctl start kun-new-site.timer")
    dataa.wait_until_succeeds("systemctl is-active --quiet kun-replica.service", timeout=90)
    dataa.fail("test -e /var/lib/kun-new-site-seed-started")
    dataa.fail("ip address show eth1 | grep 192.168.111.100")
    datab.succeed("systemctl start kun-new-site.timer")
    datab.wait_until_succeeds("systemctl is-active --quiet kun-replica.service", timeout=90)
    dataa.fail("test -e /var/lib/kun-new-site-seed-started")
    witness.succeed("touch /var/lib/kun-maintenance /var/lib/kun-new-site-pending; systemctl start kun-new-site.service")
    witness.fail("test -e /var/lib/kun-replica-enrolled")
    witness.succeed("rm /var/lib/kun-maintenance; systemctl start kun-new-site.timer")

    client.wait_until_succeeds("test \"$(curl -fsS --connect-timeout 1 --max-time 2 http://192.168.111.100:10584/health/ready)\" = ready", timeout=280)
    dataa.wait_until_succeeds("test -f /var/lib/kun-new-site-complete && test ! -e /var/lib/kun-new-site-pending && systemctl is-active --quiet kun-vip.service")
    datab.wait_until_succeeds("test -f /var/lib/kun-new-site-complete", timeout=100)
    witness.succeed("test -f /var/lib/kun-new-site-complete")
    datab.fail("systemctl is-active --quiet kun-vip.service")
    witness.fail("ip address show eth1 | grep 192.168.111.100")
    print(dataa.succeed("drbdsetup status r0 --json"))
    client.wait_until_succeeds("curl -fsS -m 2 http://192.168.111.100:10585/status | grep -F 可以验收", timeout=30)
    client.fail("curl -fsS -m 1 http://192.168.111.11:10585/status")
    witness.succeed("systemctl stop kun-replica.service")
    client.wait_until_succeeds("test \"$(curl -sS -m 2 -o /tmp/kun-status.html -w \x27%{http_code}\x27 http://192.168.111.100:10585/status)\" = 503 && grep -F 暂未通过 /tmp/kun-status.html", timeout=30)
    witness.succeed("systemctl start kun-replica.service")
    dataa.succeed("touch /var/lib/kunshared/proof")
    dataa.shutdown()
    dataa.start()
    dataa.wait_for_unit("multi-user.target")
    dataa.fail("systemctl is-active --quiet kun-new-site.timer")
    dataa.fail("systemctl is-active --quiet kun-vip.service")
    datab.fail("systemctl is-active --quiet kun-vip.service")
    client.fail("curl -fsS -m 1 http://192.168.111.100:10584/health/ready")
  '';
}
