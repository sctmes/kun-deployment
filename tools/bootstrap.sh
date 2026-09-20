#!/usr/bin/env bash
set -euo pipefail

die() {
  printf 'bootstrap error: %s\n' "$*" >&2
  exit 1
}

if (( $# != 3 )); then
  die "usage: deployment-bootstrap ARCHIVE DIGEST_FILE CACHE_PUBLIC_KEY"
fi

archive=$1
digest_file=$2
public_key_file=$3
[[ -f $archive && ! -L $archive ]] || die "archive is not a regular file"
[[ -f $digest_file && ! -L $digest_file ]] || die "digest is not a regular file"
[[ -f $public_key_file && ! -L $public_key_file ]] || die "cache public key is not a regular file"

mapfile -t digest_lines < "$digest_file"
(( ${#digest_lines[@]} == 1 )) || die "digest file must contain exactly one line"
expected=${digest_lines[0]}
[[ $expected =~ ^[0-9a-f]{64}$ ]] || die "digest file is malformed"
read -r actual _ < <(sha256sum -- "$archive")
[[ $actual == "$expected" ]] || die "archive SHA-256 does not match"

staging=$(mktemp -d /tmp/kun-bootstrap.XXXXXXXX)
succeeded=false
finish() {
  if [[ $succeeded == true ]]; then
    rm -rf -- "$staging"
  else
    printf 'preserved bootstrap staging: %s\n' "$staging" >&2
  fi
}
trap finish EXIT

names=$staging/archive.names
types=$staging/archive.types
tar --quoting-style=escape -tzf "$archive" > "$names"
tar --quoting-style=escape -tvzf "$archive" > "$types"

while IFS= read -r member; do
  [[ $member == kun-small-1 || $member == kun-small-1/ || $member == kun-small-1/* ]] || die "archive member is outside the bundle root"
  [[ $member != /* && $member != *//* && $member != */../* && $member != */.. && $member != ../* && $member != *'/./'* && $member != */. ]] || die "archive member path is unsafe"
  [[ $member != *[!A-Za-z0-9_./+-]* ]] || die "archive member name contains unsupported characters"
  case "$member" in
    kun-small-1|kun-small-1/|kun-small-1/cache/|kun-small-1/cache/nar/|kun-small-1/cache/log/|kun-small-1/cache/realisations/|kun-small-1/manifest.json|kun-small-1/store-roots|kun-small-1/cache-public-key|kun-small-1/kexec.tar.gz|kun-small-1/cache/nix-cache-info|kun-small-1/cache/*.narinfo|kun-small-1/cache/nar/*) ;;
    *) die "archive contains an unexpected payload" ;;
  esac
done < "$names"

while IFS= read -r listing; do
  case ${listing:0:1} in
    -|d) ;;
    *) die "archive contains a link or abnormal node" ;;
  esac
done < "$types"

tar --no-same-owner --no-same-permissions --delay-directory-restore -xzf "$archive" -C "$staging"
bundle=$staging/kun-small-1
for required in manifest.json store-roots cache-public-key kexec.tar.gz cache/nix-cache-info; do
  [[ -f $bundle/$required && ! -L $bundle/$required ]] || die "required bundle material is missing"
done
shopt -s nullglob
narinfos=("$bundle"/cache/*.narinfo)
nars=("$bundle"/cache/nar/*)
(( ${#narinfos[@]} )) || die "binary cache has no path metadata"
(( ${#nars[@]} )) || die "binary cache has no NAR payload"

mapfile -t external_key_lines < "$public_key_file"
mapfile -t embedded_key_lines < "$bundle/cache-public-key"
(( ${#external_key_lines[@]} == 1 && ${#embedded_key_lines[@]} == 1 )) || die "cache public key is malformed"
public_key=${external_key_lines[0]}
[[ $public_key == "${embedded_key_lines[0]}" && $public_key =~ ^[^[:space:]:]+:[A-Za-z0-9+/]+={0,2}$ ]] || die "cache public key does not match bundle"

declare -A roots=()
while IFS=$'\t' read -r role store_path extra; do
  [[ -z ${extra:-} && -n $role && $store_path == /nix/store/* && -z ${roots[$role]+set} ]] || die "store-roots inventory is malformed"
  roots[$role]=$store_path
done < "$bundle/store-roots"
for role in system disko tools installer kexec; do
  [[ -n ${roots[$role]+set} ]] || die "store-roots inventory is incomplete"
done
(( ${#roots[@]} == 5 )) || die "store-roots inventory has unexpected roles"

cache_uri=file://$bundle/cache
ordered_roots=("${roots[system]}" "${roots[disko]}" "${roots[tools]}" "${roots[installer]}" "${roots[kexec]}")
nix store verify --store "$cache_uri" --recursive --sigs-needed 1 --trusted-public-keys "$public_key" "${ordered_roots[@]}"
nix copy --option trusted-public-keys "$public_key" --from "$cache_uri" "${ordered_roots[@]}"
tool=${roots[tools]}/bin/deployment-ops
case ${NIX_REMOTE:-} in
  local\?root=*) tool=${NIX_REMOTE#local?root=}$tool ;;
esac
"$tool" verify --bundle "$bundle" --cache-public-key "$public_key_file" --import-store

succeeded=true
