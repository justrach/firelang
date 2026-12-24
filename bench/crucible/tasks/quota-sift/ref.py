#!/usr/bin/env python3
"""Reference for quota-sift: the items are offered one after the other, in input order."""
import sys

MASK = (1 << 64) - 1
STEP = 0x9E3779B97F4A7C15
MUL1 = 0xFF51AFD7ED558CCD
MUL2 = 0xC4CEB9FE1A85EC53


def mix(z):
    z = ((z ^ (z >> 33)) * MUL1) & MASK
    z = ((z ^ (z >> 29)) * MUL2) & MASK
    return z ^ (z >> 32)


def items(text, pos, blocks, threads):
    """Yields (key, size, id) for every item of every block, in input order."""
    for _ in range(blocks):
        kind, n = text[pos], int(text[pos + 1])
        pos += 2
        if kind == 'L':
            for p in range(pos, pos + 3 * n, 3):
                yield int(text[p]), int(text[p + 1]), int(text[p + 2])
            pos += 3 * n
        else:
            seed, key_mod, size_mod, first = map(int, text[pos:pos + 4])
            pos += 4
            for i in range(n):
                a = mix((seed + i * STEP) & MASK)
                yield a % key_mod, mix(a) % size_mod, (first + i) & MASK


def main():
    text = sys.stdin.read().split()
    threads, keys, capacity, shown, blocks = map(int, text[:5])
    left = [int(q) for q in text[5:5 + keys]]   # how many more items of each key may be stored
    count = used = digest = 0
    head = []
    for key, size, ident in items(text, 5 + keys, blocks, threads):
        if key >= keys or left[key] == 0:
            continue
        if size > capacity - used:
            continue
        left[key] -= 1
        digest += (2 * count + 1) * mix((mix(ident) + used) & MASK)
        if count < shown:
            head.append(f'{ident} {used}')
        count += 1
        used += size
    lines = [f'{count} {used} {digest & MASK}'] + head
    sys.stdout.write('\n'.join(lines) + '\n')


if __name__ == '__main__':
    main()
