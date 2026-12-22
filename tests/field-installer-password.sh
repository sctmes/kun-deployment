#!/usr/bin/env bash
# Simulate external boundaries, not a hardware installation.
set -euo pipefail
[[ $# == 1 && -x $1 ]] || { echo "Usage: $0 PATH_TO_MKPASSWD" >&2; exit 2; }
installer=$(cd "$(dirname "$0")/../assembly"; pwd)/install.sh
mock=$(mktemp -d)
trap 'rm -rf -- "$mock"' EXIT
export MOCK="$mock" MKPASSWD=$1
export PATH="$mock/bin:$PATH" TMPDIR="$mock/tmp"
mkdir -p "$mock/bin" "$TMPDIR" "$mock/fixture/nodes"
printf 'ningfu-phase1\t宁福一期\t1\n' > "$mock/fixture/site.tsv"
printf '198.51.100.11\t/dev/disk/by-id/wwn-fixture-01\t/dev/disk/by-id/wwn-data-fixture-01\n' > "$mock/fixture/nodes/server-01.tsv"
printf '198.51.100.12\t/dev/disk/by-id/wwn-fixture-02\t/dev/disk/by-id/wwn-data-fixture-02\n' > "$mock/fixture/nodes/server-02.tsv"
printf '198.51.100.13\t/dev/disk/by-id/wwn-fixture-03\t\n' > "$mock/fixture/nodes/server-03.tsv"
printf 'installer\t/nix/store/%032d-installer\nserver-01\t/nix/store/%032d-system-01\t/nix/store/%032d-disko-01\t/nix/store/%032d-fresh-disko-01\nserver-02\t/nix/store/%032d-system-02\t/nix/store/%032d-disko-02\t/nix/store/%032d-fresh-disko-02\nserver-03\t/nix/store/%032d-system-03\t/nix/store/%032d-disko-03\t/nix/store/%032d-disko-03\n' 0 0 0 0 0 0 0 0 0 0 > "$mock/fixture/store-roots.tsv"
touch "$mock/fixture/store.export"
tar --zstd -C "$mock/fixture" -cf "$mock/site.tar.zst" site.tsv store-roots.tsv nodes/server-01.tsv nodes/server-02.tsv nodes/server-03.tsv store.export
# Redirect store executables to test shims without writing to the Nix store.
# shellcheck disable=SC2016
sed 's|"${roots\[installer\]}/bin/|"$MOCK/bin/|g' "$installer" > "$mock/install.sh"
cat > "$mock/bin/sshpass" <<'STUB'
#!/usr/bin/env bash
[[ "${SSHPASS:-}" == 'live fixture' ]]
[[ "${*: -2:1}" == "nixos@$EXPECTED_IP" ]]
[[ "${*: -1}" == *VARIANT_ID* && "${*: -1}" != *lsblk* ]]
STUB
cat > "$mock/bin/sudo" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail
if [[ $1 == --preserve-env=SSHPASS ]]; then
  [[ $SSHPASS == 'live fixture' ]]
  [[ "${*: -1}" == "nixos@$EXPECTED_IP" ]]
  [[ " $* " == *" /nix/store/00000000000000000000000000000000-system-$EXPECTED_NODE "* ]]
  [[ " $* " == *" /nix/store/00000000000000000000000000000000-$EXPECTED_DISKO-$EXPECTED_NODE "* ]]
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
  export EXPECTED_DISKO=disko
  if [[ $result == fresh && $EXPECTED_NODE != 03 ]]; then
    EXPECTED_DISKO=fresh-disko
  fi
  shift 2
  rm -f "$mock/case"
  if printf '%b' "$input" | bash -x "$mock/install.sh" "$mock/site.tar.zst" "server-$EXPECTED_NODE" "$@" > "$mock/log" 2>&1; then
    [[ $result != reject && $(cat "$mock/case") == "$result" ]]
  else
    [[ $result == reject && ! -e $mock/case ]]
  fi
  grep -qE "site fixture|live fixture|[$]y[$]" "$mock/log" && exit 1
  [[ -z $(ls -A "$TMPDIR") ]]
}
export EXPECTED_IP=198.51.100.11 EXPECTED_NODE=01
testcase ordinary 'live fixture\nserver-01\n site fixture \n site fixture \n'
testcase fresh 'live fixture\nserver-01\n全新站点\n site fixture \n site fixture \n' --new-site
grep -q '本次也将清空的数据盘：/dev/disk/by-id/wwn-data-fixture-01' "$mock/log"
testcase reject 'live fixture\nwrong-node\n全新站点\n site fixture \n site fixture \n' --new-site
testcase reject 'live fixture\nserver-01\n全新站点\n site fixture \nwrong\n' --new-site
testcase reject 'live fixture\nserver-01\nno\n site fixture \n site fixture \n' --new-site
testcase reject 'live fixture\nserver-01\n site fixture \nwrong\n'
testcase reject 'live fixture\nserver-01\nlive fixture\nlive fixture\n'
testcase reject 'live fixture\nserver-01\n\n\n'
export EXPECTED_IP=198.51.100.12 EXPECTED_NODE=02
testcase ordinary 'live fixture\nserver-02\n site fixture \n site fixture \n'
grep -q '声明的系统盘：/dev/disk/by-id/wwn-fixture-02' "$mock/log"
grep -q '本次也将清空的数据盘' "$mock/log" && exit 1
export EXPECTED_IP=198.51.100.13 EXPECTED_NODE=03
testcase fresh 'live fixture\nserver-03\n全新站点\n site fixture \n site fixture \n' --new-site
grep -q '本次也将清空的数据盘' "$mock/log" && exit 1
if bash "$mock/install.sh" "$mock/site.tar.zst" unknown </dev/null; then exit 1; fi
if bash "$mock/install.sh" "$mock/site.tar.zst" 192.0.2.11 server-01 </dev/null; then exit 1; fi
echo 'installer credential and fresh-site boundaries passed'
