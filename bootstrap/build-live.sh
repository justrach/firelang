#!/bin/sh
# Link the resident host to a named entry of the self-hosted compiler. The
# POSIX cache and SQLite stay out of ordinary firec and all user programs.
set -eu
cd "$(dirname "$0")/.."
export LC_ALL=C
umask 077
live=.fire-build/firelive
setting=${1:-default}
. ./bootstrap/build-cache.sh
# Include the expanded list of inputs as well as file contents. A checkout
# can remove a compiler source or restore a file with an older timestamp.
live_inputs() {
    if [ "$setting" != default ]; then
        printf 'setting %s\n' "$setting"
        library_digest bench/resident_profile.py bench/resident_variants/emit.fire bench/resident_variants/scan.fire bench/resident_variants/front.fire bench/resident_variants/tokens.fire || return 1
    fi
    library_digest .fire-build/firec bootstrap/build-live.sh bootstrap/build-cache.sh \
        bootstrap/proofcache.c bootstrap/try/shake.awk bootstrap/live/emit.py bootstrap/live/*.c bootstrap/live/*.h \
        bootstrap/live/*.fire bootstrap/*.fire
}
live_current() {
    [ -x "$live" ] && [ -f "$live.sha256" ] &&
        binary=$(library_digest < "$live") &&
        [ "$(cat "$live.sha256")" = "$binary
$inputs" ]
}
inputs=$(live_inputs)
if live_current; then exit 0; fi
work=$(mktemp -d "$PWD/.fire-build/live.XXXXXXXX")
trap 'rm -rf "$work"' EXIT
trap 'exit 1' INT TERM HUP
sources=bootstrap/live
if [ "$setting" != default ]; then
    # Use the exact override order tested by the search. The local profile
    # contains just a setting name and receipt. All code is from this tree.
    sources=$work/sources
    mkdir "$sources"
    cp bootstrap/live/*.fire "$sources/"
    python3 -I -B bench/resident_profile.py "$setting" "$sources"
fi
# Tag the two optional remainder rewrites in the resident compiler.
# Keep the same bD proof construction, budgets and mandatory obligations.
awk '
    /^def smAr\(/ {
        first += sub(/bD\(s,e,0\)/, "liveRemainder(s,e)")
        second += sub(/bD\(j,e,0\)/, "liveRemainder(j,e)")
        print
    }
    END { if (first != 1 || second != 1) exit 1 }
' bootstrap/proof.fire > "$work/arithmetic.fire" || {
    echo 'fire: unexpected resident arithmetic proof sites' >&2
    exit 1
}
awk '
    /^def coIn\(/ {
        ahead += sub(/let a:=typeAll\(q\);/, "let a:=typeAll(q);if (if b=0 then sys_fire_ahead_start(rtRoot())else 0)!=0 then liveAhead(a)else ")
        print
    }
    END { if (ahead != 1) exit 1 }
' bootstrap/core.fire > "$work/ahead.fire" || {
    echo 'fire: unexpected resident type-checking boundary' >&2
    exit 1
}
awk -f bootstrap/try/shake.awk "$sources"/*.fire "$work/arithmetic.fire" "$work/ahead.fire" bootstrap/*.fire > "$work/shaken.fire"
# The optional arena overlay inlines checked accesses in this private
# compiler only. Inputs to the compiler and ordinary firec stay unchanged.
if [ -f "$sources/tune_arena.fire" ]; then
    python3 -I -B bootstrap/live/emit.py < "$work/shaken.fire" > "$work/arena.fire"
    mv "$work/arena.fire" "$work/shaken.fire"
fi
# Keep proof construction, budgets and reply parsing in their original Fire
# functions. Only the two calls into Z3 go through the resident transport.
awk '
    /^def solve\(/ { bv += sub(/sys_Z3_eval_smtlib2_string\(/, "sys_fire_solver_eval(") }
    /^def smIv\(/ { iv += sub(/sys_Z3_eval_smtlib2_string\(/, "sys_fire_solver_eval(") }
    /sys_Z3_eval_smtlib2_string\(/ { unexpected = 1 }
    { print }
    END { if (bv != 1 || iv != 1 || unexpected) exit 1 }
' "$work/shaken.fire" > "$work/live.fire" || {
    echo 'fire: unexpected resident solver call sites' >&2
    exit 1
}
.fire-build/firec --system fire_compile < "$work/live.fire" > "$work/compiler.o"
set -- -lsqlite3
system=$(uname -s)
if [ "$system" != Darwin ]; then set -- "$@" -lcrypto; fi
# Use the same solver as the installed native compiler even when pkg-config
# is missing or points to a different installation.
solver=$(cache_solver "$system" "$PWD/.fire-build/firec") || solver=
if [ -n "$solver" ] && [ -f "$solver" ]; then
    set -- "$@" "$solver"
else
    libdir=$(pkg-config --variable=libdir z3 2>/dev/null || :)
    if [ -n "$libdir" ]; then set -- "-L$libdir" "$@"; fi
    set -- "$@" -lz3
fi
"${CC:-cc}" -std=c11 -O2 -Wall -Wextra -Werror bootstrap/live/host.c "$work/compiler.o" -o "$work/firelive" "$@"
# Recheck before publishing. Avoid replacing an identical host that a
# concurrent invocation has just started using.
binary=$(library_digest < "$work/firelive")
printf '%s\n%s\n' "$binary" "$inputs" > "$work/receipt"
if [ "$(live_inputs)" != "$inputs" ]; then
    echo 'fire: compiler inputs changed while building the resident host' >&2
    exit 1
fi
if live_current; then exit 0; fi
mv -f "$work/firelive" "$live"
mv -f "$work/receipt" "$live.sha256"
