#!/bin/sh
# Build the five standalone pure-Fire drop-in CLI utilities directly via
# ./firec build --release, alongside fnav, on macOS arm64 or Linux (x64/arm64).
set -eu
cd "$(dirname "$0")/../.."
[ -x .fire-build/firec ] || { echo 'Run ./bootstrap/build.sh first.' >&2; exit 1; }
out=${1:-.fire-build/tools}
mkdir -p "$out"
work=$(mktemp -d .fire-build/tools.XXXXXXXX)
trap 'rm -rf "$work"' EXIT
trap 'exit 1' HUP INT TERM

host=$(uname -sm)
case $host in
    'Darwin arm64')
        os_name=darwin
        os_sys=runtime/tools/sys_darwin.fire
        sdk=$(/usr/bin/xcrun --sdk macosx --show-sdk-path)
        version=$(/usr/bin/xcrun --sdk macosx --show-sdk-version)
        macos_min=${MACOSX_DEPLOYMENT_TARGET:-26.0} ;;
    'Linux x86_64'|'Linux aarch64')
        os_name=linux
        os_sys=runtime/tools/sys_linux.fire ;;
    *) echo "unsupported host for native tools build: $host" >&2; exit 1 ;;
esac

link_tool() {
    target_bin=$1
    shift
    if [ "$os_name" = darwin ]; then
        /usr/bin/ld -arch arm64 -platform_version macos "$macos_min" "$version" \
            -syslibroot "$sdk" "$@" -o "$work/$target_bin" -lSystem -dead_strip -dead_strip_dylibs
    else
        "${CC:-cc}" "$@" -o "$work/$target_bin" -pthread -Wl,-O1 -s
    fi
    mv -f "$work/$target_bin" "$out/$target_bin"
}

# Pure-Fire drop-in CLIs (sequential in CI to avoid Z3 wall-clock contention on 3-vCPU runners)
jobs=${FIRE_TOOLS_JOBS:-}
if [ -z "$jobs" ]; then
    if [ -n "${CI:-}" ]; then jobs=1; else jobs=5; fi
fi
if [ "$jobs" -le 1 ]; then
    for tool in fgrep ffd fdu fjq fawk; do
        ./firec build --release "examples/tools/pure/$tool.fire" -o "$out/$tool"
    done
else
    set --
    for tool in fgrep ffd fdu fjq fawk; do
        ./firec build --release "examples/tools/pure/$tool.fire" -o "$out/$tool" &
        set -- "$@" "$!"
    done
    failed=0
    for pid do
        wait "$pid" || failed=1
    done
    [ "$failed" = 0 ] || exit 1
fi

# fnav (preserved)
sed '/^-- Use cJSON/,$d' harness/base.fire > "$work/base.fire"
nav=examples/tools/nav
cat "$nav/rank.fire" "$nav/proof.fire" | .fire-build/firec --check
cat "$work/base.fire" "$os_sys" examples/tools/fault.fire examples/tools/tree.fire \
    "$nav/rank.fire" "$nav/index.fire" "$nav/query.fire" "$nav/climb.fire" \
    examples/tools/fnav.fire > "$work/fnav.fire"
.fire-build/firec --system < "$work/fnav.fire" > "$work/fnav.o"
if [ "$os_name" = linux ]; then
    "${CC:-cc}" -std=c11 -O3 -Wall -Wextra -Werror -pthread -c runtime/tools/linux_sys.c -o "$work/linux_sys.o"
    link_tool fnav "$work/fnav.o" "$work/linux_sys.o"
else
    link_tool fnav "$work/fnav.o"
fi

echo "Built fgrep ffd fdu fjq fawk fnav in $out/"
