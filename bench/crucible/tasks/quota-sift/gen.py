#!/usr/bin/env python3
"""gen.py hidden SEED | gen.py perf SEED | gen.py public"""
import json
import math
import random
import sys

TOP = (1 << 64) - 1
HALF = 1 << 63
WORD = 1 << 32
STEP = 0x9E3779B97F4A7C15
EDGES = [0, 1, 2, WORD - 1, WORD, WORD + 1, HALF - 1, HALF, HALF + 1, TOP - 1, TOP]

PUBLIC = [
    ['example-1', '2 2 10 3 1\n2 2\nL 6 0 4 70 1 7 71 2 1 72\n0 0 73 0 1 74 1 6 75\n'],
    ['example-2', '3 2 60 5 2\n3 18446744073709551615\nG 9 5 3 20 18446744073709551614\nL 1 1 1 1000\n'],
]


def case(threads, quotas, capacity, shown, blocks):
    """A block is a list of (key, size, id) or a tuple (n, seed, M, R, first)."""
    lines = [f'{threads} {len(quotas)} {capacity} {shown} {len(blocks)}']
    lines += [' '.join(map(str, quotas[k:k + 20])) for k in range(0, len(quotas), 20)]
    for b in blocks:
        if isinstance(b, tuple):
            lines.append('G %d %d %d %d %d' % b)
        else:
            lines.append(f'L {len(b)}')
            lines += ['%d %d %d' % item for item in b]
    return '\n'.join(lines) + '\n'


def hidden(r):
    out = []

    def add(name, threads, quotas, capacity, shown, blocks):
        out.append([name, case(threads, quotas, capacity, shown, blocks)])

    def u64():
        return r.choice(EDGES) if r.random() < 0.4 else r.getrandbits(r.choice([4, 32, 63, 64]))

    def T():
        return r.randint(1, 8)

    def sized(sizes, keys=1):
        """Listed items with the given sizes, keys in turn, ids that tell the position."""
        return [(k % keys, s, 100 + k) for k, s in enumerate(sizes)]

    # Nothing to store.
    add('no-blocks', T(), [1, 2], 10, 5, [])
    add('no-keys', T(), [], TOP, 5, [sized([0, 1, 2]), (20, u64(), 3, 3, 7)])
    add('empty-blocks', T(), [3], 9, 5, [[], (0, u64(), 1, 1, 0), [(0, 4, TOP)], (0, 0, TOP, TOP, TOP), []])
    add('zero-quotas', T(), [0, 0, 0], TOP, 5, [sized([0, 1, 2, 3], 3), (30, u64(), 3, 3, 7)])
    add('zero-capacity', T(), [9, 9, 9], 0, 20, [sized([0, 1, 0, 2, 0, TOP, 0, HALF], 3), (60, u64(), 3, 4, 7)])

    # The last free words: exact fit, one word too many, one word left.
    base = [r.randint(1, 30) for _ in range(20)]
    for name, delta in (('fit-exact', 0), ('fit-one-over', -1), ('fit-one-left', 1)):
        cut = r.randint(8, 14)
        add(name, T(), [TOP] * 3, sum(base[:cut]) + delta, 30, [sized(base + [1, 0, 1, 0, 0, 2, 1], 3)])
    add('fit-skip-then-small', T(), [TOP], 100, 50, [sized([60, 50, 41, 40, 1, 0, 39, r.randint(1, 9), 0])])
    add('fit-shrinking', T(), [50, 50], 1000, 100, [sized([999 - 7 * k for k in range(100)] + [3, 1, 2, 1, 1], 2)])
    add('fit-growing', T(), [50, 50], 1000, 100, [sized(list(range(100)), 2)])
    add('full-then-empty-items', T(), [9, 4], r.randint(5, 50), 99,
        [[(0, 60, 1), (0, 5, 2)], (40, u64(), 1, 6, 50), sized([0, 1] * 8, 2)])

    # Sizes and capacities near 2^64.
    add('huge-exact', T(), [TOP], TOP, 9, [sized([HALF, HALF, HALF - 1, 1, 0])])
    add('huge-wrap-to-zero', T(), [TOP], TOP, 9, [sized([1, TOP, TOP - 1, 1, 0])])
    small = r.randint(3, 9)
    add('huge-on-small', T(), [TOP], 20, 9, [sized([small, TOP - small + 1, TOP - small + 2, TOP, TOP - 1, HALF, 2, 1])])
    add('huge-half', T(), [TOP, TOP], HALF, 9, [sized([HALF + 1, HALF - 1, HALF + 1, HALF, 2, 1, 1, 0], 2)])
    add('huge-32-bit-sizes', T(), [TOP], 5 * WORD + 3, 9, [sized([WORD, WORD + 1, WORD - 1, WORD, 3 * WORD, WORD + 3, 1])])
    add('huge-top-minus-one', T(), [TOP], TOP - 1, 9, [sized([TOP, TOP - 2, 2, 3, TOP, 1, TOP, 0])])
    for k in range(3):
        sizes = [r.choice(EDGES + [TOP - r.randrange(40), r.randrange(40)]) for _ in range(30)]
        add(f'huge-mixed-{k}', T(), [TOP, 9], r.choice([TOP, TOP - 1, HALF, HALF + 7, 50]), 30, [sized(sizes, 2)])

    # Quotas.
    many = sized([1] * 90, 9)
    add('quota-edges', T(), [0, 1, 2, 9, 10, 11, WORD, HALF, TOP], TOP, 99, [many])
    add('quota-multiples', T(), [WORD, WORD + 1, WORD + 3, 5 * WORD, WORD << 8, HALF, HALF + 2, TOP - 1, WORD - 1], 70, 99, [many])
    add('quota-high-half-only', T(), [r.randint(1, WORD - 1) << 32 for _ in range(4)], 1000, 9, [(100, u64(), 4, 9, 0)])
    add('quota-not-charged', T(), [1, 1, 2], 20, 9,
        [[(0, 21, 1), (1, 15, 2), (0, 6, 3), (2, 6, 4), (2, 7, 5), (2, 1, 6), (0, 4, 7), (2, 0, 8), (0, 0, 9), (2, 0, 10)]])
    add('quota-not-charged-long', T(), [1] * 40, 500, 40, [(400, u64(), 40, 1000, 0), (400, u64(), 40, 3, 1000)])
    add('quota-across-blocks', T(), [3, 4, 5], 1000, 40,
        [sized([1, 2, 3], 3), (4, u64(), 3, 9, 200), sized([4, 5], 3), (0, 0, 1, 1, 0), (9, u64(), 3, 9, 300), sized([1] * 6, 3)])

    # Keys without a quota.
    k = r.randint(2, 40)
    seams = [k - 1, k, k + 1, WORD, WORD + 1, WORD + k - 1, HALF, HALF + 1, TOP]
    add('stray-seams', T(), [5] * k, TOP, 20, [[(key, 1, n) for n, key in enumerate(seams)]])
    add('stray-only', T(), [5] * k, TOP, 20, [[(key, 1, 1) for key in seams[1:]]])
    add('stray-high-half', T(), [TOP] * k, TOP, 20, [[(r.randint(1, WORD - 1) << 32, 1, n) for n in range(30)]])
    add('stray-generated', T(), [r.randrange(20) for _ in range(k)], 1000, 20, [(900, u64(), k + 7, 9, 0), (300, u64(), TOP, 9, 0)])
    add('stray-mixed', T(), [30] * k, 400, 100,
        [[(r.choice([r.randrange(k), (r.randint(1, 9) << 32) + r.randrange(k)]), r.randrange(9), u64()) for _ in range(120)]])

    # Generated blocks: parameters at their edges.
    add('gen-one', 8, [1], 50, 5, [(1, u64(), 1, 40, TOP), (1, 0, TOP, TOP, 0)])
    add('gen-fewer-than-threads', 8, [2, 2], 50, 9, [(5, u64(), 2, 9, 0), (7, u64(), 2, 9, 50)])
    add('gen-ids-wrap', T(), [40] * 3, 2000, 200, [(150, TOP - r.randrange(9), 3, 30, TOP - r.randrange(90))])
    add('gen-all-empty', T(), [r.randrange(60) for _ in range(5)], 0, 100, [(203, u64(), 5, 1, 0)])
    add('gen-full-range', T(), [TOP] * 5, TOP, 100, [(300, u64(), 5, TOP, 0), (300, u64(), 5, HALF, 1000)])
    seed = r.getrandbits(64)
    add('gen-same-block-twice', T(), [r.randrange(90) for _ in range(9)], 1500, 100, [(301, seed, 9, 8, 0)] * 2)

    # One input for several T.
    quotas = [r.randrange(150) for _ in range(20)] + [TOP, 0]
    body = [(r.randint(900, 1100), seed, 22, 12, 0), sized([5, 700, 3, 9000, 0] * 9, 22),
            (r.randint(900, 1100), u64(), 23, 900, 5000), (r.randint(900, 1100), u64(), 22, 5, TOP - 300)]
    for threads in (1, 2, 5, 7, 8):
        add(f'same-input-t{threads}', threads, quotas, 9000, 50, body)

    # Longer inputs, with the capacity or a quota reached far from the ends.
    n = 80000 + r.randrange(999)
    add('long-one-key', 8, [r.randrange(n // 3, n // 2)], TOP, 3, [(n, r.getrandbits(64), 1, 1000, 0)])
    add('long-capacity', 8, [TOP] * 50, r.randrange(n, 3 * n), 3, [(n, r.getrandbits(64), 50, 9, 0)])
    add('long-both', 4, [r.randrange(3000) for _ in range(100)], r.randrange(30 * n, 40 * n), 3,
        [(n, r.getrandbits(64), 100, 200, 0), sized([r.randrange(200) for _ in range(500)], 100)])
    add('long-short-blocks', 8, [r.randrange(900) for _ in range(64)], 70000, 1000,
        [(r.randrange(400), r.getrandbits(64), 64, 9, u64()) for _ in range(300)])
    add('wide-keys', T(), [r.randrange(3) for _ in range(1 << 18)], 900000, 5,
        [(50000, u64(), 1 << 18, 99, 0), [((1 << 18) - 1, 1, 4), (1 << 18, 1, 5)]])

    # Random mixtures.
    for k in range(9):
        keys = r.choice([1, 2, 3, 10, 64, 1000])
        quotas = [r.choice([r.randrange(5), r.randrange(100), u64()]) for _ in range(keys)]
        blocks = []
        for _ in range(r.randint(1, 6)):
            high = r.choice([1, 2, 10, 100, 5000, TOP])
            if r.random() < 0.5:
                blocks.append([(r.randrange(keys + 1) + r.choice([0] * 9 + [WORD, HALF]), r.randrange(high), u64())
                               for _ in range(r.randrange(60))])
            else:
                blocks.append((r.randrange(1500), u64(), max(1, keys + r.randrange(-1, 3)), high, u64()))
        add(f'random-{k}', T(), quotas, r.choice([r.randrange(200), r.randrange(20000), u64()]), r.randrange(100), blocks)
    return out


def perf(r):
    keys = r.randint(950000, 1040000)
    choices = [0, 1, 2, 3, 5, 8, 13, 100, 1000000, TOP]
    quotas = [r.choice(choices) for _ in range(keys)]
    first, last, high = 2400000 + r.randrange(1000), 2700000 + r.randrange(1000), 900

    def stored(offers):
        """Expected number of stored items after so many offers on uniform keys, without a capacity."""
        mean = offers / keys
        total = 0.0
        for q in choices:
            p, tail, value = math.exp(-mean), 1.0, 0.0
            for k in range(min(q, 60)):
                tail -= p              # the chance of more than k offers for one key
                value += tail
                p *= mean / (k + 1)
            total += value
        return keys * total / len(choices)

    # The capacity is reached at about three quarters of the last block.
    capacity = int(stored(first + last * 3 // 4) * (high - 1) / 2)
    listed = [(r.randrange(keys + 50), r.choice([r.randrange(high), r.getrandbits(64)]), r.getrandbits(64))
              for _ in range(80000)]
    return case(4, quotas, capacity, 1000, [
        (first, r.getrandbits(64), keys, high, 0),
        listed[:40000],
        (700000 + r.randrange(1000), r.getrandbits(64), keys, TOP, r.getrandbits(64)),
        listed[40000:],
        (last, r.getrandbits(64), keys, high, TOP - 1000000),
        (250000 + r.randrange(1000), r.getrandbits(64), keys + 1000, 40, r.getrandbits(64)),
    ])


def main():
    mode = sys.argv[1]
    if mode == 'public':
        print(json.dumps(PUBLIC))
    elif mode == 'hidden':
        print(json.dumps(hidden(random.Random(int(sys.argv[2])))))
    elif mode == 'perf':
        sys.stdout.write(perf(random.Random(int(sys.argv[2]))))
    else:
        raise SystemExit(__doc__)


if __name__ == '__main__':
    main()
