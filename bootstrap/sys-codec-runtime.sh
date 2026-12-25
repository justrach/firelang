#!/bin/sh
# Compile only requested pure-Fire checked codecs (`runtime/sys_codec.fire`) + thin ABI adapter.
set -eu
export LC_ALL=C
root=$1
scratch=$2
imports=$3
target=${4-}
if [ -z "$target" ]; then
    case $(uname -sm) in
        'Darwin arm64') target=macos-arm64 ;;
        'Darwin x86_64') target=macos-x64 ;;
        'Linux x86_64') target=linux-x64 ;;
        'Linux aarch64') target=linux-arm64 ;;
        *) echo 'sys-codec-runtime requires macOS or Linux' >&2; exit 1 ;;
    esac
fi

compiler=$root/.fire-build/firec
[ -x "$compiler" ] || { echo "Missing firec at $compiler" >&2; exit 1; }
src=$root/runtime/sys_codec.fire
abi=$root/runtime/sys_codec_abi.c
work=$(mktemp -d "$scratch/codec.XXXXXXXX")
trap 'rm -rf "$work"' EXIT
trap 'exit 1' HUP INT TERM

case $target in
    macos-arm64) target_flag=; arch=arm64 ;;
    macos-x64) target_flag=--macos-x64; arch=x86_64 ;;
    linux-x64) target_flag=--linux-x64; arch=x86_64 ;;
    linux-arm64) target_flag=--linux-arm64; arch=aarch64 ;;
    *) echo "unsupported codec target: $target" >&2; exit 1 ;;
esac

norm_imports=$(printf '%s\n' "$imports" | awk 'NF {print $NF}')
need_sym() {
    case "
$norm_imports
" in
        *"
_$1
"*|*"
$1
"*) return 0 ;;
        *) return 1 ;;
    esac
}

want_codec() {
    sym=$1; sig=$2; call=$3
    {
        cat "$src"
        printf '\npartial def main%s :=\n  %s\n' "$sig" "$call"
    } > "$work/$sym.fire"
}

set --
if need_sym fire_sys_store_crc32; then
    set -- "$@" -DFIRE_SYS_CODEC_CRC32
    want_codec fire_codec_crc32 '(src: Bytes) : u64' 'codecCrc32(src)'
fi
if need_sym fire_sys_store_adler32; then
    set -- "$@" -DFIRE_SYS_CODEC_ADLER32
    want_codec fire_codec_adler32 '(src: Bytes) : u64' 'codecAdler32(src)'
fi
if need_sym fire_sys_store_base64; then
    set -- "$@" -DFIRE_SYS_CODEC_BASE64
    want_codec fire_codec_base64 '(src: Bytes, dst: MutBytes) : u64' 'codecBase64(src, dst)'
fi
if need_sym fire_sys_store_fnv1a64; then
    set -- "$@" -DFIRE_SYS_CODEC_FNV1A64
    want_codec fire_codec_fnv1a64 '(src: Bytes) : u64' 'codecFnv1a64(src)'
fi
if need_sym fire_sys_f32_to_f16_bits; then
    set -- "$@" -DFIRE_SYS_CODEC_F16
    want_codec fire_codec_f32_to_f16 '(a: u64) : u64' 'codecF32ToF16(a)'
fi
if need_sym fire_sys_f32_to_bf16_bits; then
    set -- "$@" -DFIRE_SYS_CODEC_BF16
    want_codec fire_codec_f32_to_bf16 '(a: u64) : u64' 'codecF32ToBf16(a)'
fi
if need_sym fire_sys_store_base64_decode; then
    set -- "$@" -DFIRE_SYS_CODEC_B64DEC
    want_codec fire_codec_base64_decode '(src: Bytes, dst: MutBytes) : u64' 'codecBase64Decode(src, dst)'
fi

[ "$#" -gt 0 ] || { echo 'sys-codec-runtime: no matching imports' >&2; exit 1; }

# shellcheck source=bootstrap/build-cache.sh
. "$root/bootstrap/build-cache.sh"
case $target in macos-*) c_compiler=/usr/bin/xcrun ;; *) c_compiler=${CC:-cc} ;; esac
if library_find "$c_compiler" "$target" "$@" -- "$root/bootstrap/sys-codec-runtime.sh" "$src" "$abi" "$root/runtime/sys_services.h" "$root/runtime/heap.h" &&
    library_restore "$scratch/sys_codec.a"; then exit 0; fi

# Each codec is proved in its own process, all at the same time.
pids=
for input in "$work"/*.fire; do
    sym=${input##*/}; sym=${sym%.fire}
    "$compiler" ${target_flag:+"$target_flag"} --lib "$sym" < "$input" > "$work/$sym.o" &
    pids="$pids $!"
done
failed=0
for pid in $pids; do wait "$pid" || failed=1; done
[ "$failed" = 0 ] || exit 1

case $target in
    macos-*)
        /usr/bin/xcrun --sdk macosx clang -arch "$arch" -std=c11 -O2 -Wall -Wextra -Werror \
            "$@" -c "$abi" -o "$work/sys_codec_abi.o"
        /usr/bin/xcrun --sdk macosx libtool -static -o "$work/sys_codec.a" "$work"/*.o ;;
    linux-*)
        "${CC:-cc}" -std=c11 -O2 -fPIC -Wall -Wextra -Werror \
            "$@" -c "$abi" -o "$work/sys_codec_abi.o"
        ar rcs "$work/sys_codec.a" "$work"/*.o ;;
esac
library_save "$work/sys_codec.a"
mv -f "$work/sys_codec.a" "$scratch/sys_codec.a"
