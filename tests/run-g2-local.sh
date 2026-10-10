#!/usr/bin/env bash
set -euo pipefail

if (( $# != 2 )); then
  printf 'usage: run-g2-local.sh IMAGE/nixos.qcow2 RUN_DIR\n' >&2
  exit 2
fi
image=$1
run_dir=$2
[[ -f $image && ! -L $image ]] || { printf 'image must be a regular file\n' >&2; exit 1; }
[[ -d $run_dir && ! -L $run_dir ]] || { printf 'run directory must already exist\n' >&2; exit 1; }
[[ $(stat -c %a "$run_dir") == 700 ]] || { printf 'run directory must have mode 0700\n' >&2; exit 1; }
[[ -e /dev/kvm && -r /dev/kvm && -w /dev/kvm ]] || { printf '/dev/kvm is unavailable\n' >&2; exit 1; }
[[ ! -e $run_dir/overlay.qcow2 && ! -e $run_dir/serial.log ]] || { printf 'run directory is not fresh\n' >&2; exit 1; }
sha256sum "$image" > "$run_dir/image.sha256"
qemu-img create -f qcow2 -F qcow2 -b "$(realpath "$image")" "$run_dir/overlay.qcow2" > "$run_dir/overlay.log"
status=0
timeout --signal=TERM 1800 qemu-system-x86_64 \
  -enable-kvm -m 4096 -smp 2 -nographic -no-reboot -nic none \
  -drive "file=$run_dir/overlay.qcow2,if=virtio,format=qcow2" \
  > "$run_dir/serial.log" 2>&1 || status=$?
printf '%s\n' "$status" > "$run_dir/qemu.exit"
if (( status != 0 )) || [[ $(grep -Ec $'^G2_GUEST_EXIT=[0-9]+\r?$' "$run_dir/serial.log") != 1 ]] ||
  ! grep -Fxq -e 'G2_GUEST_EXIT=0' -e $'G2_GUEST_EXIT=0\r' "$run_dir/serial.log" ||
  ! grep -Eq '"exitCode":0' "$run_dir/serial.log"; then
  printf 'G2 failed: qemu exit=%s; inspect %s\n' "$status" "$run_dir/serial.log" >&2
  exit 1
fi
printf 'G2 PASS: image=%s, serial=%s\n' "$run_dir/image.sha256" "$run_dir/serial.log"
