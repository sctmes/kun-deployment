umask 077
if [[ $# != 3 || $1 != test-small-1 ]]; then
  echo "Usage: kun-assemble test-small-1 RUNTIME_TAR_ZST_OR_HTTPS_URL OUTPUT_TAR_ZST" >&2
  exit 2
fi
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
# Only the three fixed runtime members are copied, never arbitrary archive paths.
for name in kun order_statistics.surli extension.surql; do
  tar --zstd -xOf "$src" "$name" > "$work/runtime/$name"
  if [[ ! -s "$work/runtime/$name" ]]; then
    echo "Missing or empty runtime file: $name" >&2
    exit 2
  fi
done
export KUN_RUNTIME_DIRECTORY="$work/runtime"
echo "Preparing NixOS, disk layout and installer for test-small-1..." >&2
roots=$(nix --extra-experimental-features 'nix-command flakes' build --impure --no-link \
  --print-out-paths --option accept-flake-config false --option connect-timeout 20 \
  --option stalled-download-timeout 90 --expr \
  '(builtins.getFlake ("path:" + builtins.getEnv "KUN_ASSEMBLY_FLAKE")).lib.small1
    (builtins.path { path = /. + builtins.getEnv "KUN_RUNTIME_DIRECTORY"; name = "kun-runtime-input"; })')
{
  for name in system disko installer; do
    printf '%s\t%s\n' "$name" "$(readlink -- "$roots/$name")"
  done
} > "$work/bundle/store-roots.tsv"
mapfile -t paths < <(cut -f2 "$work/bundle/store-roots.tsv")
nix-store --query --requisites "${paths[@]}" > "$work/dependencies"
mapfile -t dependencies < "$work/dependencies"
nix-store --export "${dependencies[@]}" > "$work/bundle/store.export"
tar --zstd -cf "$work/package.tar.zst" -C "$work/bundle" store-roots.tsv store.export
ln -T -- "$work/package.tar.zst" "$out"
printf '%s\n' "$out"
