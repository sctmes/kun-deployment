# nix build --impure --expr 'import ./tests/field-fresh-disks.nix'
let
  inherit ((builtins.getFlake ("path:" + toString ../assembly)).inputs) nixpkgs disko dotfiles;
  pkgs = import nixpkgs { system = "x86_64-linux"; };
  systemDisk = "/dev/disk/by-id/kun-fixture-system";
  dataDisk = "/dev/disk/by-id/kun-fixture-data";
  layout = (nixpkgs.lib.nixosSystem {
    system = "x86_64-linux";
    modules = [
      disko.nixosModules.disko
      (import (dotfiles + "/modules/kun/hardware.nix") { disk = systemDisk; })
    ];
  }).config.system.build.diskoScript;
  fresh = import ../assembly/fresh-disko.nix {
    inherit pkgs systemDisk dataDisk;
    disko = layout;
  };
in
pkgs.testers.runNixOSTest {
  name = "kun-field-fresh-disks";
  nodes.installer = { pkgs, ... }: {
    virtualisation.emptyDiskImages = [ 2048 128 128 ];
    environment.systemPackages = [ pkgs.util-linux pkgs.e2fsprogs pkgs.drbd ];
    system.extraDependencies = [ fresh ];
  };
  testScript = ''
    installer.start()
    installer.wait_until_succeeds("test -b /dev/vdd")
    installer.succeed("mkdir -p /dev/disk/by-id; ln -s /dev/vdb ${systemDisk}; ln -s /dev/vdc ${dataDisk}")
    # Real internal DRBD metadata alongside an old GPT and an ext4 partition.
    meta = "drbdmeta --force 0 v09 /dev/vdc internal"
    installer.succeed("printf 'label: gpt\\nsize=32M,type=L\\n' | sfdisk /dev/vdc")
    installer.wait_until_succeeds("test -b /dev/vdc1")
    installer.succeed("mkfs.ext4 -F /dev/vdc1")
    installer.succeed(f"{meta} create-md 1; {meta} dump-md > /tmp/old-md; test -s /tmp/old-md")
    installer.succeed("blkid -p /dev/vdc1 | grep -F ext4")
    installer.succeed("mkfs.ext4 -F /dev/vdd; sha256sum /dev/vdd > /root/unlisted.sha256")
    installer.succeed("printf 'label: gpt\\nsize=32M,type=L\\n' | sfdisk /dev/vdb")
    installer.wait_until_succeeds("test -b /dev/vdb1")
    installer.succeed("mkfs.ext4 -F /dev/vdb1")
    installer.succeed("${fresh}")
    installer.succeed("mountpoint -q /mnt; mountpoint -q /mnt/boot")
    installer.succeed("test -z \"$(wipefs --no-act --noheadings --output TYPE /dev/vdc)\"")
    installer.succeed("test ! -e /dev/vdc1")
    installer.fail(f"{meta} dump-md")
    # New metadata can be initialized, and the untouched disk matches every byte.
    installer.succeed(f"{meta} create-md 1; {meta} dump-md")
    installer.succeed("sha256sum -c /root/unlisted.sha256")
    installer.shutdown()
    installer.start()
    installer.wait_until_succeeds("test -b /dev/vdc")
    installer.succeed(f"{meta} dump-md")
    installer.succeed("sha256sum -c /root/unlisted.sha256")
  '';
}
