"""Inputs for residue-dividends.

gen.py public | gen.py hidden SEED   print a JSON list of [name, input_text]
gen.py perf SEED                     prints one large input
"""
import json
import random
import sys

MAX = 2**64 - 1

PUBLIC = [
    ['example-1', '''3 6
1 2 4
D 10
Q 3
W 3 1
D 5
T 2 4
Q 2
'''],
    ['example-2', '''2 7
0 0
D 18446744073709551000
W 1 9223372036854775808
W 2 9223372036854775808
W 2 9223372036854775807
D 616
D 615
T 1 18446744073709551615
'''],
]


def text(weights, ops):
    lines = [f'{len(weights)} {len(ops)}', ' '.join(map(str, weights))]
    lines += [' '.join(map(str, op)) for op in ops]
    return '\n'.join(lines) + '\n'


def split(r, total, n):
    """n weights with the given sum; some may be zero."""
    cuts = sorted(r.randint(0, total) for _ in range(n - 1))
    return [b - a for a, b in zip([0] + cuts, cuts + [total])]


def spread(r):
    """An integer in 0..2^64-1 with a random bit length."""
    return r.getrandbits(r.randint(0, 64))


def mix(r, n, count, deposit, weight, p_deposit=0.45, p_weight=0.2, p_take=0.12):
    ops = []
    for _ in range(count):
        t = r.random()
        if t < p_deposit:
            ops.append(('D', deposit()))
        elif t < p_deposit + p_weight:
            ops.append(('W', r.randint(1, n), weight()))
        elif t < p_deposit + p_weight + p_take:
            ops.append(('T', r.randint(1, n), r.choice([0, 1, r.randint(0, 50), spread(r), MAX])))
        else:
            ops.append(('Q', r.randint(1, n)))
    return ops


def small(r):
    n = r.randint(1, 6)
    top = r.choice([3, 10, 40])
    return text([r.randint(0, top) for _ in range(n)],
                mix(r, n, r.randint(20, 80), lambda: r.randint(0, 60), lambda: r.randint(0, top)))


def crumbs(r):
    """Deposits smaller than the total weight, many periods."""
    n = r.randint(3, 12)
    return text([r.randint(1, 9) for _ in range(n)],
                mix(r, n, 120, lambda: r.randint(0, 7), lambda: r.randint(0, 9), 0.4, 0.3, 0.05))


def drought(r):
    """The total weight drops to zero and comes back."""
    n = r.randint(1, 4)
    ops = []
    for _ in range(r.randint(3, 6)):
        ops += mix(r, n, 8, lambda: r.randint(0, 99), lambda: r.randint(0, 5))
        ops += [('W', i, 0) for i in range(1, n + 1)]
        ops += [('D', r.randint(1, 99)), ('Q', r.randint(1, n)), ('D', r.randint(0, 9))]
        ops += [('W', r.randint(1, n), r.randint(1, 5)), ('Q', r.randint(1, n))]
    return text([0] * n, ops)


def repeats(r):
    """Weight commands that restate the current weight."""
    n = r.randint(2, 6)
    weights = [r.randint(1, 30) for _ in range(n)]
    ops = []
    now = weights[:]
    for _ in range(40):
        ops.append(('D', r.randint(1, 40)))
        i = r.randrange(n)
        if r.random() < 0.2:
            now[i] = r.randint(1, 30)
        ops.append(('W', i + 1, now[i]))
        ops.append(('Q', r.randint(1, n)))
    ops += [('Q', i) for i in range(1, n + 1)]
    return text(weights, ops)


def wide(r):
    """All magnitudes up to 64 bits, with deposits and weights that get rejected."""
    n = r.randint(1, 8)
    return text(split(r, spread(r), n), mix(r, n, 100, lambda: spread(r) >> r.randint(0, 6), lambda: spread(r)))


def heavy(r):
    """Large weights and a large pool in every period."""
    n = r.randint(2, 9)
    weights = split(r, r.randint(2**63, MAX), n)
    now = weights[:]
    ops = []
    for _ in range(30):
        ops.append(('D', r.randint(2**57, 2**59)))
        ops.append(('Q', r.randint(1, n)))
        i, j = r.randrange(n), r.randrange(n)
        room = MAX - sum(now) + now[i]
        new = r.choice([room, r.randint(0, room), now[i], room - min(room, r.randint(0, 3))])
        now[i] = new
        ops.append(('W', i + 1, new))
        ops.append(('Q', j + 1))
        if r.random() < 0.3:
            ops.append(('T', j + 1, spread(r)))
    ops += [('Q', i) for i in range(1, n + 1)]
    return text(weights, ops)


def full_weight(r):
    """Total weight exactly at, one below and one above the limit."""
    n = r.randint(2, 5)
    now = split(r, MAX, n)
    weights = now[:]
    ops = [('D', r.randint(2**60, 2**61))]
    for _ in range(12):
        i = r.randrange(n)
        room = MAX - sum(now) + now[i]
        ops += [('W', i + 1, min(MAX, room + 1)), ('Q', i + 1)]
        now[i] = min(MAX, room + 1) if room == MAX else now[i]
        ops += [('W', i + 1, room), ('Q', r.randint(1, n)), ('D', r.randint(1, 2**58))]
        now[i] = room
        if r.random() < 0.5:
            now[i] = room - min(room, 1)
            ops += [('W', i + 1, now[i])]
    return text(weights, ops)


def refused(r):
    """Weight commands over the limit, between deposits of the same period."""
    n = r.randint(3, 7)
    now = split(r, MAX - r.randint(0, 2), n)
    weights = now[:]
    ops = []
    for _ in range(25):
        i = r.randrange(n)
        room = MAX - sum(now) + now[i]
        ops.append(('D', r.choice([r.randint(1, 30), r.randint(1, 2**58)])))
        if room < MAX:
            ops.append(('W', i + 1, r.choice([room + 1, r.randint(room + 1, MAX), MAX])))
        ops += [('D', r.randint(1, 30)), ('Q', r.randint(1, n)), ('Q', i + 1)]
        if r.random() < 0.15:
            now[i] = r.randint(room - room // 8, room)
            ops.append(('W', i + 1, now[i]))
    ops += [('Q', i) for i in range(1, n + 1)]
    return text(weights, ops)


def full_pool(r):
    """Accepted deposits end exactly at the limit; deposits around that are rejected."""
    n = r.randint(1, 5)
    ops = []
    left = MAX
    for _ in range(r.randint(2, 6)):
        a = r.randint(0, left)
        left -= a
        ops += [('D', a), ('Q', r.randint(1, n)), ('D', min(MAX, left + 1)), ('T', r.randint(1, n), spread(r))]
        if r.random() < 0.5:
            ops.append(('W', r.randint(1, n), spread(r) >> 4))
    ops += [('D', left), ('Q', 1), ('D', 1), ('D', 0), ('D', MAX), ('Q', n), ('W', 1, r.randint(1, 9))]
    ops += [('D', 1), ('Q', 1), ('T', n, MAX), ('D', 1), ('Q', n)]
    return text(split(r, r.randint(1, MAX >> 3), n), ops)


def limbs(r):
    """Total weights and pools that sit on 32-bit and 64-bit seams."""
    totals = [2**63, 2**63 + 1, 2**63 - 1, 2**32, 2**32 - 1, 2**32 + 1, MAX, MAX - 1, 2**63 + 2**32 - 1,
              2**64 - 2**32, 2**64 - 2**32 + 1, 2**64 - 2**32 - 1, 2**33 - 1, 2**48, 3 * 2**62, 2**31]
    pools = [2**32, 2**32 - 1, 2**32 + 1, 2**63, 2**63 - 1, 2**64 - 2**32, 2**64 - 2**33 + 1, 2**48 - 1, MAX]
    n = r.randint(2, 4)
    now = [0] * n
    ops = [('D', r.choice(pools))]
    for _ in range(14):
        total = r.choice(totals)
        want = split(r, total, n) if r.random() < 0.5 else [total - (n - 1)] + [1] * (n - 1)
        r.shuffle(want)
        ops += [('W', i + 1, 0) for i in range(n)]
        ops += [('W', i + 1, w) for i, w in enumerate(want)]
        ops += [('Q', i + 1) for i in range(n)]
        ops += [('D', r.choice(pools) >> r.choice([0, 1, 4, 16]))]
        ops += [('Q', i + 1) for i in range(n)]
    return text(now, ops)


def indexes(r):
    """Claimant numbers that do not exist."""
    n = r.randint(1, 5)
    weights = [r.randint(1, 20) for _ in range(n)]
    ops = []
    for _ in range(40):
        i = r.choice([0, n + 1, n, 1, MAX, 2**63, 2**32, 2**32 + 1, r.randint(1, n)])
        ops.append(r.choice([('Q', i), ('T', i, r.randint(0, 30)), ('W', i, r.randint(0, 20))]))
        ops.append(('D', r.randint(0, 30)))
    return text(weights, ops)


def crowd(r, n, count, p_weight):
    room = MAX // n
    weights = [r.choice([0, r.randint(1, room), r.randint(1, room), r.randint(1, 1000)]) for _ in range(n)]
    top = MAX // (count + 1)
    return text(weights, mix(r, n, count, lambda: r.randint(0, top), lambda: r.randint(0, room), 0.4, p_weight))


FIXED = [
    ['no-commands', '1 0\n0\n'],
    ['no-commands-weights', '3 0\n5 0 18446744073709551610\n'],
    ['zero-weight-only', text([0], [('D', 7), ('Q', 1), ('T', 1, 7), ('W', 1, 0), ('Q', 1), ('D', 3)])],
    ['single-claimant', text([1], [('D', MAX), ('Q', 1), ('T', 1, MAX - 1), ('Q', 1), ('W', 1, MAX), ('W', 1, MAX),
                                   ('Q', 1), ('T', 1, 5), ('T', 1, 5), ('D', 1), ('D', 0)])],
    ['all-max', text([MAX], [('D', MAX), ('Q', 1), ('W', 1, MAX), ('Q', 1), ('W', 1, 1), ('T', 1, MAX), ('Q', 1)])],
    ['product-2-64', text([2**32, 2**32], [('D', 2**32), ('Q', 1), ('D', 1), ('Q', 2), ('W', 1, 2**32), ('D', 2**32 - 1),
                                           ('Q', 1), ('Q', 2)])],
]

KINDS = [(small, 7), (crumbs, 5), (drought, 4), (repeats, 4), (wide, 7), (heavy, 5), (full_weight, 4),
         (refused, 4), (full_pool, 4), (limbs, 4), (indexes, 3)]


def hidden(seed):
    r = random.Random(f'residue-dividends hidden {seed}')
    cases = [list(c) for c in FIXED]
    for make, count in KINDS:
        cases += [[f'{make.__name__}-{k}', make(r)] for k in range(1, count + 1)]
    cases.append(['crowd-150', crowd(r, 150, 1500, 0.1)])
    cases.append(['crowd-2000', crowd(r, 2000, 1500, 0.02)])
    return cases


def perf(seed):
    """2000 claimants, 8000 weight commands, 600000 commands in all."""
    r = random.Random(f'residue-dividends perf {seed}')
    n, periods, each = 2000, 8000, 75
    room = MAX // n
    weights = [r.randint(room // 8, room) if r.random() < 0.95 else 0 for _ in range(n)]
    top = MAX // (periods * each)
    ops = []
    for _ in range(periods):
        for _ in range(each - 1):
            t = r.random()
            if t < 0.6:
                ops.append(('D', r.randint(0, top)))
            elif t < 0.9:
                ops.append(('Q', r.randint(1, n)))
            else:
                ops.append(('T', r.randint(1, n), r.randint(0, 2 * top)))
        ops.append(('W', r.randint(1, n), r.randint(room // 8, room) if r.random() < 0.95 else 0))
    return text(weights, ops)


def main():
    mode = sys.argv[1]
    if mode == 'public':
        print(json.dumps(PUBLIC))
    elif mode == 'hidden':
        print(json.dumps(hidden(int(sys.argv[2]))))
    else:
        sys.stdout.write(perf(int(sys.argv[2])))


main()
