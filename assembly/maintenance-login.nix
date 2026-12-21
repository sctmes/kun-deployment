{ management, bastion ? null }:
{ lib, ... }:
let
  inherit (lib) splitString toInt;
  parts = splitString "/" management.address;
  prefix = toInt (builtins.elemAt parts 1);
  # OpenSSH insists that all host bits in a CIDR pattern are clear.
  networkOctet = index: octet:
    let
      hostBits = lib.max 0 (lib.min 8 ((index + 1) * 8 - prefix));
      block = builtins.elemAt [ 1 2 4 8 16 32 64 128 256 ] hostBits;
    in toString (builtins.div (toInt octet) block * block);
  subnet = lib.concatStringsSep "." (
    lib.imap0 networkOctet (splitString "." (builtins.head parts))
  ) + "/" + toString prefix;
in
{
  # Install a return route for the known maintenance source, not a second default route.
  networking.interfaces = lib.optionalAttrs (bastion != null) {
    ${management.name}.ipv4.routes = [{
      address = bastion.address;
      prefixLength = 32;
      via = bastion.gateway;
    }];
  };

  users.users.kun-maint = {
    isNormalUser = true;
    description = "KUN site maintenance";
    extraGroups = [ "wheel" ];
    # String deliberately references the installed disk; not a Nix path.
    hashedPasswordFile = "/var/lib/kun-credentials/maint.hash";
  };

  services.openssh.settings = {
    PasswordAuthentication = lib.mkForce true;
    PermitRootLogin = lib.mkForce "no";
    # The base opens port 22 only on the management interface.
    AllowUsers = [ "kun-maint@${subnet}" ] ++ lib.optional (bastion != null) "kun-maint@${bastion.address}";
    MaxAuthTries = 3;
  };
}
