{ pkgs, token }:

pkgs.runCommand "kun-packaging-fixture-${token}" { } ''
  mkdir -p "$out/bin" "$out/share"
  printf '%s\n' \
    '#!/usr/bin/env bash' \
    'set -eu' \
    'test "$1" = verify' \
    'printf invoked > "$KUN_TEST_MARKER"' \
    > "$out/bin/deployment-ops"
  chmod 0555 "$out/bin/deployment-ops"
  printf %s ${token} > "$out/share/data"
  ln -s data "$out/share/legitimate-link"
''
