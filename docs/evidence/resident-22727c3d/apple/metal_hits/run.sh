#!/bin/sh
set -eu
here=$(CDPATH='' cd "$(dirname "$0")" && pwd -P)
tmp=$(mktemp -d "$here/.hits.XXXXXXXX")
trap 'rm -f "$tmp/hit"; rmdir "$tmp"' EXIT
TMPDIR="$tmp" xcrun clang -Wall -Wextra -Werror -std=c11 -fobjc-arc -O3 \
    -framework Foundation -framework Metal "$here/hit.m" -o "$tmp/hit"
"$tmp/hit" "$here/hit.metal" "$@"
