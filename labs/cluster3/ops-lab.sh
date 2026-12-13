umask 077

usage() {
  cat <<'USAGE'
ops-lab list
ops-lab build KUN_CHECKOUT NEW_BUILD_DIR
ops-lab build-release KUN_CHECKOUT NEW_BUILD_DIR
ops-lab bundle ARTIFACTS NEW_HANDOFF_DIR
ops-lab bundle-release ARTIFACTS NEW_HANDOFF_DIR
ops-lab verify HANDOFF_DIR
ops-lab run HANDOFF_DIR STOCK_LIVE_ISO NEW_RESULTS_DIR NODE
USAGE
}

fail() { echo "ops-lab: $*" >&2; exit 1; }
absolute_dir() { (cd -- "$1" && pwd -P); }
package="$KUN_LAB_KUN/environments/deployment/cluster3/package.sh"

build() {
  local checkout rev action=$3
  checkout=$(absolute_dir "$1")
  rev=$(git -C "$checkout" rev-parse HEAD)
  [[ $rev == "$KUN_LAB_KUN_REV" ]] || fail "KUN checkout must match lock: $KUN_LAB_KUN_REV"
  local work
  work="$(absolute_dir "$(dirname -- "$2")")/$(basename -- "$2")"
  (
    cd "$checkout"
    # The quoted script executes in the pinned development shell.
    # shellcheck disable=SC2016
    nix develop .#cluster3-packaging --command bash -eu -c '
      p=environments/deployment/cluster3/package.sh
      if [[ ! -e "$1" ]]; then
        "$p" prepare "$1"
      elif [[ ! -f "$1/kun-revision" ]] || [[ $(cat "$1/kun-revision") != "$(git rev-parse HEAD)" ]]; then
        echo "Existing directory is not a prepared build at this revision" >&2
        exit 1
      fi
      "$p" "$2" "$1"
    ' -- "$work" "$action"
  )
}

bundle() (
  local artifacts out secret profile=$3
  artifacts=$(absolute_dir "$1")
  grep -Fxq "profile=$profile" "$artifacts/provenance.txt" || fail "expected $profile build profile"
  grep -Fxq "kun=$KUN_LAB_KUN_REV" "$artifacts/provenance.txt" || fail 'artifacts do not match the locked KUN revision'
  (cd "$artifacts"; sha256sum --strict --check SHA256SUMS)
  mkdir -- "$2"
  out=$(absolute_dir "$2")
  nix-build "$KUN_LAB_SOURCE/lab.nix" -A install --no-out-link \
    --arg nixpkgs "$KUN_LAB_NIXPKGS" --arg disko "$KUN_LAB_DISKO" --arg kun "$KUN_LAB_KUN" \
    --argstr artifacts "$artifacts" > "$out/expected-roots"
  [[ $(wc -l < "$out/expected-roots") == 5 ]] || fail 'expected three node roots, IMS and a disk plan'
  cp -- "$artifacts/SHA256SUMS" "$out/component-sha256"
  cp -- "$artifacts/provenance.txt" "$out/provenance.txt"
  secret=$(mktemp)
  trap 'rm -f -- "$secret"' EXIT
  nix key generate-secret --key-name kun-cluster3-lab-1 > "$secret"
  nix key convert-secret-to-public < "$secret" > "$out/trust.pub"
  KUN_BUNDLE_SIGNING_KEY="$secret" bash "$package" export "$out/bundle" "$out/expected-roots"
  verify "$out"
)

verify() {
  local out
  out=$(absolute_dir "$1")
  grep -Fxq "kun=$KUN_LAB_KUN_REV" "$out/provenance.txt" || fail 'handoff does not match the locked KUN revision'
  bash "$package" verify "$out/bundle" "$out/trust.pub" "$out/expected-roots"
}

run() {
  local out iso results
  out=$(absolute_dir "$1")
  iso=$(absolute_dir "$2")
  [[ $4 =~ ^[123]$ ]] || fail 'node must be 1, 2 or 3'
  [[ -r /dev/kvm && -w /dev/kvm ]] || fail 'a Linux build host with usable KVM is required'
  [[ $iso == "$KUN_LAB_STOCK_ISO" && -d $iso/iso ]] || fail 'use the pinned stock-live package from this flake'
  verify "$out"
  mkdir -- "$3"
  results=$(absolute_dir "$3")
  (
    # Keep upstream Unix sockets private and short even for deep result paths.
    XDG_RUNTIME_DIR=$(mktemp -d /tmp/kun-c3-XXXXXXXX)
    export XDG_RUNTIME_DIR
    trap 'rm -rf -- "$XDG_RUNTIME_DIR"' EXIT
    unset PYTHONOPTIMIZE
    KUN_LAB_RESULTS="$results" KUN_LAB_FAULT_NODE="$4" \
    KUN_LAB_BUNDLE="$out/bundle" KUN_LAB_ROOTS="$out/expected-roots" \
    KUN_LAB_PUBLIC_KEY="$out/trust.pub" KUN_LAB_COMPONENT_HASHES="$out/component-sha256" \
    KUN_LAB_ISO="$iso" \
      "$KUN_LAB_DRIVER" --config "$KUN_LAB_DRIVER_CONFIG" -o "$results" 2>&1 | tee "$results/scenario.log"
  )
}

case "${1:-}" in
  list) [[ $# == 1 ]] || fail 'list takes no arguments'; usage; printf 'KUN revision: %s\nScenarios: cut node 1, 2, or 3 holding both VIP and PD leadership; then lose/restore quorum.\n' "$KUN_LAB_KUN_REV" ;;
  build|build-release) [[ $# == 3 ]] || { usage >&2; exit 2; }; build "$2" "$3" "$1" ;;
  bundle) [[ $# == 3 ]] || { usage >&2; exit 2; }; bundle "$2" "$3" experimental-dev ;;
  bundle-release) [[ $# == 3 ]] || { usage >&2; exit 2; }; bundle "$2" "$3" release-candidate ;;
  verify) [[ $# == 2 ]] || { usage >&2; exit 2; }; verify "$2" ;;
  run) [[ $# == 5 ]] || { usage >&2; exit 2; }; run "$2" "$3" "$4" "$5" ;;
  *) usage >&2; exit 2 ;;
esac
