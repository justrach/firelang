#!/bin/sh
# A fresh checkout needs a C11 seed. Later generations compile the same
# Fire sources from stdin. Compare the actual object files, before signing.
set -eu
cd "$(dirname "$0")/.."
export LC_ALL=C
case $(uname -sm) in
    'Darwin arm64'|'Darwin x86_64'|'Linux x86_64'|'Linux aarch64') ;;
    *) echo 'bootstrap requires ARM64 or x64 macOS or Linux (Windows: bootstrap/build.ps1)' >&2; exit 1 ;;
esac
# The proof helper needs a trusted compiler directory. Keep new files and
# directories free of group/other writes and respect stricter umasks.
umask go-w
mkdir -p .fire-build
work=$(mktemp -d "$PWD/.fire-build/bootstrap.XXXXXX")
trap 'rm -rf "$work"' EXIT
trap 'exit 1' INT TERM HUP
: > "$work/begun"
# Keep the combined bootstrap input under its 512 KiB budget without stripping inline text.
LC_ALL=C sed '/^[[:blank:]]*--/d' bootstrap/*.fire > "$work/compiler.fire"
case ${1:-auto} in
    --seed) seed=yes ;;
    --rebuild) seed=no ;;
    auto) if [ -x .fire-build/firec ]; then seed=no; else seed=yes; fi ;;
    *) echo 'usage: bootstrap/build.sh [--seed|--rebuild]' >&2; exit 2 ;;
esac
if [ "$seed" = yes ]; then
    echo 'stage 1: C11 seed -> Fire compiler'
    "${CC:-cc}" -std=c11 bootstrap/seed.c -o "$work/seedgen"
    "$work/seedgen" "$work/compiler.fire" "$work/seed.c"
    "${CC:-cc}" -std=c11 -fno-strict-aliasing -c "$work/seed.c" -o "$work/seed.o"
else
    echo 'stage 1: installed Fire -> current compiler (no Python)'
    test -x .fire-build/firec || { echo 'no installed compiler; run bootstrap/build.sh --seed' >&2; exit 1; }
    # An installed compiler may use an older backend. Compare only objects
    # emitted by the current backend, just as we do for a C seed.
    .fire-build/firec --system < "$work/compiler.fire" > "$work/seed.o"
fi
/bin/sh bootstrap/link.sh compiler "$work/seed.o" "$work/seed"
previous=$work/seed
for stage in 2 3; do
    echo "stage $stage: Fire -> Fire compiler"
    mkdir "$work/$stage"
    "$previous" --system < "$work/compiler.fire" > "$work/$stage/firec.o"
    /bin/sh bootstrap/link.sh compiler "$work/$stage/firec.o" "$work/$stage/firec"
    previous=$work/$stage/firec
done
cmp "$work/2/firec.o" "$work/3/firec.o"
echo 'fixed point: stage 2 and stage 3 compiler objects are byte-identical'
# After a failed proof, firetry looks for an input that breaks the function. It is a
# second program from the same parser and type checker (see bootstrap/try/run.fire).
awk -f bootstrap/try/shake.awk bootstrap/try/*.fire bootstrap/*.fire > "$work/try.fire"
"$work/3/firec" --system < "$work/try.fire" > "$work/try.o"
/bin/sh bootstrap/link.sh compiler "$work/try.o" "$work/firetry"
mv -f "$work/firetry" .fire-build/firetry
# For the driver's warning: which sources made this binary, and when they were read.
. ./bootstrap/build-cache.sh
if cat "$work/3/firec" "$work/compiler.fire" | library_digest > "$work/firec.sources" 2>/dev/null; then
    touch -r "$work/begun" "$work/firec.sources"
    mv -f "$work/firec.sources" .fire-build/firec.sources
else
    rm -f .fire-build/firec.sources
fi
mv -f "$work/3/firec" .fire-build/firec
