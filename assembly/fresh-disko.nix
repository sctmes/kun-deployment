{ pkgs, systemDisk, dataDisk, disko }:
assert systemDisk != dataDisk;
pkgs.writeTextFile {
  name = "kun-fresh-site-disko";
  executable = true;
  text = ''
    #!${pkgs.runtimeShell}
    set -euo pipefail
    export PATH=${pkgs.lib.makeBinPath [ pkgs.coreutils pkgs.util-linux ]}
    system_disk=${pkgs.lib.escapeShellArg systemDisk}
    data_disk=${pkgs.lib.escapeShellArg dataDisk}
    ${builtins.readFile ./clear-data-disk.sh}
    exec ${disko}
  '';
}
