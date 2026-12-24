"""Inputs for smear-clock.

gen.py public        the two examples of spec.md
gen.py hidden SEED   JSON list of [name, input]
gen.py perf SEED     one large input
"""
import json
import random
import sys

MAX = 2**64 - 1
SEGMENTS, COMMANDS, SWEPT = 100000, 200000, 2000000

PUBLIC = [
    ['example-1', '''4 7 40
10 100 1 1
20 110 2 3
29 114 0 1
33 112 5 2
R 28
R 9
B 111
B 113
B 99
S 20 1 9
S 5 7 100
'''],
    ['example-2', '''2 6 18446744073709551615
0 0 18446744073709551615 18446744073709551614
9223372036854775808 18446744073709551000 7 1
R 9223372036854775807
R 9223372036854775896
B 18446744073709551614
B 18446744073709551615
S 18446744073709551613 1 5
S 0 9223372036854775807 4
'''],
]


def reading(seg, x):
    t, c, p, d = seg
    return min(MAX, c + (x - t) * p // d)


def u64(v):
    return max(0, min(MAX, v))


class Clock:
    """A list of segments (t, c, p, d) up to tick e, and the commands collected for it."""

    def __init__(self, r, segs, e):
        self.r, self.segs, self.e, self.ops = r, segs, e, []

    def last(self, j):
        return self.segs[j + 1][0] - 1 if j + 1 < len(self.segs) else self.e

    def some_tick(self):
        """A tick at or near a seam, or anywhere in a segment."""
        r = self.r
        j = r.randrange(len(self.segs))
        a, b = self.segs[j][0], self.last(j)
        return u64(r.choice([a - 1, a, a + 1, b, b + 1, r.randint(a, b), r.randint(a, b)]))

    def some_reading(self):
        """A reading at or next to one that occurs."""
        r = self.r
        j = r.randrange(len(self.segs))
        a, b = self.segs[j][0], self.last(j)
        x = r.choice([a, b, r.randint(a, b), r.randint(a, b)])
        return u64(reading(self.segs[j], x) + r.choice([-1, 0, 0, 0, 1]))

    def ask(self, count):
        for _ in range(count):
            if self.r.random() < 0.4:
                self.ops.append(f'R {self.some_tick()}')
            else:
                self.ops.append(f'B {self.some_reading()}')
        return self

    def extremes(self):
        first = self.segs[0][0]
        for x in [0, u64(first - 1), first, self.e, u64(self.e + 1), MAX]:
            self.ops.append(f'R {x}')
        low = min(s[1] for s in self.segs)
        for c in [0, u64(low - 1), low, u64(low + 1), 2**63 - 1, 2**63, MAX - 1, MAX]:
            self.ops.append(f'B {c}')
        return self

    def sweep(self, x, s, k):
        self.ops.append(f'S {x} {s} {k}')
        return self

    def sweeps(self, count, longest=40):
        r = self.r
        span = self.e - self.segs[0][0]
        for _ in range(count):
            k = r.randint(0, longest)
            s = r.choice([0, 1, 1, 2, r.randint(1, 9), span // (k + 1) + 1, span // 3 + 1, r.randint(1, span + 1)])
            self.sweep(r.choice([self.some_tick(), self.segs[0][0], u64(self.segs[0][0] - 3)]), u64(s), k)
        return self

    def text(self):
        r = self.r
        if r.random() < 0.8:
            r.shuffle(self.ops)
        head = [f'{len(self.segs)} {len(self.ops)} {self.e}']
        return '\n'.join(head + [f'{t} {c} {p} {d}' for t, c, p, d in self.segs] + self.ops) + '\n'


def build(r, ticks, e, first, rate, jump):
    """Segments at the given ticks. rate() gives p, d and jump() the step at a seam."""
    segs = []
    c = first
    for j, t in enumerate(ticks):
        p, d = rate()
        segs.append((t, u64(c), p, d))
        if j + 1 < len(ticks):
            c = reading(segs[-1], ticks[j + 1] - 1) + jump()
    return Clock(r, segs, e)


def tiny_rate(r):
    return lambda: r.choice([(0, 1), (0, 7), (1, 1), (2, 3), (3, 2), (1, 7), (5, 1), (4, 6), (9, 3),
                             (r.randint(1, 9), r.randint(1, 9)), (r.randint(1, 9), r.randint(1, 9))])


def near_one(r, bits):
    def rate():
        d = r.randrange(2**(bits - 1), 2**bits)
        w = d >> r.randint(4, 30)
        return u64(d + r.randint(-w, w)), d
    return rate


def spread(r, first, e, n):
    """n different ticks from first to e, in order, with first among them."""
    ticks = {first}
    while len(ticks) < n:
        ticks.add(r.randint(first, e))
    return sorted(ticks)


def hidden(seed):
    r = random.Random(f'smear-clock hidden {seed}')
    cases = []

    def add(name, clock):
        cases.append([f'{name}-{sum(c[0].rsplit("-", 1)[0] == name for c in cases) + 1}', clock.text()])

    def seam():
        return r.choice([0, 0, 1, 1, 2, 5, -1, -3, -8])

    # Small numbers, every kind of seam and rate.
    for _ in range(10):
        n = r.randint(1, 7)
        first = r.randint(0, 6)
        e = first + r.randint(n, 60)
        add('small', build(r, spread(r, first, e, n), e, r.randint(0, 12), tiny_rate(r), seam)
            .extremes().ask(40).sweeps(12))

    # One segment, one tick, no commands.
    add('one-tick', Clock(r, [(0, 0, 0, 1)], 0).extremes().sweep(0, 0, 9).sweep(0, 1, 5))
    add('one-tick', Clock(r, [(MAX, MAX, MAX, MAX)], MAX).extremes().sweep(MAX, 0, 7).sweep(MAX, 1, 5).sweep(0, MAX, 3))
    add('one-tick', Clock(r, [(2**63, 77, 3, 2)], 2**63).extremes().sweep(2**63 - 1, 1, 4).sweep(2**63, MAX, 3))
    add('no-commands', build(r, spread(r, 3, 50, 4), 50, 9, tiny_rate(r), seam))

    # Every tick is a segment.
    for _ in range(2):
        first = r.choice([0, 5, MAX - 40])
        add('dense', build(r, list(range(first, first + 41)), first + 40, 20, tiny_rate(r), seam)
            .extremes().ask(60).sweeps(8))

    # Frozen stretches, equal and repeated readings.
    for _ in range(3):
        n = r.randint(4, 12)
        ticks = spread(r, 0, 200, n)
        add('frozen', build(r, ticks, 200, 50, lambda: (0, r.choice([1, 3, MAX])) if r.random() < 0.6 else (1, r.randint(1, 5)),
                            lambda: r.choice([0, 0, 0, 1, -1])).extremes().ask(50).sweeps(10))

    # Clocks that go far back at seams, with nested dips.
    for _ in range(4):
        n = r.randint(8, 40)
        ticks = spread(r, r.randint(0, 9), 3000, n)
        add('steps-back', build(r, ticks, 3000, 1000, tiny_rate(r), lambda: r.choice([-400, -150, -60, -20, 1, 90, 300]))
            .extremes().ask(120).sweeps(10, 200))

    # Full-width numbers, rates close to 1.
    for bits in [40, 52, 63, 64, 64]:
        n = r.randint(3, 30)
        first = r.randrange(2**50)
        e = r.randrange(2**62, 2**64)
        back = 2**r.randint(30, 60)
        add('wide', build(r, spread(r, first, e, n), e, r.randrange(2**52), near_one(r, bits), lambda: r.randint(-back, back))
            .extremes().ask(90).sweeps(10, 60))

    # Full-width numbers, any rate that keeps readings in range for a while.
    for _ in range(4):
        n = r.randint(3, 20)
        e = r.randrange(2**63, 2**64)

        def rate():
            p, d = r.randrange(1, 2**r.randint(1, 64)), r.randrange(2**62, 2**64)
            return p, d
        add('slow', build(r, spread(r, 0, e, n), e, r.randrange(2**40), rate, lambda: r.randint(-2**20, 2**50))
            .extremes().ask(90).sweeps(10, 60))

    # Readings that hit the largest value before the end of a segment.
    for kind in range(5):
        n = r.randint(2, 6)
        e = r.choice([MAX, MAX - 1, 2**63, 10**6])
        c = MAX - r.choice([3, 50, 10**5])
        clock = build(r, spread(r, 0, e, n), e, c, lambda: (r.randrange(2**63, 2**64), r.randrange(1, 2**64)),
                      lambda: -r.choice([0, 1, 40, 10**6, 2**62]))
        for j, (t, c, p, d) in enumerate(clock.segs):
            x = t + ((MAX - c) * d + p - 1) // p      # the first tick of this segment at the largest reading
            for y in range(x - 2, x + 3):
                if t <= y <= clock.last(j):
                    clock.ops.append(f'R {y}')
                    clock.sweep(y, 1, 3)
        add('ceiling', clock.extremes().ask(60).sweeps(8))

    # First reading 0, so that a lookup just below the top spans the whole range.
    for p, d in [(MAX, MAX), (MAX - 1, MAX), (MAX, MAX - 1), (1, MAX), (2**63, 2**63 + 1)]:
        clock = Clock(r, [(0, 0, p, d)], MAX)
        for y in range(MAX - 4, MAX + 1):
            clock.ops += [f'R {y}', f'B {y}', f'R {y - 2**63}', f'B {y - 2**63}']
        add('whole-range', clock.extremes().ask(30).sweep(MAX - 3, 1, 9).sweep(2**63 - 2, 1, 5).sweep(0, 2**62, 6))

    # Ticks right below 2^64.
    for _ in range(4):
        n = r.randint(2, 6)
        first = MAX - r.randint(20, 60)
        e = MAX - r.choice([0, 0, 1, 2])
        clock = build(r, spread(r, first, e, n), e, r.choice([0, 10, 2**63 - 9]), tiny_rate(r), seam)
        for s in [1, 2, 7, 2**63, MAX, MAX - 5]:
            clock.sweep(r.randint(first, e), s, r.randint(3, 80))
        add('last-ticks', clock.extremes().ask(40))

    # Many segments.
    for n in [500, 1024, 3000]:
        e = r.randrange(2**62, 2**64)
        jump = e // n
        add('many', build(r, spread(r, r.randrange(1000), e, n), e, 2**50, near_one(r, 60), lambda: r.randint(-2 * jump, 3 * jump) if r.random() < 0.3 else 1)
            .extremes().ask(300).sweeps(10, 500))
    return cases


def perf(seed):
    r = random.Random(f'smear-clock perf {seed}')
    n = SEGMENTS
    e = r.randrange(2**63, 2**63 + 2**62)
    gap = e // n
    ticks = sorted({r.randrange(2**40, e) for _ in range(n + 50)})
    ticks = sorted(r.sample(ticks, n))
    close = near_one(r, 60)

    def rate():
        y = r.random()
        if y < 0.02:
            return 0, 1
        if y < 0.3:
            d = r.randrange(2**58, 2**60)
            return d // r.randint(2, 5000), d
        return close()

    def jump():
        y = r.random()
        return 1 if y < 0.6 else r.randint(0, gap) if y < 0.85 else -r.randint(0, 6 * gap)

    clock = build(r, ticks, e, 2**45, rate, jump)
    top = max(s[1] for s in clock.segs)
    sweeps = 4000
    k = SWEPT // sweeps
    for _ in range(sweeps):
        s = r.randint(1, gap // 50) if r.random() < 0.3 else r.randint(gap // 50, 30 * gap)
        clock.sweep(r.randrange(ticks[0], e - s * k), s, k)
    while len(clock.ops) < COMMANDS:
        clock.ops.append(f'R {r.randrange(e)}' if r.random() < 0.4 else f'B {r.randrange(top)}')
    r.shuffle(clock.ops)
    return clock.text()


def main():
    mode = sys.argv[1]
    if mode == 'public':
        json.dump(PUBLIC, sys.stdout)
    elif mode == 'hidden':
        json.dump(hidden(int(sys.argv[2])), sys.stdout)
    elif mode == 'perf':
        sys.stdout.write(perf(int(sys.argv[2])))
    else:
        raise SystemExit('usage: gen.py hidden SEED | perf SEED | public')


main()
