{
  nixpkgs,
  pkgs,
  deploymentTools,
  packagingFixtures,
}:
let
  source = pkgs.runCommand "deployment-g2-test-source" { } ''
    mkdir -p "$out/tests" "$out/tools"
    cp ${./test_packaging.py} "$out/tests/test_packaging.py"
    cp ${./packaging-fixture.nix} "$out/tests/packaging-fixture.nix"
    cp ${./packaging-fixtures.nix} "$out/tests/packaging-fixtures.nix"
    cp ${../tools/ops.py} "$out/tools/ops.py"
    cp ${../tools/bootstrap.sh} "$out/tools/bootstrap.sh"
    chmod 0555 "$out/tools/bootstrap.sh"
  '';
  check = pkgs.writeShellApplication {
    name = "deployment-g2-check";
    runtimeInputs = [
      pkgs.python3
      pkgs.nix
      pkgs.bash
      pkgs.coreutils
      pkgs.gnutar
      pkgs.gzip
    ];
    text = ''
      umask 077
      install -d -m 0700 /var/lib/deployment-g2
      export KUN_TEST_NIXPKGS=${nixpkgs.outPath}
      export KUN_TEST_TOOLS=${deploymentTools}
      export TMPDIR=/var/lib/deployment-g2
      status=0
      python3 -B -m unittest discover -s ${source}/tests -p 'test_packaging*.py' -v \
        > /var/lib/deployment-g2/tests.log 2>&1 || status=$?
      printf '{"exitCode":%d,"source":"%s","tools":"%s"}\n' \
        "$status" '${source}' '${deploymentTools}' > /var/lib/deployment-g2/result.json
      cat /var/lib/deployment-g2/result.json
      exit "$status"
    '';
  };
  guest = nixpkgs.lib.nixosSystem {
    system = "x86_64-linux";
    modules = [
      "${nixpkgs}/nixos/modules/profiles/qemu-guest.nix"
      {
        networking.hostName = "deployment-g2";
        networking.useDHCP = false;
        services.qemuGuest.enable = true;
        boot.loader.grub.enable = true;
        boot.loader.grub.device = "/dev/sda";
        boot.kernelParams = [ "console=ttyS0,115200" ];
        fileSystems."/" = {
          device = "/dev/disk/by-label/nixos";
          fsType = "ext4";
        };
        environment.systemPackages = [ check ];
        systemd.services.deployment-g2 = {
          wantedBy = [ "multi-user.target" ];
          after = [ "multi-user.target" ];
          serviceConfig.Type = "oneshot";
          script = ''
            status=0
            ${check}/bin/deployment-g2-check || status=$?
            cat /var/lib/deployment-g2/tests.log > /dev/ttyS0
            cat /var/lib/deployment-g2/result.json > /dev/ttyS0
            printf 'G2_GUEST_EXIT=%s\n' "$status" > /dev/ttyS0
            sync
            systemctl poweroff --no-block
            exit "$status"
          '';
        };
        nix.settings.experimental-features = [
          "nix-command"
          "flakes"
        ];
        system.stateVersion = "25.11";
      }
    ];
  };
in
import "${nixpkgs}/nixos/lib/make-disk-image.nix" {
  inherit pkgs;
  inherit (pkgs) lib;
  config = guest.config;
  format = "qcow2";
  partitionTableType = "legacy";
  diskSize = "auto";
  additionalSpace = "16G";
  copyChannel = false;
  additionalPaths = [
    packagingFixtures.fixture
    packagingFixtures.kexec
  ];
  name = "deployment-g2-test-image";
}
