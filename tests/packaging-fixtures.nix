{ pkgs }:
{
  fixture = import ./packaging-fixture.nix {
    inherit pkgs;
    token = "g2";
  };
  kexec = pkgs.runCommand "kun-packaging-kexec" { } ''
    mkdir -p "$out"
    touch "$out/fixture.tar.gz"
  '';
}
