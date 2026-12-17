# Render only; compose and exercise on disposable disks before enabling a unit.
{ lib, inventory }:
let
  nodes = inventory.nodes;
  names = builtins.attrNames nodes;
  voters = builtins.filter (name: nodes.${name}.role == "witness") names;
  data = builtins.filter (name: nodes.${name}.role == "data") names;
  settings = name:
    let
      n = nodes.${name};
      address = builtins.head (lib.splitString "/" n.interfaces.business.address);
    in ''
      on ${name} {
        node-id ${toString (lib.lists.findFirstIndex (x: x == name) 0 names)};
        address ${address}:7789;
        ${if n.role == "witness" then "disk none;" else "disk ${n.disks.data.byId}; meta-disk internal;"}
      }
    '';
in
assert builtins.length names == 3 && builtins.length voters == 1 && builtins.length data == 2;
assert builtins.all (name: nodes.${name}.disks ? data) data;
assert builtins.all (name: !(nodes.${name}.disks ? data)) voters;
''
  resource r0 {
    options {
      quorum majority;
      quorum-minimum-redundancy 1;
      on-no-quorum io-error;
      on-no-data-accessible io-error;
      on-suspended-primary-outdated force-secondary;
      auto-promote no;
    }
    net {
      ping-int 1;
      protocol C;
      allow-two-primaries no;
    }
    device /dev/drbd0;
    ${lib.concatMapStrings settings names}
    connection-mesh { hosts ${lib.concatStringsSep " " names}; }
  }
''
