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
        library_digest bench/resident_profile.py bench/resident_variants/emit.fire bench/resident_variants/scan.fire || return 1
    fi
    library_digest .fire-build/firec bootstrap/build-live.sh bootstrap/build-cache.sh \
        bootstrap/proofcache.c bootstrap/try/shake.awk bootstrap/live/*.c bootstrap/live/*.h \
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
awk -f bootstrap/try/shake.awk "$sources"/*.fire bootstrap/*.fire > "$work/live.fire"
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
