#!/usr/bin/env bash
set -euo pipefail
# Run from the operator's Linux/WSL Nix host, not from the target.
set +x # Never echo credential handling, even if invoked with bash -x.
if [[ $# != 3 && ( $# != 4 || ${4-} != --new-site ) ]]; then
  echo "Usage: bash install.sh BUNDLE.tar.zst LIVECD_IPV4 CONFIRM_NODE [--new-site]" >&2
  exit 2
fi
bundle=$1
target=$2
confirm=$3
new_site=${4-}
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
IFS= read -rsp '请输入服务器 U 盘系统的临时密码（输入不显示）: ' SSHPASS
printf '\n' >&2
export SSHPASS
# Use a temporary first-use host key for this run; reject changes within the run.
opts=(-o "UserKnownHostsFile=$work/known_hosts" -o GlobalKnownHostsFile=/dev/null -o StrictHostKeyChecking=accept-new -o UpdateHostKeys=no)
"${roots[installer]}/bin/sshpass" -e ssh -n -F /dev/null "${opts[@]}" "nixos@$target" \
  "test \"\$(. /etc/os-release; printf %s \"\$VARIANT_ID\")\" = installer && test -b '$disk' && lsblk -d -o NAME,SIZE,MODEL '$disk'"
echo '将清空上面显示的系统盘。核对无误后，输入节点名继续:' >&2
read -r checked
[[ $checked == "$node" ]] || exit 2
if [[ $new_site == --new-site ]]; then
  echo '仅在整个站点从零安装、确认没有旧节点仍在服务时，输入「全新站点」。重装或替换单台机器请退出，重新运行不带 --new-site 的命令。' >&2
  read -r checked
  [[ $checked == '全新站点' ]] || exit 2
fi

# NixOS reads the hash from the installed root, never from a store path.
# Only the LiveCD password is exported for sshpass; the site password is not.
umask 077
unset site_password repeated
IFS= read -rsp '请输入维护者提供的站点登录密码（不是 U 盘临时密码，输入不显示）: ' site_password
printf '\n' >&2
IFS= read -rsp '请再输入一次站点登录密码: ' repeated
printf '\n' >&2
if [[ -z $site_password || $site_password != "$repeated" || $site_password == "$SSHPASS" ]]; then
  echo '站点密码必须非空、两次一致，且不能与 U 盘临时密码相同。未开始安装。' >&2
  exit 2
fi
# Preserve standard permissions when nixos-anywhere extracts these parents.
install -d -m755 "$work/extra" "$work/extra/var" "$work/extra/var/lib"
install -d -m700 "$work/extra/var/lib/kun-credentials"
hashfile=$work/extra/var/lib/kun-credentials/maint.hash
printf '%s\n' "$site_password" | "${roots[installer]}/bin/mkpasswd" --method=yescrypt --stdin > "$hashfile"
unset site_password repeated
if ! grep -q '^[$]y[$]' "$hashfile"; then
  echo '无法生成站点登录凭据。未开始安装。' >&2
  exit 2
fi
if [[ $new_site == --new-site ]]; then
  install -m600 /dev/null "$work/extra/var/lib/kun-new-site-pending"
fi

args=()
for option in "${opts[@]}"; do
  [[ $option == -o ]] || args+=(--ssh-option "$option")
done
sudo --preserve-env=SSHPASS "${roots[installer]}/bin/nixos-anywhere" \
  --env-password --build-on local --no-substitute-on-destination --extra-files "$work/extra" \
  --option substitute false --phases kexec,disko,install --store-paths \
  "${roots[disko]}" "${roots[system]}" "${args[@]}" "nixos@$target"
echo '安装完成。请关机，拔掉安装 U 盘，再开机。'
