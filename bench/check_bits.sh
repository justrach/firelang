#!/bin/sh
# Checks Fire's rtAnd, rtOr, rtXor, rtShl and rtShr against C. Each function is its own system export,
# so register operands, stack-slot operands, immediates, variable shifts and tail loops are all covered.
set -eu
cd "$(dirname "$0")/.."
[ -x .fire-build/firec ] || sh bootstrap/build.sh --seed
C=.fire-build/firec
W=.fire-build/check-bits
mkdir -p $W
ALL=18446744073709551615
build() { printf '%s\n' "$2" | $C --system "$1" > $W/$1.o; }
build b_and "partial def main(a: u64, b: u64) : u64 := rtAnd(a, b)"
build b_or "partial def main(a: u64, b: u64) : u64 := rtOr(a, b)"
build b_xor "partial def main(a: u64, b: u64) : u64 := rtXor(a, b)"
build b_shl3 "partial def main(a: u64) : u64 := rtShl(a, 3)"
build b_shr63 "partial def main(a: u64) : u64 := rtShr(a, 63)"
build b_not "partial def main(a: u64) : u64 := rtXor(a, $ALL)"
build b_mask "partial def main(a: u64) : u64 := rtAnd(a, 255)"
build b_big "partial def main(a: u64) : u64 := rtOr(a, 1099511627776)"
build b_mix "partial def main(a: u64, b: u64, c: u64) : u64 := rtOr(rtXor(rtAnd(a, b) + c, c), rtShl(a, 1))"
build b_shift "partial def main(a: u64, n: u64) : u64 := rtShl(a, n)"
build b_pop "partial def pop(x: u64, n: u64) : u64 := if x = 0 then n else pop(rtAnd(x, x - 1), n + 1)
partial def main(x: u64) : u64 := pop(x, 0)"
build b_fold "partial def fold(a: u64, b: u64, n: u64) : u64 :=
  if n = 0 then rtXor(a, b) else fold(rtXor(rtShl(a, 1), rtShr(b, 3)), rtOr(b, a), n - 1)
partial def main(a: u64, b: u64, n: u64) : u64 := fold(a, b, n)"
build b_call "partial def pair(a: u64, b: u64) : u64 := rtXor(a, b)
partial def main(a: u64, b: u64) : u64 := pair(a, b) + rtAnd(a, b)"
gcc -O1 -c bench/check_bits.c -o $W/driver.o
gcc -no-pie $W/driver.o $W/b_*.o -o $W/check
$W/check
