#!/bin/sh
# Fire's bit-parallel edit distance against its scalar and SIMD sweeps, on x86-64 Linux.
# Needs gcc, binutils, curl and Fire's own build needs (libz3).
set -eu
cd "$(dirname "$0")/.."
[ "$(uname -sm)" = "Linux x86_64" ] || { echo 'bench/bits.sh runs on x86-64 Linux only' >&2; exit 1; }
[ -x .fire-build/firec ] || sh bootstrap/build.sh --seed
C=.fire-build/firec
W=.fire-build/bits
mkdir -p $W

# The word lists of https://github.com/bddicken/languages, at the revision compare_edit.py uses.
base=https://raw.githubusercontent.com/bddicken/languages/48fce55eef1aab3d88cbc969ae0824d6fca31fcc/levenshtein
for f in levenshtein-words.txt input.txt; do
    [ -f $W/$f ] || curl -fsS --max-time 30 -o $W/$f $base/$f
done
sha256sum -c - <<SUMS
d56994d755a1c7f7e89a6a35994c58b448ea664e822fb8c81b30d7a7a34967cb  $W/levenshtein-words.txt
41052e433aec67a35420b3d2ad6d68a84d7527f3c3cd8426cc7fed9cb14efbeb  $W/input.txt
SUMS

cat bench/levenshtein.fire bench/pairs.fire | $C --system fire_lev > $W/flev.o
cat bench/levenshtein_bits.fire bench/pairs.fire | $C --system fire_bits > $W/fbits.o
cat bench/levenshtein_bits2.fire | $C --system fire_bits2 > $W/fbits2.o
{ cat bench/grid.fire; printf '\n#eval ["kitten", "sitting", "kit"].pairs.map(edit)\n'; } | $C > $W/grid.o
objcopy --redefine-sym main=fire_grid_main $W/grid.o
flags="-O3 -march=native -DFIRE_GRID_CPU_ONLY -I runtime"
gcc $flags -Dfire_distances=unused_fire_distances -c runtime/distances.c -o $W/dist.o
gcc $flags -c bench/mojo/shim.c -o $W/shim.o
gcc $flags -c bench/bits.c -o $W/bits.o
gcc -no-pie $W/bits.o $W/shim.o $W/dist.o $W/flev.o $W/fbits.o $W/fbits2.o $W/grid.o -lm -o $W/bits
$W/bits
