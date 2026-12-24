#!/usr/bin/env python3
"""Inputs for exact-total.

gen.py hidden SEED   JSON list of [name, input_text]
gen.py perf SEED     one large input
gen.py public        JSON list with the two examples of spec.md
"""
import json
import random
import sys

# Totals and values are handled here as integers counted in units of 2**-1074.
TOP = 2098                             # 2**TOP units = 2**1024
MAX_FINITE = ((1 << 53) - 1) << 2045   # largest finite value
OVERFLOW = (1 << TOP) - (1 << 2044)    # halfway between MAX_FINITE and 2**1024
CMIN, CMAX = -(1 << 31), (1 << 31) - 1
SIGN = 1 << 63

PUBLIC = [
    ('example-1', '2 2 3\n3 -1 2\n100 0 -7\n'
                  '3fb999999999999a 3fc999999999999a 3fd3333333333333\n'
                  '4024000000000000 bff8000000000000 0000000000000000\n'),
    ('example-2', '4 1 3\n1 1 -1\n1 0 -1\n2 5 0\n0 -3 0\n'
                  '7fe0000000000000 0000000000000001 7fe0000000000000\n'),
]


def pattern(m, k):
    """Bits of m * 2**k units, where 0 < m < 2**53 and the value is below 2**TOP."""
    size = m << k
    if size < 1 << 53:
        return size
    drop = size.bit_length() - 53
    return (drop << 52) + (size >> drop)


def show(count_lists, value_lists, n):
    lines = ['%d %d %d' % (len(count_lists), len(value_lists), n)]
    lines += [' '.join(map(str, cs)) for cs in count_lists]
    lines += [' '.join('%016x' % x for x in xs) for xs in value_lists]
    return '\n'.join(lines) + '\n'


def pairs_for(rng, piece):
    """(count, bits) pairs whose exact total is the integer piece."""
    out = []
    negative, rest = piece < 0, abs(piece)
    while rest:
        k = (rest & -rest).bit_length() - 1
        m = (rest >> k) & ((1 << rng.choice((53, 53, 52, 40, 21))) - 1)
        rest -= m << k
        count, over = 1, max(0, k + m.bit_length() - TOP)
        if over:
            count, k = 1 << over, k - over
        elif m.bit_length() < 40 and rng.random() < 0.5:
            count, m = m, 1            # carry the digits in the count
            if count > CMAX:
                count, m = 1, count
        bits = pattern(m, k)
        if negative:
            bits |= SIGN
        if count > CMAX or rng.random() < 0.5:
            count, bits = -count, bits ^ SIGN
        out.append((count, bits))
    return out


def noise(rng, low=0, high=2046):
    """Pairs that cancel exactly: one value whose counts add up to zero."""
    bits = rng.randrange(low, high + 1) << 52 | rng.getrandbits(52)
    a, b = rng.randrange(-(1 << 30), 1 << 30), rng.randrange(-(1 << 30), 1 << 30)
    return [(a, bits), (b, bits), (a + b, bits ^ SIGN)]


def on_target(rng, targets, noisy=0.4, low=0, high=2046):
    """One count list per target. A target is a list of integers that add up to the wanted total.

    The second value list is the first one with all signs flipped.
    """
    owned = []
    for i, pieces in enumerate(targets):
        for piece in pieces:
            owned += [(i, p) for p in pairs_for(rng, piece)]
        if rng.random() < noisy:
            owned += [(i, p) for p in noise(rng, low, high)]
    rng.shuffle(owned)
    n = len(owned)
    count_lists = [[0] * n for _ in targets]
    for at, (i, (count, _)) in enumerate(owned):
        count_lists[i][at] = count
    xs = [bits for _, (_, bits) in owned]
    return show(count_lists, [xs, [x ^ SIGN for x in xs]], n)


def some_count(rng, kind):
    if kind == 'mixed':
        kind = rng.choice(('small', 'small', 'wide', 'extreme'))
    if kind == 'small':
        return rng.randrange(-9, 100)
    if kind == 'wide':
        return rng.randint(CMIN, CMAX)
    return rng.choice((CMIN, CMAX, CMIN + 1, CMAX - 1, -1, 0, 1, 1 << 30, -(1 << 30)))


def some_value(rng, low, high):
    bits = rng.randint(low, high) << 52
    bits |= rng.choice((rng.getrandbits(52), rng.getrandbits(52), 0, (1 << 52) - 1, 1))
    return bits | (SIGN if rng.random() < 0.5 else 0)


def scatter(rng, r, c, n, kind, low, high):
    return show([[some_count(rng, kind) for _ in range(n)] for _ in range(r)],
                [[some_value(rng, low, high) for _ in range(n)] for _ in range(c)], n)


def odd53(rng):
    return 1 << 52 | rng.getrandbits(52) | 1


def tie(rng, parity, drop):
    kept = (odd53(rng) & ~1) | parity
    return [kept << drop, 1 << (drop - 1)]


def hidden(seed):
    rng = random.Random('exact-total hidden %d' % seed)
    cases = []

    def add(name, text):
        cases.append(['%s-%02d' % (name, len(cases)), text])

    add('no-pairs', show([[], [], []], [[], []], 0))
    add('no-count-lists', show([], [[some_value(rng, 0, 2046) for _ in range(3)]] * 2, 3))
    add('no-value-lists', show([[some_count(rng, 'mixed') for _ in range(4)]] * 2, [], 4))
    add('all-empty', '0 0 0\n')
    add('single', scatter(rng, 1, 1, 1, 'wide', 900, 1100))
    add('single-minimum', show([[CMIN]], [[some_value(rng, 1, 2000)]], 1))

    for shape in ((1, 1, 2), (2, 3, 5), (4, 2, 9), (3, 3, 17)):
        middle = rng.randrange(200, 1800)
        add('near', scatter(rng, *shape, 'mixed', middle - 4, middle + 4))
    for shape in ((2, 2, 6), (3, 4, 20), (5, 3, 40)):
        add('spread', scatter(rng, *shape, 'mixed', 0, 2046))
    add('plain', scatter(rng, 4, 4, 30, 'small', 1016, 1040))
    add('wide-counts', scatter(rng, 4, 4, 12, 'wide', 1000, 1050))

    # Exactly halfway between two neighbours, with an even and an odd lower neighbour.
    for low, high in ((1, 12), (1, 2044), (1, 2044), (900, 1100), (1980, 2044)):
        add('halfway', on_target(rng, [tie(rng, i & 1, rng.randint(low, high)) for i in range(10)]))
    # Halfway, then moved by one unit or by some smaller power of two.
    for low, high in ((2, 60), (62, 70), (66, 135), (130, 300), (300, 900), (600, 1500), (1500, 2044)):
        targets = []
        for i in range(10):
            drop = rng.randint(low, high)
            step = 1 << rng.choice((0, 0, rng.randrange(0, drop - 1), max(0, drop - 66)))
            targets.append(tie(rng, i & 1, drop) + [step if i % 4 < 2 else -step])
        add('beside-halfway', on_target(rng, targets))
    # Rounding up crosses a power of two.
    for low, high in ((1, 64), (300, 1500), (1, 2044)):
        targets = []
        for i in range(8):
            drop = rng.randint(low, high)
            full = [((1 << 53) - 1) << drop]
            targets.append(full + [[1 << (drop - 1)], [(1 << drop) - 1], [(1 << (drop - 1)) - 1],
                                   [1 << (drop - 1), 1 << rng.randrange(0, drop)]][i % 4])
        add('next-power', on_target(rng, targets))
    # The end of the finite range.
    edge = [[MAX_FINITE], [MAX_FINITE, 1], [OVERFLOW], [OVERFLOW, -1], [OVERFLOW, 1], [1 << TOP],
            [1 << TOP, -1], [MAX_FINITE, 1 << rng.randrange(1, 2043)], [OVERFLOW, -(1 << rng.randrange(1, 2043))]]
    add('range-end', on_target(rng, edge))
    add('range-end', on_target(rng, [[-sum(t)] for t in edge]))
    inside = [[MAX_FINITE, rng.randrange(1, 1 << 40) << rng.randrange(0, 2004)] for _ in range(6)]
    add('range-end', on_target(rng, inside, 0.8, 2000))
    # Far beyond the finite range.
    for _ in range(3):
        targets = []
        for _ in range(8):
            size = rng.choice((TOP, TOP + 5, 2111, 2112, 2113, 2120, 2127))
            targets.append([rng.choice((1, -1)) * ((1 << size) + (rng.getrandbits(50) << (size - 51)))])
        add('beyond', on_target(rng, targets))
    add('beyond-dense', scatter(rng, 4, 4, 64, 'extreme', 2040, 2046))
    big = [some_value(rng, 2046, 2046) & ~SIGN for _ in range(300)]
    add('beyond-one-sign', show([[CMAX] * 300, [CMIN] * 300, [CMAX - i for i in range(300)]], [big], 300))
    # Large parts cancel and leave a small total.
    for _ in range(4):
        targets = []
        for _ in range(6):
            huge = odd53(rng) << rng.randrange(1900, 2045)
            left = rng.choice((1, rng.getrandbits(52) + 1, odd53(rng) << rng.randrange(0, 1500)))
            targets.append([huge] * rng.randint(1, 3) + [left * rng.choice((1, -1))])
            targets[-1] += [-huge] * (len(targets[-1]) - 1)
        add('cancel', on_target(rng, targets, 0.8, 1900))
    # Zero totals, some from negative zeros or zero counts.
    zero = [[1 << 2000, -(1 << 2000)], [1, -1], [], [odd53(rng) << 700, -(odd53(rng) << 700)], []]
    add('zero', on_target(rng, zero[:3], 1.0))
    add('zero', on_target(rng, zero, 1.0, 0, 3))
    add('signed-zero', show([[1, 1, -1], [-1, 0, -5], [0, 0, CMIN]],
                            [[SIGN, SIGN, 0], [SIGN, 0, SIGN], [0, 0, some_value(rng, 5, 9)]], 3))
    # The bottom of the range: subnormal values and totals.
    add('bottom', on_target(rng, [[1], [(1 << 52) - 1], [1 << 52], [(1 << 52) + 1], [(1 << 53) - 1],
                                  [1 << 53], [1 << 53, 1], [1 << 53, 3], [1 << 53, 2]], 0.4, 0, 60))
    for shape in ((3, 3, 4), (4, 2, 12)):
        add('subnormal', scatter(rng, *shape, 'small', 0, 0))
    add('subnormal', scatter(rng, 4, 3, 25, 'mixed', 0, 3))
    # Word seams: totals just around powers of two whose exponent is a multiple of 32 or 64.
    for step in (64, 64, 32):
        targets = []
        for i in range(10):
            at = step * rng.randrange(1, TOP // step)
            targets.append([(1 << at) * rng.choice((1, -1)), rng.choice((1, -1)) << rng.choice((0, max(0, at - 53), max(0, at - 54), rng.randrange(at)))])
        add('seam', on_target(rng, targets))
    # Products that need more than 53 bits, against a value next to their sum.
    for _ in range(2):
        count_lists, xs = [], []
        for i in range(6):
            m, k = odd53(rng), rng.randrange(0, 1900)
            a, b = rng.randrange(1 << 29, 1 << 30) | 1, rng.randrange(1 << 29, 1 << 30) | 1
            near = m * (a + b)
            drop = near.bit_length() - 53
            count_lists.append([0] * (3 * i) + [a, b, -1] + [0] * (15 - 3 * i))
            xs += [pattern(m, k)] * 2 + [pattern(near >> drop, k + drop)]
        add('long-products', show(count_lists, [xs, [x ^ SIGN for x in xs]], 18))
    # Many pairs in one place.
    m = some_value(rng, 1000, 1000) | (1 << 52) - 1
    add('many-equal', show([[CMAX] * 5000, [CMIN] * 5000], [[m] * 5000, [m ^ i for i in range(5000)]], 5000))
    add('many-mixed', scatter(rng, 3, 3, 3000, 'wide', 1015, 1030))
    add('table', scatter(rng, 30, 25, 40, 'mixed', 0, 2046))
    text = scatter(rng, 3, 2, 5, 'mixed', 1000, 1040)
    add('layout-one-line', text.replace('\n', ' ').strip())
    add('layout-tall', '\n\n  ' + text.replace(' ', '\n').replace('\n', '\n \n', 3) + '\n\n ')
    return cases


def perf(seed):
    rng = random.Random('exact-total perf %d' % seed)
    r, c, n = 200, 200, 1200
    count_lists = []
    for i in range(r):
        kind = ('small', 'wide', 'mixed')[i % 3]
        count_lists.append([some_count(rng, kind) for _ in range(n)])
    value_lists = []
    for j in range(c):
        low, high = rng.choice(((1016, 1043), (1016, 1043), (960, 1080), (700, 1400),
                                (0, 2046), (0, 2046), (0, 40), (1990, 2046)))
        value_lists.append([rng.getrandbits(1) << 63 | rng.randint(low, high) << 52 | rng.getrandbits(52)
                            for _ in range(n)])
    rng.shuffle(count_lists)
    return show(count_lists, value_lists, n)


def main():
    mode = sys.argv[1]
    if mode == 'public':
        json.dump([list(p) for p in PUBLIC], sys.stdout)
    elif mode == 'hidden':
        json.dump(hidden(int(sys.argv[2])), sys.stdout)
    elif mode == 'perf':
        sys.stdout.write(perf(int(sys.argv[2])))
    else:
        raise SystemExit('usage: gen.py hidden SEED | perf SEED | public')


if __name__ == '__main__':
    main()
