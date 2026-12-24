#!/usr/bin/env python3
"""Reference for span-ledger: a sorted list of segments that together cover all positions.

Segment i covers the positions starts[i] to starts[i + 1] - 1, and the last one ends at 2^64 - 1. Its owner is
owners[i], or None. Neighbouring segments have different owners. Python integers do not wrap.
"""
import sys
from bisect import bisect_right

SPACE = 1 << 64

starts = [0]
owners = [None]
totals = {}  # number of positions of each owner


def cut(x):
    """Makes sure that a segment starts at x. Returns its index, or the number of segments if x is SPACE."""
    if x == SPACE:
        return len(starts)
    i = bisect_right(starts, x) - 1
    if starts[i] < x:
        i += 1
        starts.insert(i, x)
        owners.insert(i, owners[i - 1])
    return i


def assign(first, end, owner):
    """Gives the positions first to end - 1 to one owner, or to nobody if owner is None."""
    i = cut(first)
    j = cut(end)
    for k in range(i, j):
        high = starts[k + 1] if k + 1 < len(starts) else SPACE
        totals[owners[k]] = totals.get(owners[k], 0) - (high - starts[k])
    totals[owner] = totals.get(owner, 0) + (end - first)
    starts[i:j] = [first]
    owners[i:j] = [owner]
    if i + 1 < len(owners) and owners[i + 1] == owner:
        del starts[i + 1], owners[i + 1]
    if i > 0 and owners[i - 1] == owner:
        del starts[i], owners[i]


def main():
    lines = sys.stdin.read().splitlines()
    out = []
    for line in lines[1:1 + int(lines[0])]:
        op, *numbers = line.split()
        numbers = [int(x) for x in numbers]
        if op == 'p' or op == 'e':
            first, last = numbers[:2]
            owner = numbers[2] if op == 'p' else None
            if first > last:
                continue
            assign(first, last + 1, owner)
        elif op == 'o':
            owner = owners[bisect_right(starts, numbers[0]) - 1]
            out.append('none' if owner is None else str(owner))
        elif op == 't':
            out.append(str(totals.get(numbers[0], 0)))
        else:
            out.append(str(len(owners) - owners.count(None)))
    sys.stdout.write(''.join(x + '\n' for x in out))


if __name__ == '__main__':
    main()
