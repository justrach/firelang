#!/bin/sh
# Assemble only the requested macOS arm64 or Linux (x64/arm64) Fire utilities
# from Z3-proved checked core Fire (--lib) plus the audited C11 OS-syscall
# wrapper. Zero --system, zero .s, zero cJSON.
set -eu
export LC_ALL=C
root=$1
scratch=$2
imports=$3
target=${4-}
host=$(uname -sm)
if [ -z "$target" ]; then
    case $host in
        'Darwin arm64') target=macos-arm64 ;;
        'Linux x86_64') target=linux-x64 ;;
        'Linux aarch64') target=linux-arm64 ;;
        *) echo 'tool runtime requires Apple Silicon or Linux (x64/arm64)' >&2; exit 1 ;;
    esac
fi
compiler=$root/.fire-build/firec
core=$root/examples/tools/core
work=$(mktemp -d "$scratch/tools.XXXXXXXX")
trap 'rm -rf "$work"' EXIT
trap 'exit 1' HUP INT TERM

case $target in
    macos-arm64)
        target_flag=
        arch=arm64 ;;
    linux-x64)
        target_flag=--linux-x64
        arch=x86_64 ;;
    linux-arm64)
        target_flag=--linux-arm64
        arch=aarch64 ;;
    *) echo "unsupported tool target: $target" >&2; exit 1 ;;
esac

norm_imports=$(printf '%s\n' "$imports" | awk 'NF {print $NF}')
need_op() {
    case "
$norm_imports
" in
        *"
_fire_tools_$1
"*|*"
fire_tools_$1
"*) return 0 ;;
        *) return 1 ;;
    esac
}

set -- -DFIRE_TOOLS_RUNTIME
need_grep=0
need_awk=0
need_jq_min=0
need_jq_fast=0
need_tree_du=0
need_tree_fd=0
need_tree_atomic=0

if need_op count; then set -- "$@" -DFIRE_TOOLS_OP_COUNT; need_grep=1; fi
if need_op lines; then set -- "$@" -DFIRE_TOOLS_OP_LINES; need_grep=1; fi
if need_op sum; then set -- "$@" -DFIRE_TOOLS_OP_SUM; need_awk=1; fi
if need_op column; then set -- "$@" -DFIRE_TOOLS_OP_COLUMN; need_awk=1; fi
if need_op select; then set -- "$@" -DFIRE_TOOLS_OP_SELECT; need_jq_min=1; need_jq_fast=1; fi
if need_op jcount; then set -- "$@" -DFIRE_TOOLS_OP_JCOUNT; need_jq_min=1; fi
if need_op jsum; then set -- "$@" -DFIRE_TOOLS_OP_JSUM; need_jq_min=1; fi
if need_op bytes; then set -- "$@" -DFIRE_TOOLS_OP_BYTES; need_tree_du=1; need_tree_atomic=1; fi
if need_op size; then set -- "$@" -DFIRE_TOOLS_OP_SIZE; need_tree_du=1; need_tree_atomic=1; fi
if need_op find; then set -- "$@" -DFIRE_TOOLS_OP_FIND; need_tree_fd=1; need_tree_atomic=1; fi
if need_op names; then set -- "$@" -DFIRE_TOOLS_OP_NAMES; need_tree_fd=1; need_tree_atomic=1; fi

if [ "$#" = 1 ]; then
    echo "tools-runtime: no matching fire_tools_* imports" >&2
    exit 1
fi

# shellcheck source=bootstrap/build-cache.sh
. "$root/bootstrap/build-cache.sh"
case $target in
    macos-arm64) c_compiler=/usr/bin/xcrun ;;
    *) if [ "$host" = "Linux $arch" ]; then c_compiler=${CC:-cc}; else c_compiler=zig; fi ;;
esac
if library_find "$c_compiler" "$target" "${FIRE_TOOLS_ZIG_TRIPLE-}" "$@" -- "$root/bootstrap/tools-runtime.sh" "$core"/*.fire "$core/tools_os.c" &&
    library_restore "$scratch/tools.a"; then exit 0; fi

# Each entry is proved in its own process, all at the same time.
pids=
build_lib() {
    domain=$1
    sym=$2
    sig=$3
    call=$4
    {
        cat "$core/bytes.fire" "$core/$domain.fire"
        printf '\npartial def main%s :=\n  %s\n' "$sig" "$call"
    } > "$work/$sym.fire"
    "$compiler" ${target_flag:+"$target_flag"} --lib "$sym" < "$work/$sym.fire" > "$work/$sym.o" &
    pids="$pids $!"
}

if [ "$need_grep" = 1 ]; then
    build_lib grep fire_grep_count '(buf: Bytes, pat: Bytes, endOff: u64) : u64' 'fire_grep_count(buf, pat, endOff)'
    build_lib grep fire_grep_complete '(buf: Bytes, kept: u64, total: u64) : u64' 'fire_grep_complete(buf, kept, total)'
fi
if [ "$need_awk" = 1 ]; then
    build_lib awk fire_awk_build_tile '(buf: Bytes, clsOut: MutBytes, st: AtomicWords, sep: u64, col: u64) : u64 uses [Atomic]' 'fire_awk_build_tile(buf, clsOut, st, sep, col)'
    build_lib awk fire_awk_sum '(buf: Bytes, cls: Bytes, st: AtomicWords, sep: u64, col: u64, eof: u64) : u64 uses [Atomic]' 'fire_awk_sum(buf, cls, st, sep, col, eof)'
    build_lib awk fire_awk_atomic_err '(shared: AtomicWords, code: u64) : u64 uses [Atomic]' 'fire_awk_atomic_err(shared, code)'
fi
if [ "$need_jq_min" = 1 ]; then
    build_lib jq fire_jq_filter '(filt: Bytes, steps: MutWords, st: AtomicWords) : u64 uses [Atomic]' 'fire_jq_filter(filt, steps, st)'
    build_lib jq fire_jq_parse '(json: Bytes, nodes: MutWords, strings: MutBytes, st: AtomicWords) : u64 uses [Atomic]' 'fire_jq_parse(json, nodes, strings, st)'
    build_lib jq fire_jq_eval '(filt: Bytes, steps: Words, nodes: Words, strings: Bytes, out: MutBytes, st: AtomicWords, evalMode: u64) : u64 uses [Atomic]' 'fire_jq_eval(filt, steps, nodes, strings, out, st, evalMode)'
fi
if [ "$need_jq_fast" = 1 ]; then
    build_lib jq fire_jq_build_prefix '(filt: Bytes, steps: Words, prefOut: MutBytes, st: AtomicWords) : u64 uses [Atomic]' 'fire_jq_build_prefix(filt, steps, prefOut, st)'
    build_lib jq fire_jq_raw_fast '(json: Bytes, filt: Bytes, steps: Words, pref: Bytes, out: MutBytes, st: AtomicWords) : u64 uses [Atomic]' 'fire_jq_raw_fast(json, filt, steps, pref, out, st)'
fi
if [ "$need_tree_atomic" = 1 ]; then
    build_lib tree fire_tree_atomic '(shared: AtomicWords, op: u64, arg: u64) : u64 uses [Atomic]' 'fire_tree_atomic(shared, op, arg)'
fi
if [ "$need_tree_du" = 1 ] || [ "$need_tree_fd" = 1 ]; then
    build_lib tree fire_tree_filter '(name: Bytes, pat: Bytes, flags: u64) : u64' 'fire_tree_filter(name, pat, flags)'
fi
if [ "$target" = macos-arm64 ]; then
    if [ "$need_tree_du" = 1 ]; then
        build_lib tree fire_tree_darwin_du '(buf: Bytes, wBuf: Words, recCount: u64, subDirs: MutWords, st: AtomicWords, skipHidden: u64) : u64 uses [Atomic]' 'fire_tree_darwin_du(buf, wBuf, recCount, subDirs, st, skipHidden)'
    fi
    if [ "$need_tree_fd" = 1 ]; then
        build_lib tree fire_tree_darwin_fd '(buf: Bytes, wBuf: Words, pat: Bytes, pre: Bytes, out: MutBytes, subDirs: MutWords, st: AtomicWords, flags: u64) : u64 uses [Atomic]' 'fire_tree_darwin_fd(buf, wBuf, pat, pre, out, subDirs, st, flags)'
    fi
else
    if [ "$need_tree_du" = 1 ] || [ "$need_tree_fd" = 1 ]; then
        build_lib tree fire_tree_linux_batch '(buf: Bytes, pat: Bytes, pre: Bytes, out: MutBytes, entries: MutWords, st: AtomicWords, mode: u64, flags: u64) : u64 uses [Atomic]' 'fire_tree_linux_batch(buf, pat, pre, out, entries, st, mode, flags)'
    fi
fi

failed=0
for pid in $pids; do wait "$pid" || failed=1; done
[ "$failed" = 0 ] || exit 1

if [ "$target" = macos-arm64 ]; then
    /usr/bin/xcrun --sdk macosx clang -arch arm64 -std=c11 -O2 -Wall -Wextra -Werror \
        "$@" -c "$core/tools_os.c" -o "$work/tools_os.o"
    /usr/bin/xcrun --sdk macosx libtool -static -o "$work/tools.a" "$work"/*.o
elif [ "$host" = "Linux $arch" ]; then
    "${CC:-cc}" -std=c11 -O2 -fPIC -Wall -Wextra -Werror -pthread \
        "$@" -c "$core/tools_os.c" -o "$work/tools_os.o"
    ar rcs "$work/tools.a" "$work"/*.o
else
    zig cc -target "${FIRE_TOOLS_ZIG_TRIPLE:-$arch-linux-gnu}" -std=c11 -O2 -fPIC -g0 -Wall -Wextra -Werror -pthread \
        "$@" -c "$core/tools_os.c" -o "$work/tools_os.o"
    zig ar rcs "$work/tools.a" "$work"/*.o
fi

library_save "$work/tools.a"
mv -f "$work/tools.a" "$scratch/tools.a"
