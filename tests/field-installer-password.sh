#!/usr/bin/env bash
# Simulate external boundaries, not a hardware installation.
set -euo pipefail
[[ $# == 1 && -x $1 ]] || { echo "Usage: $0 PATH_TO_MKPASSWD" >&2; exit 2; }
installer=$(cd "$(dirname "$0")/../assembly"; pwd)/install.sh
mock=$(mktemp -d)
trap 'rm -rf -- "$mock"' EXIT
export MOCK="$mock" MKPASSWD=$1
export PATH="$mock/bin:$PATH" TMPDIR="$mock/tmp"
mkdir -p "$mock/bin" "$TMPDIR"
cat > "$mock/bin/tar" <<'STUB'
#!/usr/bin/env bash
case "${@: -1}" in
  identity.tsv) printf 'ningfu-phase1\tserver-01\t/dev/disk/by-id/wwn-fixture\t192.0.2.11\t198.51.100.11\n' ;;
  store-roots.tsv)
    printf '%s\t/nix/store/00000000000000000000000000000000-%s\n' system system disko disko installer installer ;;
  store.export) : ;;
  *) exit 2 ;;
esac
STUB
# Redirect store executables to test shims without writing to the Nix store.
sed 's|"${roots\[installer\]}/bin/|"$MOCK/bin/|g' "$installer" > "$mock/install.sh"
cat > "$mock/bin/sshpass" <<'STUB'
#!/usr/bin/env bash
[[ "${SSHPASS:-}" == 'live fixture' ]]
STUB
cat > "$mock/bin/sudo" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail
if [[ $1 == --preserve-env=SSHPASS ]]; then
  [[ $SSHPASS == 'live fixture' ]]
  while [[ $1 != --extra-files ]]; do shift; done
  hashfile=$2/var/lib/kun-credentials/maint.hash
  [[ $(stat -c %a "$hashfile") == 600 ]]
  [[ $(stat -c %a "${hashfile%/*}") == 700 ]]
  [[ $(stat -c %a "$2/var/lib") == 755 ]]
  [[ $(cat "$hashfile") == '$y$'* ]]
  [[ $("$MKPASSWD" --method=yescrypt --salt "$(cat "$hashfile")" --stdin <<< ' site fixture ') == "$(cat "$hashfile")" ]]
  if [[ -f $2/var/lib/kun-new-site-pending ]]; then echo fresh; else echo ordinary; fi > "$MOCK/case"
else
  cat >/dev/null
fi
STUB
for cmd in nix nix-store; do printf '#!/usr/bin/env bash\ntrue\n' > "$mock/bin/$cmd"; done
chmod +x "$mock/bin/"*
ln -s "$MKPASSWD" "$mock/bin/mkpasswd"

testcase() {
  local result=$1 input=$2
  shift 2
  rm -f "$mock/case"
  if printf '%b' "$input" | bash -x "$mock/install.sh" dummy 192.0.2.11 server-01 "$@" > "$mock/log" 2>&1; then
    [[ $result != reject && $(cat "$mock/case") == "$result" ]]
  else
    [[ $result == reject && ! -e $mock/case ]]
  fi
  ! grep -qE 'site fixture|live fixture|\$y\$' "$mock/log"
  [[ -z $(ls -A "$TMPDIR") ]]
}
testcase ordinary 'live fixture\nserver-01\n site fixture \n site fixture \n'
testcase fresh 'live fixture\nserver-01\n全新站点\n site fixture \n site fixture \n' --new-site
testcase reject 'live fixture\nserver-01\nno\n site fixture \n site fixture \n' --new-site
testcase reject 'live fixture\nserver-01\n site fixture \nwrong\n'
testcase reject 'live fixture\nserver-01\nlive fixture\nlive fixture\n'
testcase reject 'live fixture\nserver-01\n\n\n'
echo 'installer credential and fresh-site boundaries passed'
