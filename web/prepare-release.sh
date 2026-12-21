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
  404) tag=$(<web/installer-preview.txt);;
  *) printf 'GitHub latest lookup failed (HTTP %s).\n' "$status" >&2; exit 1;;
esac
if [[ ! $tag =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]]; then
  printf 'Invalid installer release tag.\n' >&2
  exit 1
fi
curl -q --fail --silent --show-error --location --max-time 30 \
  --output "$work/ningfu-inventory.json" \
  "https://raw.githubusercontent.com/$repo/$tag/assembly/ningfu-inventory.json"
printf '%s\n' "$tag" > "$work/tag.txt"
mkdir -p web/.release
mv "$work/ningfu-inventory.json" "$work/tag.txt" web/.release/
