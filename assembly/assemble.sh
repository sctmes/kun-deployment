umask 077
if [[ $# != 3 ]]; then
  echo "Usage: kun-assemble SITE RUNTIME_TAR_ZST_OR_HTTPS_URL OUTPUT_TAR_ZST" >&2
  exit 2
fi
case "$1" in
  test-small-1|ningfu-phase1) ;;
  *) echo "Unknown site: $1" >&2; exit 2 ;;
esac
export KUN_SITE=$1
src=$2
out=$(realpath -m -- "$3")
if [[ -e "$out" || -L "$out" ]]; then
  echo "Output already exists: $out" >&2
  exit 2
fi
dir=$(dirname -- "$out")
if [[ ! -d "$dir" || ! -w "$dir" ]]; then
  echo "Output directory is not writable: $dir" >&2
  exit 2
fi
work=$(mktemp -d -- "$dir/.kun-assembly.XXXXXX")
trap 'rm -rf -- "$work"' EXIT
export GIT_TERMINAL_PROMPT=0 GIT_SSH_COMMAND='ssh -o BatchMode=yes'
if [[ "$src" == https://* ]]; then
  curl --fail --show-error --silent --location --proto '=https' --proto-redir '=https' \
    --connect-timeout 20 --max-time 300 --output "$work/runtime.tar.zst" "$src"
  src=$work/runtime.tar.zst
fi
mkdir "$work/runtime" "$work/bundle"
# Only fixed runtime and module members are copied, never arbitrary archive paths.
mkdir "$work/runtime/modules"
for name in kun order_statistics.surli extension.surql \
  modules/kun-runtime.nix modules/witnessed-business.nix modules/witnessed-activation.nix \
  modules/witnessed-replication.nix modules/witness-resource.nix modules/first-start.nix \
  modules/first-start-auto.sh modules/first-start-state.sh modules/witnessed-rejoin.sh modules/reactor.nix \
  modules/small1.nix; do
  tar --zstd -xOf "$src" "$name" > "$work/runtime/$name"
  if [[ ! -s "$work/runtime/$name" ]]; then
    echo "Missing or empty runtime file: $name" >&2
    exit 2
  fi
done
export KUN_RUNTIME_DIRECTORY="$work/runtime"
echo "Preparing NixOS, disk layout and installer for $KUN_SITE..." >&2
roots=$(timeout 45m nix --extra-experimental-features 'nix-command flakes' build --impure --no-link \
  --print-out-paths --option accept-flake-config false --option connect-timeout 20 \
  --expr \
  '(builtins.getFlake ("path:" + builtins.getEnv "KUN_ASSEMBLY_FLAKE")).lib.bundleRoots {
    site = builtins.getEnv "KUN_SITE";
    runtime = builtins.path { path = /. + builtins.getEnv "KUN_RUNTIME_DIRECTORY"; name = "kun-runtime-input"; };
  }')
# One closure over all selected systems and the shared installer.
paths=("$(readlink -- "$roots/installer")")
metadata=(store-roots.tsv)
if [[ -f $roots/install.sh ]]; then
  install -m644 "$roots/install.sh" "$work/bundle/install.sh"
  install -m644 "$roots/site.tsv" "$work/bundle/site.tsv"
  metadata=(install.sh site.tsv store-roots.tsv)
fi
{
  printf 'installer\t%s\n' "${paths[0]}"
  for system_link in "$roots"/*/system; do
    node=${system_link%/system}
    node_name=${node##*/}
    system=$(readlink -- "$system_link")
    disko=$(readlink -- "$node/disko")
    fresh_disko=$disko
    if [[ -L $node/fresh-disko ]]; then
      fresh_disko=$(readlink -- "$node/fresh-disko")
      paths+=("$fresh_disko")
    fi
    printf '%s\t%s\t%s\t%s\n' "$node_name" "$system" "$disko" "$fresh_disko"
    paths+=("$system" "$disko")
    if [[ -f $node/identity.tsv ]]; then
      install -Dm644 "$node/identity.tsv" "$work/bundle/nodes/$node_name.tsv"
      metadata+=("nodes/$node_name.tsv")
    fi
  done
} > "$work/bundle/store-roots.tsv"
nix-store --query --requisites "${paths[@]}" > "$work/dependencies"
mapfile -t dependencies < "$work/dependencies"
nix-store --export "${dependencies[@]}" > "$work/bundle/store.export"
tar --zstd -cf "$work/package.tar.zst" -C "$work/bundle" "${metadata[@]}" store.export
ln -T -- "$work/package.tar.zst" "$out"
printf '%s\n' "$out"
