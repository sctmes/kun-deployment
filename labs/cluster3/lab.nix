{ nixpkgs, disko, kun, artifacts }:
let
  pkgs = import nixpkgs { system = "x86_64-linux"; };
  ids = [ 1 2 3 ];
  addr = n: "192.168.90.${toString n}";
  vip = "192.168.90.100";
  outputs = import (kun + "/environments/deployment/cluster3/components.nix") {
    inherit pkgs;
    artifacts = /. + artifacts;
  };
  ostDir = outputs.ost;
  extension = outputs.extension;
  fresh = outputs.binaries;
  common = { ... }: {
    networking.firewall.enable = false;
    networking.useDHCP = false;
    networking.interfaces.eth0.useDHCP = true;
    boot.kernelParams = [ "net.ifnames=0" "console=ttyS0" ];
    boot.initrd.availableKernelModules = [ "virtio_pci" "virtio_blk" "virtio_net" ];
    boot.loader.grub.enable = true;
    imports = [ (disko + "/module.nix") ];
    disko.devices.disk.lab = {
      type = "disk";
      device = "/dev/vda";
      content = {
        type = "gpt";
        partitions = {
          boot = { size = "1M"; type = "EF02"; };
          root = {
            size = "100%";
            content = { type = "filesystem"; format = "ext4"; mountpoint = "/"; };
          };
        };
      };
    };
    system.stateVersion = "26.11";
    users.mutableUsers = false;
    users.users.root.hashedPasswordFile = "/etc/kun-lab/root.hash";
    services.openssh.enable = true;
    services.openssh.settings = { PermitRootLogin = "yes"; PasswordAuthentication = true; };
    environment.systemPackages = [ fresh pkgs.curl pkgs.jq ];
    nix.settings.substituters = pkgs.lib.mkForce [ ];
  };
  service = command: {
    serviceConfig = {
      ExecStart = command;
      Restart = "on-failure";
      RestartSec = "1s";
    };
  };
  quorumRecoveringService = command:
    let base = service command;
    in base // {
      unitConfig = { StartLimitIntervalSec = "30s"; StartLimitBurst = 10; };
      serviceConfig = base.serviceConfig // { RestartSec = "5s"; };
    };
  member = n: { ... }:
    let
      ip = addr n;
      pd = "pd${toString n}";
      kv = builtins.concatStringsSep "," (map (i: "${addr i}:2379") ids);
      initial = builtins.concatStringsSep "," (map (i: "pd${toString i}=http://${addr i}:2380") ids);
      other = map addr (builtins.filter (i: i != n) ids);
      health = pkgs.writeShellScript "kun-lab-vip-ready" ''
        test "$(${pkgs.curl}/bin/curl -fsS -m 0.75 http://127.0.0.1:10584/health/ready)" = ready
      '';
      vrrp = pkgs.writeText "kun-lab-vrrp-${toString n}" ''
        global_defs {
          script_user root
          enable_script_security
        }
        vrrp_script kun_ready {
          script "${health}"
          interval 1
          timeout 1
          rise 2
          fall 2
        }
        vrrp_instance KUN {
          state BACKUP
          nopreempt
          interface eth1
          virtual_router_id 52
          priority ${toString (160 - n * 10)}
          advert_int 1
          unicast_src_ip ${ip}
          unicast_peer {
            ${builtins.concatStringsSep "\n" other}
          }
          virtual_ipaddress {
            ${vip}/24 dev eth1
          }
          track_script {
            kun_ready
          }
        }
      '';
    in {
      imports = [ common ];
      networking.interfaces.eth1.ipv4.addresses = [{ address = ip; prefixLength = 24; }];
      # Evaluation-lab policy. The service VIP is the sole remote KUN endpoint;
      # keep the node-local readiness probe available over loopback.
      # No filtering of SSH, PD, TiKV or VRRP.
      networking.nftables.enable = true;
      # Check on the real isolated guest kernel instead of fetching a second Linux tree.
      networking.nftables.checkRuleset = false;
      networking.nftables.tables.kun-ingress = {
        family = "inet";
        content = ''
          chain input {
            type filter hook input priority filter; policy accept;
            iifname != "lo" tcp dport 10584 ip daddr ${vip} accept
            iifname != "lo" tcp dport 10584 reject with tcp reset
          }
        '';
      };
      environment.etc."kun-lab/extension.surql".source = extension;
      systemd.services.lab-pd = service (
        "${fresh}/bin/pd-server --name=${pd} --data-dir=/var/lib/lab-pd " +
        "--client-urls=http://${ip}:2379 --advertise-client-urls=http://${ip}:2379 " +
        "--peer-urls=http://${ip}:2380 --advertise-peer-urls=http://${ip}:2380 --initial-cluster=${initial}");
      systemd.services.lab-tikv = service (
        "${fresh}/bin/tikv-server --addr=${ip}:20160 --advertise-addr=${ip}:20160 --data-dir=/var/lib/lab-tikv --pd=${kv}");
      systemd.services.lab-surreal = (quorumRecoveringService (
        "${fresh}/bin/surreal start --log info --unauthenticated --bind 127.0.0.1:8000 tikv://${ip}:2379"
      )) // { environment = {
        SURREAL_NODE_MEMBERSHIP_REFRESH_INTERVAL = "1s";
        SURREAL_BUCKET_FOLDER_ALLOWLIST = "${ostDir}";
        SURREAL_CAPS_ALLOW_EXPERIMENTAL = "surrealism";
      }; };
      systemd.services.lab-kun = (quorumRecoveringService "${fresh}/bin/kun") // { environment = {
        KUN_BIND_ADDRESS = "0.0.0.0:10584";
        KUN_SURREAL_ENDPOINT = "127.0.0.1:8000";
        KUN_SURREAL_NAMESPACE = "kun";
        KUN_SURREAL_DATABASE = "cluster_lab";
      }; };
      systemd.services.lab-vip = service "${pkgs.keepalived}/bin/keepalived --dont-fork --log-console --use-file=${vrrp}";
    };
  mk = n: (import (nixpkgs + "/nixos") {
    system = "x86_64-linux";
    configuration = { ... }: {
      networking.hostName = if n == 10 then "kun-lab-ims" else "kun-lab-node${toString n}";
      imports = [ (if n == 10 then ({ ... }: {
        imports = [ common ];
        networking.interfaces.eth1.ipv4.addresses = [{ address = addr 10; prefixLength = 24; }];
      }) else member n) ];
    };
  }).config;
  systems = map mk ([1 2 3 10]);
in {
  install = (map (s: s.system.build.toplevel) systems) ++ [ (builtins.head systems).system.build.diskoScript ];
}
