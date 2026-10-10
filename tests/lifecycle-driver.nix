{
  nixpkgs,
  pkgs,
  inventory,
  kunSource,
}:
let
  bootstrap = nixpkgs.lib.nixosSystem {
    system = "x86_64-linux";
    modules = [
      "${nixpkgs}/nixos/modules/profiles/qemu-guest.nix"
      {
        networking.hostName = "deployment-bootstrap";
        networking.useDHCP = false;
        networking.interfaces.ens3.ipv4.addresses = [
          {
            address = inventory.network.address;
            prefixLength = 24;
          }
        ];
        services.openssh = {
          enable = true;
          hostKeys = [
            {
              path = "/etc/ssh/ssh_host_ed25519_key";
              type = "ed25519";
            }
          ];
          settings = {
            PasswordAuthentication = false;
            KbdInteractiveAuthentication = false;
            PermitRootLogin = "prohibit-password";
            AuthorizedKeysFile = "/etc/ssh/authorized_keys.d/%u";
          };
        };
        systemd.services.sshd.requires = [ "run-kun\\x2dbootstrap\\x2dcredentials.mount" ];
        systemd.services.sshd.after = [ "run-kun\\x2dbootstrap\\x2dcredentials.mount" ];
        systemd.services.sshd-keygen = {
          requires = [ "run-kun\\x2dbootstrap\\x2dcredentials.mount" ];
          after = [ "run-kun\\x2dbootstrap\\x2dcredentials.mount" ];
          preStart = ''
            install -d -m 0755 /etc/ssh /etc/ssh/authorized_keys.d
            install -m 0600 /run/kun-bootstrap-credentials/host /etc/ssh/ssh_host_ed25519_key
            install -m 0644 /run/kun-bootstrap-credentials/host.pub /etc/ssh/ssh_host_ed25519_key.pub
            install -m 0600 /run/kun-bootstrap-credentials/admin.pub /etc/ssh/authorized_keys.d/root
          '';
        };
        fileSystems."/run/kun-bootstrap-credentials" = {
          device = "/dev/disk/by-label/KUN-CREDS";
          fsType = "ext4";
          options = [ "ro" ];
        };
        environment.etc."kun-deployment-target".text = inventory.node.targetIdentity + "\n";
        boot.loader.systemd-boot.enable = true;
        boot.loader.efi.canTouchEfiVariables = true;
        boot.kernelParams = [ "console=ttyS0,115200" ];
        fileSystems."/" = {
          device = "/dev/disk/by-label/nixos";
          fsType = "ext4";
        };
        fileSystems."/boot" = {
          device = "/dev/disk/by-label/ESP";
          fsType = "vfat";
        };
        nix.settings.experimental-features = [
          "flakes"
          "nix-command"
        ];
        system.stateVersion = "25.11";
      }
    ];
  };
  image = import "${nixpkgs}/nixos/lib/make-disk-image.nix" {
    inherit pkgs;
    inherit (pkgs) lib;
    config = bootstrap.config;
    format = "qcow2";
    partitionTableType = "efi";
    diskSize = "auto";
    additionalSpace = "1G";
    copyChannel = false;
    name = "deployment-lifecycle-bootstrap";
  };
  target = pkgs.writeShellScript "run-target-vm" ''
    set -eu
    runtime="''${KUN_LIFECYCLE_DIR:?runtime directory is required}"
    if ! test -f "$runtime/efi-vars.fd"; then
      cp ${pkgs.OVMF.fd}/FV/OVMF_VARS.fd "$runtime/efi-vars.fd"
      chmod 0600 "$runtime/efi-vars.fd"
    fi
    media=()
    if ! test -e "$runtime/installed-boot"; then
      if ! test -f "$runtime/bootstrap.qcow2"; then
        ${pkgs.qemu_test}/bin/qemu-img create -f qcow2 -F qcow2 -b ${image}/nixos.qcow2 "$runtime/bootstrap.qcow2"
      fi
      media=(-drive "file=$runtime/bootstrap.qcow2,if=none,id=bootstrap,format=qcow2"
             -device virtio-blk-pci,drive=bootstrap,bootindex=2
             -drive "file=$runtime/credentials.img,if=none,id=credentials,format=raw,readonly=on"
             -device virtio-blk-pci,drive=credentials)
    fi
    exec ${pkgs.qemu_test}/bin/qemu-system-x86_64 \
      -enable-kvm -m 6144 -smp 2 -nographic -name deployment-target \
      -drive if=pflash,format=raw,readonly=on,file=${pkgs.OVMF.fd}/FV/OVMF_CODE.fd \
      -drive "if=pflash,format=raw,file=$runtime/efi-vars.fd" \
      -netdev "vde,id=private,sock=$QEMU_VDE_SOCKET_1" \
      -device virtio-net-pci,netdev=private,addr=0x3 \
      -drive "file=$runtime/target.qcow2,if=none,id=production,format=qcow2" \
      -device virtio-blk-pci,drive=production,serial=kun-small-1,bootindex=1 \
      "''${media[@]}" "$@"
  '';
  test = pkgs.testers.nixosTest {
    name = "small-1-offline-lifecycle";
    globalTimeout = 3600;
    nodes.controller = { lib, ... }: {
      boot.loader.grub.enable = lib.mkForce false;
      boot.loader.systemd-boot.enable = true;
      boot.loader.efi.canTouchEfiVariables = true;
      boot.growPartition = true;
      virtualisation.fileSystems."/".autoResize = true;
      virtualisation = {
        vlans = [ 1 ];
        useBootLoader = true;
        useEFIBoot = true;
        mountHostNixStore = false;
        sharedDirectories = lib.mkForce { };
        diskSize = 65536;
        memorySize = 6144;
        cores = 2;
        qemu.networkingOptions = lib.mkForce [
          ''-netdev vde,id=private,sock="$QEMU_VDE_SOCKET_1"''
          "-device virtio-net-pci,netdev=private"
        ];
        qemu.drives = lib.mkAfter [
          {
            file = ''"$KUN_LIFECYCLE_DIR/delivery.img"'';
            driveExtraOpts = {
              format = "raw";
              readonly = "on";
            };
          }
        ];
      };
      virtualisation.fileSystems."/mnt/delivery" = {
        device = "/dev/disk/by-label/KUN-DELIVERY";
        fsType = "ext4";
        options = [ "ro" ];
      };
      networking.useDHCP = false;
      networking.interfaces.eth0.ipv4.addresses = lib.mkForce [
        {
          address = "192.0.2.20";
          prefixLength = 24;
        }
      ];
      networking.interfaces.eth1.ipv4.addresses = lib.mkForce [ ];
      environment.systemPackages = [
        pkgs.nix
        pkgs.openssh
        pkgs.iptables
        pkgs.bash
        pkgs.coreutils
        pkgs.gnutar
        pkgs.gzip
      ];
      nix.settings.experimental-features = [
        "flakes"
        "nix-command"
      ];
      system.stateVersion = "25.11";
    };
    testScript = ''
      import os
      from pathlib import Path

      runtime = Path(os.environ["KUN_LIFECYCLE_DIR"])
      target = driver.create_machine("${target}", name="target", keep_machine_state=True)
      curl = "${pkgs.curl}/bin/curl"
      python = "${pkgs.python3}/bin/python3"
      request_body = ${builtins.toJSON (builtins.readFile "${kunSource}/contracts/request.json")}
      ${builtins.readFile ./lifecycle-test.py}
    '';
  };
in
test.driver
