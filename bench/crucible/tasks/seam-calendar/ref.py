#!/usr/bin/env python3
"""Reference for seam-calendar: a byte per slot, plus cached run lengths per block of slots."""
import re
import sys

MAX = 2**64 - 1
BLOCK = 2048


def describe(piece):
    """(free slots at the start, free slots at the end, longest free run) of a piece."""
    first = piece.find(1)
    if first < 0:
        return len(piece), len(piece), len(piece)
    longest = max(map(len, re.findall(rb'\0+', piece)), default=0)
    return first, len(piece) - 1 - piece.rfind(1), longest


def main():
    data = sys.stdin.buffer.read().split()
    C, B, N = int(data[0]), int(data[1]), int(data[2])
    ring = bytearray(C)                       # ring[t % C] is 1 while slot t is busy
    cache = [None] * ((C - 1) // BLOCK + 1)   # describe() of each block, None when unknown
    busy = 0

    def pieces(start, end):
        """Ring index ranges [i, j) that make up the slots [start, end), in order."""
        while start < end:
            i = start % C
            n = min(end - start, C - i)
            yield i, i + n
            start += n

    def fill(start, end, value):
        for i, j in pieces(start, end):
            ring[i:j] = bytes([value]) * (j - i)
            for k in range(i // BLOCK, (j - 1) // BLOCK + 1):
                cache[k] = None

    def lowest(lo, hi, L):
        """Lowest s with lo <= s, s + L <= hi and all of [s, s + L) free, or None."""
        run = 0                               # free slots directly below p, not below lo
        p = lo
        while p < hi:
            i = p % C
            k = i // BLOCK
            j = min(k * BLOCK + BLOCK, C, i + hi - p)
            size = j - i
            if size == BLOCK:
                if cache[k] is None:
                    cache[k] = describe(ring[i:j])
                head, tail, longest = cache[k]
            else:
                head, tail, longest = describe(ring[i:j])
            if run + head >= L:
                return p - run
            if longest >= L:
                return p + ring.find(bytes(L), i, j) - i
            run = run + size if head == size else tail
            p += size
        return None

    out = []
    at = 3
    for _ in range(N):
        op = data[at]
        if op == b'R':
            a, b, L = int(data[at + 1]), int(data[at + 2]), int(data[at + 3])
            at += 4
            s = lowest(max(a, B), min(b, B + C), L) if L > 0 else None
            if s is not None:
                fill(s, s + L, 1)
                busy += L
            out.append('-' if s is None else str(s))
        elif op == b'F':
            s, L = int(data[at + 1]), int(data[at + 2])
            at += 3
            end = s + L
            inside = L > 0 and s >= B and end <= B + C
            if inside and all(0 not in ring[i:j] for i, j in pieces(s, end)):
                fill(s, end, 0)
                busy -= L
                out.append('ok')
            else:
                out.append('-')
        else:
            d = int(data[at + 1])
            at += 2
            limit = B + d + C
            if limit > MAX:
                out.append('-')
            else:
                gone = min(d, C)              # slots [B, B + gone) leave the window
                for i, j in pieces(B, B + gone):
                    busy -= ring.count(1, i, j)
                fill(B, B + gone, 0)
                B += d
                out.append(str(busy))
    sys.stdout.write(''.join(line + '\n' for line in out))


main()
