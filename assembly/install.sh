#!/usr/bin/env bash
set -euo pipefail
# Run from the operator's Linux/WSL Nix host, not from the target.
if [[ $# != 4 ]]; then
  echo "Usage: bash install.sh BUNDLE.tar.zst LIVECD_IPV4 CONFIRM_NODE ADMIN_PUBLIC_KEY" >&2
  exit 2
fi
bundle=$1
target=$2
confirm=$3
admin_key=$(realpath -- "$4")
[[ -s $admin_key ]]
ssh-keygen -lf "$admin_key" >/dev/null
[[ $target =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] || exit 2
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
for file in identity.tsv store-roots.tsv; do
  tar --zstd -xOf "$bundle" "$file" > "$work/$file"
done
IFS=$'\t' read -r site node disk management business < "$work/identity.tsv"
[[ $site == ningfu-phase1 && $confirm == "$node" && $disk =~ ^/dev/disk/by-id/[a-zA-Z0-9_.:-]+$ ]] || exit 2
[[ $target == "$management" || $target == "$business" ]] || {
  echo "LiveCD address does not match selected node." >&2
  exit 2
}
declare -A roots=()
while IFS=$'\t' read -r name path; do
  [[ $name =~ ^(system|disko|installer)$ && ! ${roots[$name]+present} &&
     $path =~ ^/nix/store/[a-z0-9]{32}-[^/[:space:]]+$ ]] || exit 2
  roots[$name]=$path
done < "$work/store-roots.tsv"
[[ ${#roots[@]} == 3 ]] || exit 2
printf 'Node: %s. Target: %s. System disk: %s.\n' "$node" "$target" "$disk" >&2
tar --zstd -xOf "$bundle" store.export | sudo "$(command -v nix-store)" --option substitute false --import > "$work/imported"
nix --extra-experimental-features nix-command path-info --offline "${roots[system]}" "${roots[disko]}" "${roots[installer]}" >/dev/null
read -rsp '请输入服务器 U 盘系统的临时密码（输入不显示）: ' SSHPASS
printf '\n' >&2
export SSHPASS
# Use a temporary first-use host key for this run; reject changes within the run.
opts=(-o "UserKnownHostsFile=$work/known_hosts" -o GlobalKnownHostsFile=/dev/null -o StrictHostKeyChecking=accept-new -o UpdateHostKeys=no)
"${roots[installer]}/bin/sshpass" -e ssh -n -F /dev/null "${opts[@]}" "nixos@$target" \
  "test \"\$(. /etc/os-release; printf %s \"\$VARIANT_ID\")\" = installer && test -b '$disk' && lsblk -d -o NAME,SIZE,MODEL '$disk'"
echo '将清空上面显示的系统盘。核对无误后，输入节点名继续:' >&2
read -r checked
[[ $checked == "$node" ]] || exit 2
args=()
for option in "${opts[@]}"; do
  [[ $option == -o ]] || args+=(--ssh-option "$option")
done
install -Dm644 "$admin_key" "$work/extra/etc/ssh/authorized_keys.d/root"
sudo --preserve-env=SSHPASS "${roots[installer]}/bin/nixos-anywhere" \
  --env-password --build-on local --no-substitute-on-destination --extra-files "$work/extra" \
  --option substitute false --phases kexec,disko,install --store-paths \
  "${roots[disko]}" "${roots[system]}" "${args[@]}" "nixos@$target"
echo '安装完成。请关机，拔掉安装 U 盘，再开机。'
