#!/usr/bin/env python3
"""Reference for quarantine-shelf: a sorted list of maximal free ranges, searched from the lowest address.

A range is a pair (low, high) and covers the addresses low to high - 1. Python integers do not wrap.
"""
import sys
from bisect import bisect_left
from collections import deque


def take(free, size, align):
    """Cuts a block out of the lowest range that can hold it. Returns its start, or None."""
    mask = align - 1
    keep = ~mask  # clears the low bits
    for i, (low, high) in enumerate(free):
        start = (low + mask) & keep
        end = start + size
        if end <= high:
            left = []
            if low < start:
                left.append((low, start))
            if end < high:
                left.append((end, high))
            free[i:i + 1] = left
            return start
    return None


def give(free, low, high):
    """Returns a block to the free ranges and merges it with the ranges that touch it."""
    i = j = bisect_left(free, (low, high))
    if i > 0 and free[i - 1][1] == low:
        i -= 1
        low = free[i][0]
    if j < len(free) and free[j][0] == high:
        high = free[j][1]
        j += 1
    free[i:j] = [(low, high)]


def main():
    lines = sys.stdin.read().splitlines()
    space, slots, max_blocks, max_bytes, count = map(int, lines[0].split())
    free = [(0, space)] if space else []
    live = [None] * slots  # (start, size) of the live block of each slot
    shelf = deque()        # the quarantined blocks, oldest first
    shelf_bytes = 0
    out = []
    for line in lines[1:1 + count]:
        op, *numbers = line.split()
        slot = int(numbers[0])
        if op == 'a':
            if live[slot]:
                out.append('busy')
                continue
            size, align = int(numbers[1]), int(numbers[2])
            start = take(free, size, align)
            if start is None:
                out.append('full')
                continue
            live[slot] = (start, size)
            out.append(str(start))
        else:
            if not live[slot]:
                out.append('empty')
                continue
            shelf.append(live[slot])
            shelf_bytes += live[slot][1]
            live[slot] = None
            while len(shelf) > max_blocks or shelf_bytes > max_bytes:
                start, size = shelf.popleft()
                shelf_bytes -= size
                give(free, start, start + size)
            out.append(str(shelf_bytes))
    out.append(str(len(free)))
    out.extend(f'{low} {high - low}' for low, high in free)
    sys.stdout.write('\n'.join(out) + '\n')


if __name__ == '__main__':
    main()
