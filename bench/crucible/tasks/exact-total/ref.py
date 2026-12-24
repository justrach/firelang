#!/usr/bin/env python3
"""Reference for exact-total: every total is one exact integer, rounded once at the end.

A finite binary64 value is an integer multiple of UNIT = 2**-1074, so a total is too.
"""
import sys
from operator import mul

INFINITY = 0x7FF << 52
SIGN = 1 << 63


def decode(bits):
    """The value of a finite bit pattern, counted in UNITs."""
    exponent = (bits >> 52) & 0x7FF
    fraction = bits & ((1 << 52) - 1)
    if exponent == 0:
        size = fraction
    else:
        size = (fraction | (1 << 52)) << (exponent - 1)
    return -size if bits & SIGN else size


def encode(total):
    """The bit pattern nearest to total UNITs, ties to even."""
    sign = SIGN if total < 0 else 0
    size = abs(total)
    drop = size.bit_length() - 53
    if drop <= 0:
        return sign | size  # below 2**53 UNITs the pattern is the integer itself
    kept = size >> drop
    rest = size & ((1 << drop) - 1)
    half = 1 << (drop - 1)
    if rest > half or (rest == half and kept & 1):
        kept += 1
    # kept has its leading bit at 2**52 (or is 2**53), which adds one to the exponent field.
    bits = (drop << 52) + kept
    return sign | min(bits, INFINITY)


def main():
    tokens = sys.stdin.read().split()
    r, c, n = map(int, tokens[:3])
    numbers = list(map(int, tokens[3:3 + r * n]))
    values = [decode(int(t, 16)) for t in tokens[3 + r * n:3 + r * n + c * n]]
    count_lists = [numbers[i * n:(i + 1) * n] for i in range(r)]
    value_lists = [values[j * n:(j + 1) * n] for j in range(c)]
    out = []
    for counts in count_lists:
        for xs in value_lists:
            total = sum(map(mul, counts, xs))
            out.append('%016x\n' % encode(total))
    sys.stdout.write(''.join(out))


if __name__ == '__main__':
    main()
