#!/bin/sh
# Build the six standalone pure-Fire drop-in CLI utilities directly via
# ./firec build --release, alongside fnav, on macOS arm64 or Linux (x64/arm64).
# On Linux x64 the six also go to OUT/v3 for x86-64-v3: use those on a CPU with AVX2 and
# BMI2 (2013 and later), they scan faster; the plain ones run on every x64 CPU.
# FIRE_TOOLS_V3=0 leaves them out.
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
        macos_ver=$(/usr/bin/sw_vers -productVersion) ;;
    'Linux x86_64'|'Linux aarch64')
        os_name=linux
        os_sys=runtime/tools/sys_linux.fire ;;
    *) echo "unsupported host for native tools build: $host" >&2; exit 1 ;;
esac

link_tool() {
    target_bin=$1
    shift
    if [ "$os_name" = darwin ]; then
        /usr/bin/ld -arch arm64 -platform_version macos "${macos_ver%%.*}.0" "$version" \
            -syslibroot "$sdk" "$@" -o "$work/$target_bin" -lSystem -dead_strip -dead_strip_dylibs
    else
        "${CC:-cc}" "$@" -o "$work/$target_bin" -pthread -Wl,-O1 -s
    fi
    mv -f "$work/$target_bin" "$out/$target_bin"
}

builds='fgrep ffd fdu fjq fawk fsed'
if [ "$host" = 'Linux x86_64' ] && [ "${FIRE_TOOLS_V3:-1}" != 0 ]; then
    mkdir -p "$out/v3"
    builds="$builds v3/fgrep v3/ffd v3/fdu v3/fjq v3/fawk v3/fsed"
fi
build_tool() {
    case $1 in
        v3/*) ./firec build --release --target linux-x64-v3 "examples/tools/pure/${1#v3/}.fire" -o "$out/$1" ;;
        *) ./firec build --release "examples/tools/pure/$1.fire" -o "$out/$1" ;;
    esac
}

# Pure-Fire drop-in CLIs (sequential in CI to avoid Z3 wall-clock contention on 3-vCPU runners)
jobs=${FIRE_TOOLS_JOBS:-}
if [ -z "$jobs" ]; then
    if [ -n "${CI:-}" ]; then jobs=1; else jobs=5; fi
fi
if [ "$jobs" -le 1 ]; then
    for tool in $builds; do
        build_tool "$tool"
    done
else
    failed=0
    for level in plain v3; do
        set --
        for tool in $builds; do
            case $level:$tool in plain:v3/*) continue ;; v3:v3/*) ;; v3:*) continue ;; esac
            build_tool "$tool" &
            set -- "$@" "$!"
        done
        for pid do
            wait "$pid" || failed=1
        done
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

echo "Built fgrep ffd fdu fjq fawk fsed fnav in $out/"
