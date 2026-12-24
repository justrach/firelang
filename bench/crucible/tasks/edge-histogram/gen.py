#!/usr/bin/env python3
"""Inputs for edge-histogram: gen.py public | hidden SEED | perf SEED"""
import json
import random
import struct
import sys
from math import inf, isfinite, nextafter

TOP = (1 << 64) - 1
SIGN = 1 << 63
ALL = TOP
MANT = (1 << 52) - 1
MAX = 1.7976931348623157e308
TINY = 5e-324
NANS = [0x7ff8000000000000, 0xfff8000000000000, 0x7ff0000000000001, 0xfff0000000000001, TOP, TOP >> 1]
SEEDS = [0, 1, SIGN - 1, SIGN, SIGN + 1, TOP - 1, TOP]

PUBLIC = [
    ['example-1', '''1
0000000000000000 3ff0000000000000 4 9 0
0000000000000000 8000000000000000 3fd0000000000000 3fcfffffffffffff
3fe8000000000000 3fefffffffffffff 3ff0000000000000 bff0000000000000 7ff8000000000000
'''],
    ['example-2', '''2
4000000000000000 4000000000000000 3 1 0
4000000000000000
bff0000000000000 4008000000000000 5 1 1
3fe3333333333333
18446744073709551615 1000 800fffffffffffff 3ff0000000000000
'''],
]


def bits(x):
    return struct.unpack('<Q', struct.pack('<d', x))[0]


def real(b):
    return struct.unpack('<d', struct.pack('<Q', b))[0]


def up(x, steps=1):
    return nextafter(x, inf, steps=steps)


def down(x, steps=1):
    return nextafter(x, -inf, steps=steps)


def edge(lo, hi, n, k):
    return (((hi - lo) * k) / n) + lo


def text(histograms, per_line=4):
    """histograms: list of (lo bits, hi bits, n, [value bits], [(seed, count, keep, set)])"""
    out = [str(len(histograms))]
    for lo, hi, n, values, groups in histograms:
        out.append(f'{lo:016x} {hi:016x} {n} {len(values)} {len(groups)}')
        hexes = [f'{v:016x}' for v in values]
        out.extend(' '.join(hexes[i:i + per_line]) for i in range(0, len(hexes), per_line))
        out.extend(f'{s} {c} {keep:016x} {force:016x}' for s, c, keep, force in groups)
    return '\n'.join(out) + '\n'


def probes(r, lo, hi, n, limit=60):
    """Values on, just below and just above edges and limits, plus some inside, shuffled."""
    ks = range(n + 1) if n < limit else sorted({0, 1, n - 1, n, *(r.randrange(n) for _ in range(limit))})
    vals = [lo, down(lo), up(lo), hi, down(hi), up(hi)]
    for k in ks:
        e = edge(lo, hi, n, k)
        vals += [e, nextafter(e, -inf), nextafter(e, inf)]
    for _ in range(12):
        x = lo + (hi - lo) * r.random()
        vals += [x, x] if r.random() < 0.2 else [x]
    out = [bits(v) for v in vals]
    r.shuffle(out)
    return out


def specials(r, count):
    pool = NANS + [bits(inf), bits(-inf), 0, SIGN, 1, SIGN | 1, bits(MAX), bits(-MAX), MANT, MANT + 1]
    return [r.choice(pool) if r.random() < 0.8 else r.getrandbits(64) for _ in range(count)]


def plain(r):
    lo = r.uniform(-10, 10)
    return lo, lo + r.uniform(0.5, 20), r.randrange(1, 50)


def decimal(r):
    lo = r.choice([0.0, 0.1, -1.0, -3.3, 0.7, 100.1, -0.3])
    return lo, lo + r.choice([1.0, 0.3, 3.0, 7.0, 0.7, 1.1]), r.choice([3, 5, 6, 7, 10, 11, 20, 49, 100])


def few_steps(r):
    """A range of only a few representable numbers, usually with more bins than numbers."""
    lo = r.choice([1.0, -1.0, 0.1, 1e16, -1e16, 3e-5, -7e200, 2.0 ** 53, 123456.789])
    return lo, up(lo, r.randrange(1, 24)), r.randrange(2, 80)


def subnormal(r):
    lo = r.choice([0, 0, 1, 5, 1000, MANT - 3]) * TINY * r.choice([1, -1])
    return lo, up(lo, r.choice([1, 2, 7, 40, 1000])), r.randrange(1, 60)


def huge(r):
    """The width is finite but width * k overflows for larger k."""
    lo = -MAX * r.uniform(0.05, 0.5)
    return lo, MAX * r.uniform(0.05, 0.49), r.randrange(2, 40)


def mixed_scale(r):
    a, b = 10.0 ** r.randrange(-300, 300), 10.0 ** r.randrange(-20, 20)
    lo, hi = r.choice([(-a, b), (-b, a), (-a, 0.0), (0.0, a), (-0.0, b)])
    return lo, hi, r.randrange(1, 64)


FAMILIES = [('plain', plain), ('decimal', decimal), ('few-steps', few_steps),
            ('subnormal', subnormal), ('huge', huge), ('mixed-scale', mixed_scale)]


def group(r, count):
    keep, force = r.choice([
        (ALL, 0),
        (SIGN | MANT, bits(1.0)),
        (SIGN | 0x003 << 52 | MANT, bits(2.0 ** -3)),
        (SIGN | 0x001 << 52 | 0xff << 44, bits(2.0)),
        (0x7 << 49, bits(-4.0)),
        (r.getrandbits(64), r.getrandbits(64)),
        (0, r.getrandbits(64)),
        (ALL, ALL >> 12),
    ])
    return r.choice(SEEDS + [r.getrandbits(64)] * 4), count, keep, force


def near(r, lo, count, width_bits):
    """Generated values that share the high bits of lo."""
    low = (1 << width_bits) - 1
    return r.getrandbits(64), count, low, bits(lo) & ~low & TOP


def invalids(r):
    one = bits(1.0)
    bad = [(one, one, 4), (bits(2.0), one, 4), (0, SIGN, 3), (SIGN, 0, 3), (one, bits(inf), 5),
           (bits(-inf), one, 5), (r.choice(NANS), one, 2), (one, r.choice(NANS), 2), (one, bits(2.0), 0),
           (bits(-MAX), bits(MAX), 2), (bits(-1e308), bits(1e308), 7), (bits(inf), bits(inf), 1)]
    return [(lo, hi, n, [r.choice([lo, hi, *NANS, 0]) for _ in range(r.randrange(5))],
             [group(r, r.randrange(20)) for _ in range(r.randrange(3))]) for lo, hi, n in bad]


def hidden(seed):
    r = random.Random(f'edge-histogram {seed}')
    cases = []

    def add(name, histograms, per_line=4):
        cases.append([name, text(histograms, per_line)])

    def make(family, extra=0, groups=0, count=40):
        lo, hi, n = family(r)
        return bits(lo), bits(hi), n, probes(r, lo, hi, n) + specials(r, extra), [group(r, count) for _ in range(groups)]

    add('empty', [])
    add('no-values', [(bits(0.0), bits(1.0), 5, [], [])])
    add('zero-counts', [(bits(0.0), bits(1.0), 5, [], [group(r, 0), group(r, 0)])])
    add('one-bin', [(bits(lo), bits(hi), 1, probes(r, lo, hi, 1), []) for lo, hi in [(0.1, 0.7), (-3.3, 1.1), (1.0, up(1.0))]])

    for name, family in FAMILIES:
        for i in range(4):
            add(f'{name}-{i}', [make(family)])
        add(f'{name}-many', [make(family, extra=3, groups=1) for _ in range(8)])

    # Zero with either sign as a limit and as a value.
    zeros = [0, SIGN, 1, SIGN | 1, bits(-1.0), bits(1.0)]
    add('signed-zero', [(lo, hi, n, zeros, []) for lo, hi in [(0, bits(1.0)), (SIGN, bits(1.0)), (bits(-1.0), 0), (bits(-1.0), SIGN)] for n in (1, 3)])
    add('specials', [(bits(-1.0), bits(1.0), 9, specials(r, 60), []), (bits(0.0), bits(MAX), 6, specials(r, 60), [])])

    bad = invalids(r)
    add('invalid-each', bad)
    add('equal-limits', [(b, b, 3, [b, 0, bits(9.5), NANS[0]], []) for b in (bits(2.5), bits(-0.1), 0, 1)])
    mixed = []
    for b in bad:
        mixed += [b, make(r.choice(FAMILIES)[1], extra=4)]
    r.shuffle(mixed)
    add('invalid-between', mixed)
    add('width-overflow', [(bits(-MAX * f), bits(MAX * f), 4, [0, bits(1.0), bits(MAX), bits(-MAX)], []) for f in (0.49, 0.5, 0.51, 0.75, 1.0)])
    add('width-overflow-values', [(bits(-1.2e308), bits(1.1e308), n, specials(r, 10) + [0], [group(r, 30)]) for n in (1, 2, 9)])

    add('seeds', [(bits(-4.0), bits(4.0), 16, [], [(s, 25, SIGN | 3 << 52 | MANT, bits(2.0 ** -3))]) for s in SEEDS])
    add('masks', [(bits(-3.0), bits(3.0), 7, [], [group(r, 50) for _ in range(6)]) for _ in range(6)])
    add('single-counts', [(bits(-3.0), bits(3.0), 50, [], [group(r, 1) for _ in range(40)])])
    add('duplicates', [(bits(0.1), bits(0.7), 6, [bits(edge(0.1, 0.7, 6, r.randrange(7))) for _ in range(300)], [])])
    lo, hi, n = decimal(r)
    add('one-per-line', [(bits(lo), bits(hi), n, probes(r, lo, hi, n), [group(r, 10)])], per_line=1)
    lo, hi, n = plain(r)
    add('spread-out', [(bits(lo), bits(hi), n, probes(r, lo, hi, n), [group(r, 10)])])
    cases[-1][1] = cases[-1][1].replace(' ', '   ', 40).replace('\n', ' \n\n  ', 5)

    lo = 0.1 + r.random()
    add('many-bins', [(bits(lo), bits(lo + 3.3), 65536, probes(r, lo, lo + 3.3, 65536, 400), [(r.getrandbits(64), 4000, 1 << 52 | MANT, bits(1.0) & ~(1 << 52))])])
    lo = 1.0 + r.randrange(1 << 20) * 2.0 ** -21
    hi = up(lo, r.randrange(150000, 250000))
    add('few-steps-per-bin', [(bits(lo), bits(hi), 65521, probes(r, lo, hi, 65521, 400), [near(r, lo, 4000, 18)])])
    lo = 2.0 ** 53 + 64 * r.randrange(1000)
    hi = up(lo, r.randrange(5, 12))
    add('many-equal-edges', [(bits(lo), bits(hi), 65536, probes(r, lo, hi, 65536, 200), [near(r, lo, 3000, 4)])])
    add('many-histograms', [make(r.choice(FAMILIES)[1], extra=1) if r.random() < 0.2 else
                            (bits(r.uniform(-2, 0)), bits(r.uniform(0, 2)), r.randrange(0, 5), specials(r, 2), [group(r, 3)])
                            for _ in range(200)])
    return cases


def perf(seed):
    r = random.Random(f'edge-histogram perf {seed}')

    def listed(lo, hi, n, count):
        out = []
        for _ in range(count):
            x = edge(lo, hi, n, r.randrange(n + 1))
            out.append(bits(r.choice((x, nextafter(x, -inf), nextafter(x, inf), lo + (hi - lo) * r.random()))))
        return out

    def seed64():
        return r.getrandbits(64)

    out = []
    # Ordinary range, values spread over several binades and both signs.
    lo, hi, n = -7.9 - r.random(), 7.1 + r.random(), r.randrange(50000, 65000)
    out.append((bits(lo), bits(hi), n, listed(lo, hi, n, 100000), [
        (seed64(), 2500000, SIGN | 1 << 52 | MANT, bits(2.0)), (seed64(), 1500000, SIGN | 3 << 52 | MANT, bits(2.0 ** -3))]))
    # About 16 representable numbers per bin.
    lo = 1.0 + r.randrange(1 << 20) * 2.0 ** -21
    hi, n = up(lo, r.randrange(1000000, 1048576)), r.randrange(60000, 65536)
    out.append((bits(lo), bits(hi), n, listed(lo, hi, n, 100000), [near(r, lo, 3000000, 20)]))
    # Far more bins than representable numbers.
    lo = 2.0 ** 53 + 64 * r.randrange(1000)
    hi, n = up(lo, r.randrange(8, 14)), 65536
    out.append((bits(lo), bits(hi), n, listed(lo, hi, n, 20000), [near(r, lo, 1000000, 4)]))
    # Arbitrary bit patterns.
    lo, hi, n = -1e300 * (1 + r.random()), 1e300 * (1 + r.random()), r.randrange(30000, 60000)
    out.append((bits(lo), bits(hi), n, listed(lo, hi, n, 20000), [(seed64(), 1000000, ALL, 0)]))
    return text(out)


def main():
    mode = sys.argv[1]
    if mode == 'public':
        print(json.dumps(PUBLIC))
    elif mode == 'hidden':
        print(json.dumps(hidden(int(sys.argv[2]))))
    elif mode == 'perf':
        sys.stdout.write(perf(int(sys.argv[2])))
    else:
        raise SystemExit(__doc__)


main()
