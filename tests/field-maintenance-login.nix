# Run with the pinned assembly nixpkgs:
# nix build --impure --expr 'import ./tests/field-maintenance-login.nix'
let
  inherit ((builtins.getFlake ("path:" + toString ../assembly)).inputs) nixpkgs;
  pkgs = import nixpkgs { system = "x86_64-linux"; };
in
pkgs.testers.runNixOSTest {
  name = "kun-field-maintenance-login";
  nodes = {
    server = { pkgs, lib, ... }: {
      imports = [
        (import ../assembly/maintenance-login.nix {
          management = { name = "eth1"; address = "192.0.2.10/26"; };
          bastion = { address = "203.0.113.11"; gateway = "192.0.2.11"; };
        })
      ];
      virtualisation.vlans = [ 1 2 ];
      networking.interfaces = {
        eth1.ipv4.addresses = lib.mkForce [{ address = "192.0.2.10"; prefixLength = 26; }];
        eth2.ipv4.addresses = lib.mkForce [{ address = "198.51.100.10"; prefixLength = 24; }];
      };
      networking.firewall.interfaces.eth1.allowedTCPPorts = [ 22 ];
      services.openssh.enable = true;
      services.openssh.openFirewall = false;
      services.openssh.settings.KbdInteractiveAuthentication = false;
      environment.systemPackages = [ pkgs.mkpasswd ];
    };
    laptop = { pkgs, lib, ... }: {
      virtualisation.vlans = [ 1 2 ];
      networking.interfaces = {
        eth1.ipv4.addresses = lib.mkForce [
          { address = "192.0.2.11"; prefixLength = 26; }
          { address = "192.0.2.99"; prefixLength = 24; }
          { address = "203.0.113.11"; prefixLength = 32; }
          { address = "203.0.113.12"; prefixLength = 32; }
        ];
        eth2.ipv4.addresses = lib.mkForce [{ address = "198.51.100.11"; prefixLength = 24; }];
      };
      environment.systemPackages = [ pkgs.sshpass ];
    };
  };
  testScript = ''
    start_all()
    server.wait_for_unit("sshd.service")
    laptop.wait_for_unit("network.target")
    base = (
      "sshpass -e ssh -n -F /dev/null -o StrictHostKeyChecking=accept-new "
      "-o ConnectTimeout=3 -o ConnectionAttempts=1 -o PreferredAuthentications=password "
      "-o NumberOfPasswordPrompts=1"
    )
    maintenance = "SSHPASS=fixture-site-secret " + base
    target = "kun-maint@192.0.2.10"
    # Machine is locked until the installer has provided a password.
    laptop.fail(f"{maintenance} {target} true")
    server.succeed(
      "install -d -m700 /var/lib/kun-credentials; umask 077; "
      "printf '%s\\n' fixture-site-secret | mkpasswd --method=yescrypt --stdin "
      "> /var/lib/kun-credentials/maint.hash"
    )
    # The blank target has no installed account: let activation create it with the copied hash.
    server.succeed("userdel kun-maint")
    server.shutdown()
    server.start()
    server.wait_for_unit("sshd.service")
    laptop.wait_until_succeeds(f"{maintenance} {target} id -un | grep -Fx kun-maint")
    laptop.succeed(
      f"printf '%s\\n' fixture-site-secret | "
      f"{maintenance.replace('ssh -n', 'ssh')} {target} 'sudo -S id -u' | grep -Fx 0"
    )
    laptop.fail(f"SSHPASS=wrong {base} {target} true")
    server.succeed("echo root:fixture-site-secret | chpasswd")
    laptop.fail(f"{maintenance} root@192.0.2.10 true")
    laptop.fail(f"{maintenance} kun-maint@198.51.100.10 true")
    # SSH is open on management port, but not for routed clients outside its CIDR.
    server.succeed("ip route get 203.0.113.11 | grep -F 'via 192.0.2.11 dev eth1'")
    laptop.succeed(f"{maintenance} -b 203.0.113.11 {target} id -un | grep -Fx kun-maint")
    server.succeed("ip route add 203.0.113.12/32 via 192.0.2.11 dev eth1")
    laptop.succeed("ping -I 203.0.113.12 -c1 192.0.2.10")
    laptop.fail(f"{maintenance} -b 203.0.113.12 {target} true")
    server.succeed("ip route add 192.0.2.99/32 dev eth1")
    laptop.succeed("ping -I 192.0.2.99 -c1 192.0.2.10")
    laptop.fail(f"{maintenance} -b 192.0.2.99 {target} true")
    server.succeed("test \"$(stat -c %U:%G:%a /var/lib/kun-credentials/maint.hash)\" = root:root:600")
    server.shutdown()
    server.start()
    server.wait_for_unit("sshd.service")
    laptop.wait_until_succeeds(f"{maintenance} {target} id -un | grep -Fx kun-maint")
  '';
}
