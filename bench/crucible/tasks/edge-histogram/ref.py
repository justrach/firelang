#!/usr/bin/env python3
"""Reference for edge-histogram. See spec.md."""
import bisect
import struct
import sys
from array import array
from math import isfinite

MASK = (1 << 64) - 1
CHUNK = 1 << 16


def to_float(bits):
    return struct.unpack('<d', struct.pack('<Q', bits))[0]


def generated(seed, count, keep, force):
    """Yields the values of one generator line as arrays of floats."""
    for start in range(0, count, CHUNK):
        out = array('Q')
        for i in range(start, min(count, start + CHUNK)):
            z = (seed + i * 0x9e3779b97f4a7c15) & MASK
            z ^= z >> 32
            z = (z * 0xd6e8feb86659fd93) & MASK
            z ^= z >> 29
            out.append((z & keep) | force)
        yield array('d', out.tobytes())


def valid(lo, hi, n):
    if n == 0 or not isfinite(lo) or not isfinite(hi) or lo >= hi:
        return False
    return isfinite(hi - lo)


def main():
    tokens = iter(sys.stdin.read().split())
    lines = []
    for h in range(int(next(tokens))):
        lo = to_float(int(next(tokens), 16))
        hi = to_float(int(next(tokens), 16))
        n, p, q = (int(next(tokens)) for _ in range(3))
        sources = [[to_float(int(next(tokens), 16)) for _ in range(p)]]
        for _ in range(q):
            seed, count = int(next(tokens)), int(next(tokens))
            keep, force = int(next(tokens), 16), int(next(tokens), 16)
            sources.append((seed, count, keep, force))
        if not valid(lo, hi, n):
            lines.append('invalid')
            continue

        # Python floats are binary64 and each operator below rounds once. Every step is
        # monotone in k, so the list is sorted and equal edges are neighbours.
        width = hi - lo
        edges = [((width * k) / n) + lo for k in range(n)]
        under = over = nan = 0
        bins = [0] * n
        for source in sources:
            for chunk in generated(*source) if isinstance(source, tuple) else [source]:
                for v in chunk:
                    if v != v:
                        nan += 1
                    elif v < lo:
                        under += 1
                    elif v >= hi:
                        over += 1
                    else:
                        bins[bisect.bisect_right(edges, v) - 1] += 1
        used = [(k, c) for k, c in enumerate(bins) if c]
        lines.append(f'{under} {over} {nan} {len(used)}')
        lines.extend(f'{k} {c}' for k, c in used)
    sys.stdout.write(''.join(line + '\n' for line in lines))


main()
