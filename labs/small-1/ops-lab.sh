set -euo pipefail
usage() {
  printf '%s\n' 'small1-lab list' 'small1-lab run SMALL1_HANDOFF IMS_HANDOFF PINNED_STOCK_LIVE NEW_RESULTS_DIRECTORY'
}
case "${1:-}" in
  list) [[ $# == 1 ]]; usage; printf 'Pinned stock ISO: %s\n' "$KUN_LAB_STOCK_ISO"; exit 0 ;;
  run) [[ $# == 5 ]] || { usage >&2; exit 2; } ;;
  *) usage >&2; exit 2 ;;
esac
[[ -r /dev/kvm && -w /dev/kvm ]] || { echo 'Linux KVM access required' >&2; exit 1; }
handoff=$(realpath -e -- "$2")
peer=$(realpath -e -- "$3")
iso=$(realpath -e -- "$4")
[[ "$iso" == "$KUN_LAB_STOCK_ISO" && -d "$iso/iso" ]] || { echo 'Use the stock-live ISO pinned by this flake' >&2; exit 1; }
package="$KUN_LAB_KUN/environments/deployment/cluster3/package.sh"
bash "$package" verify "$handoff/fixed-bundle" "$handoff/fixed-trust.pub" "$handoff/fixed-roots"
bash "$package" verify "$handoff/upgrade-bundle" "$handoff/upgrade-trust.pub" "$handoff/upgrade-roots"
bash "$package" verify "$peer/bundle" "$peer/trust.pub" "$peer/expected-roots"
mkdir -m 700 -- "$5"
results=$(realpath -e -- "$5")
export KUN_LAB_RESULTS="$results" KUN_LAB_ISO="$iso" KUN_PEER_HANDOFF="$peer"
export KUN_LAB_BUNDLE="$handoff/fixed-bundle" KUN_LAB_ROOTS="$handoff/fixed-roots"
export KUN_LAB_PUBLIC_KEY="$handoff/fixed-trust.pub" KUN_UPGRADE_HANDOFF="$handoff"
export XDG_RUNTIME_DIR
XDG_RUNTIME_DIR=$(mktemp -d /tmp/kun-s1-XXXXXX)
trap 'rm -rf -- "$XDG_RUNTIME_DIR"' EXIT
unset PYTHONOPTIMIZE
cd "$results"
"$KUN_LAB_DRIVER" --config "$KUN_LAB_DRIVER_CONFIG" -o "$results" 2>&1 | tee scenario.log
