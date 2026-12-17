#!/usr/bin/env bash
# Run on the trusted KUN build host, not on the operator's laptop.
set -euo pipefail
if [[ $# != 4 ]]; then
  echo 'Usage: package-runtime.sh KUN_BINARY OST_MODULE EXTENSION_SQL OUTPUT.tar.zst' >&2
  exit 2
fi
for f in "$1" "$2" "$3"; do
  if [[ ! -f "$f" || ! -s "$f" ]]; then
    echo "Missing runtime input: $f" >&2
    exit 2
  fi
done
# Reject shell wrappers, other architectures, and malformed placeholder files.
elf=$(od -An -v -tx1 -N6 -- "$1" | tr -d ' \n')
machine=$(od -An -v -tx1 -j18 -N2 -- "$1" | tr -d ' \n')
if [[ $elf != 7f454c460201 || $machine != 3e00 ]]; then
  echo 'KUN must be an x86-64 little-endian ELF binary.' >&2
  exit 2
fi
out=$4
work=$(mktemp -d -- "$(dirname -- "$out")/.kun-runtime.XXXXXX")
trap 'rm -rf -- "$work"' EXIT
mkdir "$work/files"
install -m755 -- "$1" "$work/files/kun"
install -m644 -- "$2" "$work/files/order_statistics.surli"
install -m644 -- "$3" "$work/files/extension.surql"
tar --zstd --mtime=@0 --owner=0 --group=0 --numeric-owner \
  -cf "$work/runtime.tar.zst" -C "$work/files" -- kun order_statistics.surli extension.surql
ln -T -- "$work/runtime.tar.zst" "$out"
