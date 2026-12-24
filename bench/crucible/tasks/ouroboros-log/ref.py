#!/usr/bin/env python3
"""Reference for ouroboros-log. Reads stdin, writes stdout."""
import struct
import sys
import zlib
from array import array
from bisect import bisect_left

HEADER = 20
POLY = 0xEDB88320
TABLE = []
for i in range(256):
    for _ in range(8):
        i = (i >> 1) ^ (POLY if i & 1 else 0)
    TABLE.append(i)


def zero_shifts(n):
    """shifts[k] is x^(8k) modulo the CRC polynomial, for k = 0..n. Bit 31 holds x^0."""
    x, out = 0x80000000, array('I', [0x80000000])
    for _ in range(n):
        x = (x >> 8) ^ TABLE[x & 255]
        out.append(x)
    return out


def multiply(a, b):
    """Product of two polynomials over GF(2), modulo the CRC polynomial."""
    r = 0
    while a:
        if a & 0x80000000:
            r ^= b
        a = (a << 1) & 0xFFFFFFFF
        b = (b >> 1) ^ POLY if b & 1 else b >> 1
    return r


def prefix_crcs(data):
    """out[k] is the CRC of the first k bytes."""
    c, out = 0xFFFFFFFF, array('I', [0])
    for byte in data:
        c = (c >> 8) ^ TABLE[(c ^ byte) & 255]
        out.append(c ^ 0xFFFFFFFF)
    return out


def find_records(image, shifts):
    """{offset: (size, seq, prev, chk)} of all valid records.

    For strings A and B: crc(A + B) = crc(A) * x^(8|B|) + crc(B). So the CRC of a payload, and
    then that of header + payload, follows from prefix CRCs without reading the payload again.
    """
    n = len(image)
    ring = image + image
    crc = prefix_crcs(ring)
    records = {}
    for p in range(n):
        length = int.from_bytes(ring[p:p + 4], 'little')
        size = HEADER + length
        if size > n:
            continue
        _, seq, prev, chk = struct.unpack_from('<IQII', ring, p)
        before = zlib.crc32(ring[p:p + 16]) ^ crc[p + HEADER]
        if multiply(before, shifts[length]) ^ crc[p + size] == chk:
            records[p] = (size, seq, prev, chk)
    return records


def best_chain(n, records):
    """(count, start) of the best chain, or None."""
    leaders = {}
    ends = []
    for p, (size, seq, prev, chk) in records.items():
        q = (p + size) % n
        if q in records:
            _, next_seq, next_prev, _ = records[q]
            if next_seq == seq + 1 and next_prev == chk:
                leaders.setdefault(q, []).append(p)
                continue
        ends.append(p)

    # Each record is followed by at most one other, so the records form trees, each with a record
    # at its root that nothing follows. Depth first, path[0..depth] leads from that root to p, and
    # sums[i] is the total size of path[0..i-1]. The chain from p runs back along path to path[j].
    best = None
    path, sums = [], [0]
    stack = [(p, 0) for p in ends]
    while stack:
        p, depth = stack.pop()
        del path[depth:], sums[depth + 1:]
        path.append(p)
        sums.append(sums[-1] + records[p][0])
        j = bisect_left(sums, sums[-1] - n)  # the lowest j for which path[j..depth] fits in n bytes
        key = (depth - j + 1, records[path[j]][1], -p)
        if best is None or key > best[0]:
            best = key, (depth - j + 1, p)
        stack += [(q, depth + 1) for q in leaders.get(p, ())]
    return best and best[1]


def solve(image, shifts):
    n = len(image)
    records = find_records(image, shifts)
    best = best_chain(n, records)
    if best is None:
        return 'NONE'
    count, start = best
    ring = image + image
    p, total, payloads = start, 0, []
    for _ in range(count):
        size, last, _, _ = records[p]
        payloads.append(ring[p + HEADER:p + size])
        total += size
        p = (p + size) % n
    return f'{count} {start} {last} {total} {zlib.crc32(b"".join(payloads)):08x}'


def main():
    lines = sys.stdin.read().split('\n')
    images = [bytes.fromhex(line.split(' ')[1]) for line in lines[1:1 + int(lines[0])]]
    shifts = zero_shifts(max(map(len, images), default=0))
    for image in images:
        print(solve(image, shifts))


main()
