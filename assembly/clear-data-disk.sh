# shellcheck shell=bash disable=SC2154
# Run inside the installer, never at boot. Only the declared data disk and
# its partitions are touched. The normal disko script owns the system disk.
[[ -b $system_disk && -b $data_disk && ! $data_disk -ef $system_disk ]]
[[ $(lsblk -dn -o TYPE -- "$system_disk") == disk && $(lsblk -dn -o TYPE -- "$data_disk") == disk ]]
size=$(blockdev --getsize64 "$data_disk")
edge=$((4 * 1024 * 1024))
[[ $size -ge $((2 * edge)) ]]
# Snapshot the target's partitions before taking away its partition table.
parts=$(lsblk -nrp -o NAME,TYPE -- "$data_disk")
partitions=()
while read -r path type; do
  case $type in
    disk) ;;
    part) partitions+=("$path") ;;
    *) echo "Unexpected data disk layout: $type" >&2; exit 1 ;;
  esac
done <<< "$parts"
for path in "${partitions[@]}"; do wipefs --all -- "$path"; done
wipefs --all -- "$data_disk"
# Internal DRBD v09 metadata has its superblock in the last aligned 4 KiB.
# Clear both edges, including stale GPT and DRBD headers, without overwriting
# the entire RAID volume. This is a provisioning reset, not secure erasure.
dd if=/dev/zero of="$data_disk" bs=1M count=4 conv=notrunc,fsync status=none
dd if=/dev/zero of="$data_disk" bs=1M count=4 seek="$((size - edge))" \
  oflag=seek_bytes conv=notrunc,fsync status=none
blockdev --rereadpt "$data_disk"
