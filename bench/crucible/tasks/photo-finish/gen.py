#!/usr/bin/env python3
"""gen.py hidden SEED | gen.py perf SEED | gen.py public"""
import json
import random
import sys

TOP = (1 << 64) - 1
HALF = 1 << 63
STEP = 0x9E3779B97F4A7C15
EDGES = [0, 1, 2, HALF - 1, HALF, HALF + 1, TOP - 1, TOP, (1 << 32) - 1, 1 << 32, (1 << 53) + 1]

PUBLIC = [
    ['example-1', '2 4 3 1\nL 5\n2 50 9\n0 70 3\n2 50 4\n4 99 1\n2 10 1\n'],
    ['example-2', '3 3 2 3\nG 5 42 6 10\nL 0\nG 2 42 1 10\n'],
]


def case(threads, slots, shown, blocks):
    lines = [f'{threads} {slots} {shown} {len(blocks)}']
    for b in blocks:
        if isinstance(b, tuple):
            lines.append('G %d %d %d %d' % b)
        else:
            lines.append(f'L {len(b)}')
            lines += ['%d %d %d' % c for c in b]
    return '\n'.join(lines) + '\n'


def hidden(r):
    out = []

    def add(name, threads, slots, shown, blocks):
        out.append([name, case(threads, slots, shown, blocks)])

    def u64():
        return r.choice(EDGES) if r.random() < 0.4 else r.getrandbits(r.choice([4, 32, 63, 64]))

    def pick(values, slots, n):
        """n listed claims with scores and ids from a small set, so that ties are common."""
        return [(r.randrange(slots), r.choice(values), r.choice(values)) for _ in range(n)]

    # Nothing to rank.
    add('no-blocks', 1, 1, 1, [])
    add('no-blocks-many-slots', r.randint(2, 8), 9, 4, [])
    add('empty-blocks', r.randint(1, 8), 5, 5, [[], (0, u64(), u64(), 0), [], (0, 0, 0, 7)])

    # Claims that look like an empty slot, each alone and then in pairs.
    add('one-lowest-claim', 1, 3, 3, [[(1, 0, TOP)]])
    corners = [(s, v) for s in (0, TOP) for v in (0, TOP)]
    add('corner-singles', r.randint(1, 8), 5, 5, [[(k, *c) for k, c in enumerate(corners)]])
    pairs = [(x, y) for x in corners for y in corners]
    listed = [(k, *c) for k, p in enumerate(pairs) for c in p]
    add('corner-pairs', r.randint(1, 8), 16, 16, [listed])
    r.shuffle(listed)
    add('corner-pairs-shuffled', r.randint(1, 8), 17, 17, [listed[:9], listed[9:]])
    add('zero-scores', r.randint(1, 8), 4, 4, [[(r.randrange(4), 0, u64()) for _ in range(9)]])

    # Ties: ids that go up, down, and across blocks; equal claims.
    x = u64()
    add('ids-up', 2, 1, 1, [[(0, x, k) for k in range(3, 12)]])
    add('ids-down', 2, 1, 1, [[(0, x, k) for k in range(12, 3, -1)]])
    add('scores-up', 2, 2, 2, [[(0, TOP - 9 + k, k) for k in range(9)]])
    add('scores-down', 2, 2, 2, [[(1, TOP - k, k) for k in range(9)]])
    add('equal-claims', r.randint(2, 8), 4, 4, [[(0, 5, 5)] * 2, [(1, 6, 6)] * 3 + [(1, 6, 7)],
                                               [(2, 8, 1), (2, 9, 1), (2, 9, 1)], [(3, x, x)] * 2])
    add('best-in-the-middle', 3, 3, 3, [[(s, v, 1) for s in range(3) for v in r.sample(range(90), 3)]])
    for k in range(4):
        values = r.sample(EDGES, 3)
        slots = r.randint(1, 6)
        add(f'edge-values-{k}', r.randint(1, 8), slots, slots,
            [pick(values, slots, r.randint(4, 30)) for _ in range(r.randint(1, 3))])

    # Void claims.
    s = r.randint(2, 50)
    seams = [s, s + 1, s - 1, 1 << 32, (1 << 32) + 1, (1 << 32) + s - 1, HALF, HALF + 1, TOP]
    add('void-seams', r.randint(1, 8), s, s, [[(v, TOP, k) for k, v in enumerate(seams)]])
    add('void-only', r.randint(1, 8), s, 2, [[(v, 1, 1) for v in seams if v >= s]])
    add('void-mixed', r.randint(1, 8), s, s,
        [[(r.choice([r.randrange(s), (r.randint(1, 9) << 32) + r.randrange(s)]), u64(), u64())
          for _ in range(80)], (s, u64(), u64(), 3)])
    add('void-one', r.randint(1, 8), 1, 1, [[(0, 3, 3), (r.randint(1, TOP >> 32) << 32, 4, 4)]])
    add('void-across-blocks', r.randint(1, 8), 1000, 1000,
        [[((k << r.randint(10, 63)) & TOP, TOP - k, k)] for k in range(1, 40)] + [(700, u64(), u64(), 5)])

    # Generated blocks: parameters at their edges.
    add('gen-one', 8, 7, 7, [(1, 0, TOP, 0)])
    add('gen-fewer-than-threads', 8, 3, 3, [(5, u64(), u64(), 4)])
    add('gen-seed-wraps', 3, 8, 8, [(50, TOP - r.randrange(9), 0, 1 << 63), (50, TOP, TOP, TOP)])
    add('gen-ids-up', 4, 3, 3, [(203, u64(), 0, 2)])
    add('gen-ids-down', 4, 3, 3, [(203, u64(), TOP, 2)])
    add('gen-ids-scrambled', 4, 3, 3, [(1001, u64(), r.getrandbits(64), 2)])
    add('gen-score-zero', r.randint(2, 8), 11, 11, [(500, u64(), r.getrandbits(64), 1)])
    add('gen-full-scores', r.randint(2, 8), 11, 11, [(150, u64(), u64(), 0), (151, u64(), u64(), HALF + 1)])
    seed = r.getrandbits(64)
    add('gen-same-block-twice', r.randint(2, 8), 40, 40, [(300, seed, 9, 0)] * 2)
    lag = r.randint(1, 40)
    add('gen-overlap', r.randint(2, 8), 40, 40,
        [(300, seed, u64(), 0), (300, (seed + lag * STEP) & TOP, u64(), 0)])
    add('gen-then-list', r.randint(2, 8), 6, 6, [(200, seed, 1000, 9), pick([7, 8, 1000], 6, 60)])
    add('list-then-gen', r.randint(2, 8), 6, 6, [pick([7, 8, 1000], 6, 60), (200, seed, 1000, 9)])

    # One input for several T.
    slots = r.randint(5, 30)
    body = [(r.randint(900, 1100), r.getrandbits(64), r.getrandbits(64), r.choice([3, 40, 0])),
            pick(EDGES, slots + 2, 50),
            (r.randint(900, 1100), r.getrandbits(64), r.getrandbits(64), r.choice([3, 40]))]
    for threads in (1, 2, 5, 7, 8):
        add(f'same-input-t{threads}', threads, slots, slots, body)

    # Many claims on few slots.
    add('crowd-one-slot', 8, 1, 1, [(120000 + r.randrange(99), seed, r.getrandbits(64), 0)])
    add('crowd-one-slot-ties', 8, 1, 1, [(90000 + r.randrange(99), seed, r.getrandbits(64), 3)])
    add('crowd-few-slots', 4, 3, 3, [(60000 + r.randrange(99), r.getrandbits(64), r.getrandbits(64), m)
                                     for m in (20000, 0, 20000)])
    add('crowd-short-blocks', 8, 64, 64, [(r.randrange(400), r.getrandbits(64), r.getrandbits(64), 50)
                                          for _ in range(300)])

    # Many slots.
    add('wide-sparse', r.randint(2, 8), 1 << 20, 3, [(5000, u64(), u64(), 2), [((1 << 20) - 1, 4, 4), (1 << 20, 5, 5)]])
    add('wide-print', r.randint(2, 8), 70000, 65536, [(150000, r.getrandbits(64), r.getrandbits(64), 4)])

    # Two or three claims per slot, so that nearly every claim changes the result.
    for k, modulus in enumerate((2, 0)):
        add(f'wide-pairs-{k}', 8, r.randint(150000, 170000), 5,
            [(400000 + r.randrange(99), r.getrandbits(64), r.getrandbits(64), modulus)])

    # Random mixtures.
    for k in range(9):
        slots = r.choice([1, 2, 3, 10, 64, 1000])
        blocks = []
        for _ in range(r.randint(1, 6)):
            if r.random() < 0.5:
                values = [u64() for _ in range(r.randint(1, 6))]
                blocks.append(pick(values, slots + r.randrange(2), r.randrange(60)))
            else:
                blocks.append((r.randrange(1500), u64(), u64(), r.choice([0, 1, 2, 5, 100, u64()])))
        add(f'random-{k}', r.randint(1, 8), slots, r.randint(0, slots), blocks)
    return out


def perf(r):
    slots = r.randint(500000, 700000)
    seed = r.getrandbits(64)
    n = 1900000
    listed = [(r.randrange(slots + 50), r.choice([r.randrange(120), r.getrandbits(64)]), r.getrandbits(64))
              for _ in range(60000)]
    return case(4, slots, 20000, [
        (n + r.randrange(1000), seed, r.getrandbits(64), 101),
        listed[:30000],
        (n + r.randrange(1000), r.getrandbits(64), r.getrandbits(64), 113),
        (n + r.randrange(1000), (seed + r.randrange(n) * STEP) & TOP, r.getrandbits(64), 101),
        listed[30000:],
        (n // 2 + r.randrange(1000), r.getrandbits(64), TOP, 128),
        (40000 + r.randrange(1000), r.getrandbits(64), 0, 0),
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
