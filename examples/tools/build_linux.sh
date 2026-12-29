#!/bin/sh
# Cross-build the static musl Linux standalone pure-Fire drop-in CLI tools
# (aarch64 or x86_64) directly via ./firec build --release --target.
set -eu
cd "$(dirname "$0")/../.."
[ -x .fire-build/firec ] || { echo 'Run ./bootstrap/build.sh first.' >&2; exit 1; }
command -v zig >/dev/null 2>&1 || { echo 'Install zig first (brew install zig).' >&2; exit 1; }
arch=${FIRE_LINUX_ARCH:-aarch64}
case "$arch" in
    aarch64) firec_target=linux-arm64; default_out=.fire-build/tools-linux-arm64 ;;
    x86_64) firec_target=linux-x64; default_out=.fire-build/tools-linux-x64 ;;
    *) echo "Unsupported FIRE_LINUX_ARCH: $arch (use aarch64 or x86_64)" >&2; exit 2 ;;
esac
out=${1:-$default_out}
mkdir -p "$out"

set --
for tool in fgrep ffd fdu fjq fawk fsed; do
    ./firec build --release --target "$firec_target" "examples/tools/pure/$tool.fire" -o "$out/$tool" &
    set -- "$@" "$!"
done
failed=0
for pid do
    wait "$pid" || failed=1
done
[ "$failed" = 0 ] || exit 1

echo "Built Linux $arch fgrep ffd fdu fjq fawk fsed in $out/"
