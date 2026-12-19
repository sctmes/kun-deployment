umask 077
if [[ $# == 3 && $1 == test-small-1 ]]; then
  set -- test-small-1 standalone "$2" "$3"
fi
if [[ $# != 4 ]]; then
  echo "Usage: kun-assemble SITE NODE RUNTIME_TAR_ZST_OR_HTTPS_URL OUTPUT_TAR_ZST" >&2
  exit 2
fi
case "$1/$2" in
  test-small-1/standalone|ningfu-phase1/server-01|ningfu-phase1/server-02|ningfu-phase1/manager) ;;
  *) echo "Unknown site or node: $1/$2" >&2; exit 2 ;;
esac
export KUN_SITE=$1 KUN_NODE=$2
src=$3
out=$(realpath -m -- "$4")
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
  modules/first-start-auto.sh modules/first-start-state.sh modules/reactor.nix \
  modules/small1.nix; do
  tar --zstd -xOf "$src" "$name" > "$work/runtime/$name"
  if [[ ! -s "$work/runtime/$name" ]]; then
    echo "Missing or empty runtime file: $name" >&2
    exit 2
  fi
done
export KUN_RUNTIME_DIRECTORY="$work/runtime"
echo "Preparing NixOS, disk layout and installer for $KUN_SITE/$KUN_NODE..." >&2
roots=$(timeout 45m nix --extra-experimental-features 'nix-command flakes' build --impure --no-link \
  --print-out-paths --option accept-flake-config false --option connect-timeout 20 \
  --expr \
  '(builtins.getFlake ("path:" + builtins.getEnv "KUN_ASSEMBLY_FLAKE")).lib.bundleRoots {
    site = builtins.getEnv "KUN_SITE";
    nodeName = builtins.getEnv "KUN_NODE";
    runtime = builtins.path { path = /. + builtins.getEnv "KUN_RUNTIME_DIRECTORY"; name = "kun-runtime-input"; };
  }')
{
  for name in system disko installer; do
    printf '%s\t%s\n' "$name" "$(readlink -- "$roots/$name")"
  done
} > "$work/bundle/store-roots.tsv"
mapfile -t paths < <(cut -f2 "$work/bundle/store-roots.tsv")
nix-store --query --requisites "${paths[@]}" > "$work/dependencies"
mapfile -t dependencies < "$work/dependencies"
nix-store --export "${dependencies[@]}" > "$work/bundle/store.export"
members=(store-roots.tsv store.export)
if [[ $KUN_SITE == ningfu-phase1 ]]; then
  nix --extra-experimental-features "nix-command flakes" eval --impure --raw --expr '
    let f = builtins.getFlake ("path:" + builtins.getEnv "KUN_ASSEMBLY_FLAKE");
    in f.lib.ningfuInstallIdentity (builtins.getEnv "KUN_NODE")' > "$work/bundle/identity.tsv"
  install -m644 "$KUN_FIELD_INSTALLER" "$work/bundle/install.sh"
  members+=(identity.tsv install.sh)
fi
tar --zstd -cf "$work/package.tar.zst" -C "$work/bundle" "${members[@]}"
ln -T -- "$work/package.tar.zst" "$out"
printf '%s\n' "$out"
