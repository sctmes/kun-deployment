#!/usr/bin/env bash
set -euo pipefail
# Run from the operator's Linux/WSL Nix host, not from the target.
set +x # Never echo credential handling, even if invoked with bash -x.
if [[ $# != 2 && ( $# != 3 || ${3-} != --new-site ) ]]; then
  echo "用法：bash install.sh BUNDLE.tar.zst NODE [--new-site]" >&2
  exit 2
fi
bundle=$1
node=$2
new_site=${3-}
[[ $node =~ ^[a-z0-9-]+$ && $node != installer ]] || exit 2
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
if ! tar --zstd --occurrence=1 -xOf "$bundle" "nodes/$node.tsv" > "$work/identity.tsv"; then
  echo "安装包里没有这个节点：$node。请从装机页确认节点名。" >&2
  exit 2
fi
IFS=$'\t' read -r target disk data_disk < "$work/identity.tsv"
disk_id='^/dev/disk/by-id/[a-zA-Z0-9_.:-]+$'
[[ $target =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ && $disk =~ $disk_id ]] || exit 2
[[ -z $data_disk || ( $data_disk =~ $disk_id && $data_disk != "$disk" ) ]] || exit 2
tar --zstd --occurrence=1 -xOf "$bundle" site.tsv > "$work/site.tsv"
IFS=$'\t' read -r site site_name revision < "$work/site.tsv"
[[ $site =~ ^[a-z0-9-]+$ && -n $site_name && $revision =~ ^[1-9][0-9]*$ ]] || exit 2
tar --zstd --occurrence=1 -xOf "$bundle" store-roots.tsv > "$work/store-roots.tsv"
declare -A roots=()
store_path='^/nix/store/[a-z0-9]{32}-[^/[:space:]]+$'
while IFS=$'\t' read -r name system disko fresh_disko; do
  case "$name" in
    installer)
      [[ -z ${roots[installer]+present} && $system =~ $store_path && -z $disko && -z $fresh_disko ]] || exit 2
      roots[installer]=$system
      ;;
    "$node")
      [[ -z ${roots[system]+present} && $system =~ $store_path && $disko =~ $store_path && $fresh_disko =~ $store_path ]] || exit 2
      roots[system]=$system
      roots[disko]=$disko
      if [[ $new_site == --new-site ]]; then
        roots[disko]=$fresh_disko
        if [[ -n $data_disk ]]; then
          [[ $fresh_disko != "$disko" ]] || exit 2
        else
          [[ $fresh_disko == "$disko" ]] || exit 2
        fi
      fi
      ;;
  esac
done < "$work/store-roots.tsv"
[[ ${#roots[@]} == 3 ]] || exit 2
printf '现场：%s（装机包 r%s）\n节点：%s\n业务网安装地址：%s\n声明的系统盘：%s\n' "$site_name" "$revision" "$node" "$target" "$disk" >&2
if [[ $new_site == --new-site && -n $data_disk ]]; then
  printf '本次也将清空的数据盘：%s\n' "$data_disk" >&2
fi
tar --zstd -xOf "$bundle" store.export | sudo "$(command -v nix-store)" --option substitute false --import >/dev/null
nix --extra-experimental-features nix-command path-info --offline "${roots[system]}" "${roots[disko]}" "${roots[installer]}" >/dev/null
IFS= read -rsp '请输入服务器 U 盘系统的临时密码（输入不显示）: ' SSHPASS
printf '\n' >&2
export SSHPASS
# Use a temporary first-use host key for this run; reject changes within the run.
opts=(-o "UserKnownHostsFile=$work/known_hosts" -o GlobalKnownHostsFile=/dev/null -o StrictHostKeyChecking=accept-new -o UpdateHostKeys=no)
"${roots[installer]}/bin/sshpass" -e ssh -n -F /dev/null "${opts[@]}" "nixos@$target" \
  "test \"\$(. /etc/os-release; printf %s \"\$VARIANT_ID\")\" = installer"
echo '将清空上面列出的磁盘。确认是你要安装的节点后，输入节点名继续：' >&2
read -r checked
[[ $checked == "$node" ]] || exit 2
if [[ $new_site == --new-site ]]; then
  echo '仅在新站首装，或维护者已批准整站清库且确认旧业务入口均已隔离时，输入「全新站点」。重装或替换单台机器请退出，重新运行不带 --new-site 的命令。' >&2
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
