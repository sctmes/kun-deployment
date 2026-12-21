#!/usr/bin/env bash
# Run from the repository root before building or testing the website.
set -euo pipefail
repo=sctmes/kun-deployment
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
status=$(curl -q --silent --show-error --max-time 30 --output "$work/latest.json" \
  --write-out '%{http_code}' "https://api.github.com/repos/$repo/releases/latest")
case "$status" in
  200) tag=$(jq -er '.tag_name | strings' "$work/latest.json");;
  404) printf 'No stable installer Release is marked latest; keep the current website.\n' >&2; exit 1;;
  *) printf 'GitHub latest lookup failed (HTTP %s).\n' "$status" >&2; exit 1;;
esac
if [[ ! $tag =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]]; then
  printf 'Invalid installer release tag.\n' >&2
  exit 1
fi
if [[ $(git rev-parse HEAD) != "$(git rev-parse --verify "refs/tags/$tag^{commit}" 2>/dev/null)" ]] ||
   ! git diff --quiet HEAD --; then
  printf 'Build the website from a clean checkout of latest Release tag %s.\n' "$tag" >&2
  exit 1
fi
cp assembly/ningfu-inventory.json "$work/ningfu-inventory.json"
printf '%s\n' "$tag" > "$work/tag.txt"
mkdir -p web/.release
mv "$work/ningfu-inventory.json" "$work/tag.txt" web/.release/
