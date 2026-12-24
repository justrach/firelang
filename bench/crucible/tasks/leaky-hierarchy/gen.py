"""Inputs for leaky-hierarchy.

gen.py public | gen.py hidden SEED   print a JSON list of [name, input_text]
gen.py perf SEED                     prints one large input
"""
import json
import random
import sys

END = 2**64 - 1

PUBLIC = [
    ['example-1', '''2 6
0 6 1 4
1 5 2 3
T 0 2 8
W 2 2 5
T 1 2 5
S 4 2 9 1 5
T 9 2 4
P 9 2 12
'''],
    ['example-2', '''1 4
0 18446744073709551615 18446744073709551615 18446744073709551614
T 18446744073709551000 1 18446744073709551615
W 18446744073709551000 1 615
W 18446744073709551000 1 616
P 18446744073709551600 1 18446744073709551615
'''],
]


def clip(x):
    return max(0, min(END, x))


class Script:
    """Collects commands and tracks the levels, so that a generator can aim at exact boundaries."""

    def __init__(self, buckets):
        self.buckets = [tuple(b) for b in buckets]
        self.up = [0] + [b[0] for b in self.buckets]
        self.rate = [None] + [b[1:] for b in self.buckets]
        self.units = [0] + [c * d for _, c, _, d in self.buckets]
        self.seen = [0] * len(self.up)
        self.now = 0
        self.ops = []

    def at(self, k, t):
        c, p, d = self.rate[k]
        return min(c * d, self.units[k] + p * (t - self.seen[k]))

    def path(self, b):
        found = []
        while b:
            found.append(b)
            b = self.up[b]
        return found

    def move(self, t):
        self.now = max(self.now, t)
        for k in range(1, len(self.up)):
            self.units[k], self.seen[k] = self.at(k, self.now), self.now

    def payable(self, b, t):
        """The whole tokens that the chain of b has at time t (not before the clock)."""
        t = max(t, self.now)
        return sum(self.at(k, t) // self.rate[k][2] for k in self.path(b))

    def room(self, b, t):
        t = max(t, self.now)
        return sum((c * d - self.at(k, t)) // d for k in self.path(b) for c, _, d in [self.rate[k]])

    def capacity(self, b):
        return sum(self.rate[k][0] for k in self.path(b))

    def wait(self, b, a, end=END):
        """The first time from the clock on at which a tokens can be taken from b, or None."""
        if self.payable(b, end) < a:
            return None
        low, high = self.now, end
        while low < high:
            middle = (low + high) // 2
            if self.payable(b, middle) >= a:
                high = middle
            else:
                low = middle + 1
        return low

    def take(self, t, b, a):
        self.ops.append(('T', t, b, a))
        self.move(t)
        if self.payable(b, self.now) >= a:
            for k in self.path(b):
                paid = min(a, self.units[k] // self.rate[k][2])
                self.units[k] -= paid * self.rate[k][2]
                a -= paid

    def put(self, t, b, a):
        self.ops.append(('P', t, b, a))
        self.move(t)
        for k in self.path(b):
            c, _, d = self.rate[k]
            accepted = min(a, (c * d - self.units[k]) // d)
            self.units[k] += accepted * d
            a -= accepted

    def ask(self, t, b, a):
        self.ops.append(('W', t, b, a))
        self.move(t)

    def change(self, t, b, c, p, d):
        self.ops.append(('S', t, b, c, p, d))
        self.move(t)
        self.units[b] = min(self.units[b] * d // self.rate[b][2], c * d)
        self.rate[b] = (c, p, d)

    def text(self, shift=0):
        """The input; shift moves all times, which is harmless because every bucket starts full."""
        lines = [f'{len(self.buckets)} {len(self.ops)}']
        lines += [' '.join(map(str, b)) for b in self.buckets]
        for kind, t, *rest in self.ops:
            t += shift
            assert 0 <= t <= END
            lines.append(' '.join(map(str, [kind, t] + rest)))
        return '\n'.join(lines) + '\n'


def spread(r, bits=64):
    """An integer below 2^bits with a random bit length."""
    return r.getrandbits(r.randint(0, bits))


def tree(r, n, bucket, deep=0.6):
    """n buckets; a parent is often the bucket just before, and no chain is longer than 32."""
    up, depth = [0], [0]
    for k in range(1, n + 1):
        f = k - 1 if r.random() < deep else r.randint(0, k - 1)
        while depth[f] >= 32:
            f = up[f]
        up.append(f)
        depth.append(depth[f] + 1)
    return Script([(up[k], *bucket()) for k in range(1, n + 1)])


def mixed(r, s, count, step, amount, bucket, late=0.1, p_take=0.5, p_put=0.2, p_ask=0.2):
    """count random commands; amount(b) gives a number of tokens and step() a gap."""
    n = len(s.buckets)
    t = s.now
    for _ in range(count):
        t = clip(t + step())
        at = clip(t - r.randint(1, 1 + 4 * max(1, step()))) if r.random() < late else t
        b = r.randint(1, n)
        x = r.random()
        if x < p_take:
            s.take(at, b, amount(b))
        elif x < p_take + p_put:
            s.put(at, b, amount(b))
        elif x < p_take + p_put + p_ask:
            s.ask(at, b, amount(b))
        else:
            s.change(at, b, *bucket())
    return s


def small(r):
    top = r.choice([3, 8, 30])

    def bucket():
        return r.randint(0, top), r.randint(0, 5), r.randint(1, 9)

    s = tree(r, r.randint(1, 7), bucket)
    return mixed(r, s, r.randint(30, 80), lambda: r.randint(0, 5), lambda b: r.randint(0, top + 3), bucket).text()


def drip(r):
    """Slow rates and one-tick gaps, so that most refills are less than one token."""
    def bucket():
        d = r.choice([3, 7, 10, 97, 1000])
        return r.randint(1, 6), r.randint(1, d - 1), d

    s = tree(r, r.randint(2, 4), bucket)
    return mixed(r, s, 120, lambda: r.randint(0, 2), lambda b: r.choice([1, 1, 2, 3, s.payable(b, s.now)]), bucket,
                 0.05, 0.55, 0.15, 0.27).text()


def late(r):
    """Many commands whose time is before the clock."""
    def bucket():
        return r.randint(1, 40), r.randint(1, 9), r.randint(1, 9)

    s = tree(r, r.randint(1, 5), bucket)
    return mixed(r, s, 80, lambda: r.choice([0, 1, 2, 9, 30]), lambda b: r.randint(1, 60), bucket, 0.6).text()


def ladder(r):
    """One chain of the maximal length with small buckets; most commands reach far up."""
    def bucket():
        return r.randint(0, 4), r.randint(0, 3), r.randint(1, 30)

    n = 32
    s = Script([(k, *bucket()) for k in range(n)])
    t = 0
    for _ in range(90):
        t += r.choice([0, 0, 1, 2, 5, 20])
        b = r.choice([n, n, n - 1, r.randint(1, n)])
        x = r.random()
        if x < 0.45:
            s.take(t, b, max(0, s.payable(b, t) - r.choice([-1, 0, 0, 1, 5, 20])))
        elif x < 0.65:
            s.put(t, b, max(0, s.room(b, t) - r.choice([-2, 0, 1, 5, 20])))
        elif x < 0.92:
            s.ask(t, b, r.randint(0, s.capacity(b) + 1))
        else:
            s.change(t, r.randint(1, n), *bucket())
    return s.text()


def family(r):
    """Many buckets that share one parent."""
    n = r.randint(6, 12)
    buckets = [(0, r.randint(10, 60), r.randint(1, 7), r.randint(1, 5))]
    buckets += [(1, r.randint(0, 6), r.randint(0, 4), r.randint(1, 9)) for _ in range(n - 1)]
    s = Script(buckets)
    return mixed(r, s, 100, lambda: r.randint(0, 3), lambda b: r.randint(0, 14),
                 lambda: (r.randint(0, 9), r.randint(0, 4), r.randint(1, 9)), 0.1, 0.6, 0.15, 0.2).text()


def edges(r):
    """Takes and puts that hit the exact limit, one below and one above, of any magnitude."""
    bits = r.choice([4, 20, 60, 64])

    def bucket():
        return spread(r, bits), spread(r, bits), max(1, spread(r, bits))

    s = tree(r, r.randint(1, 5), bucket)
    t = 0
    for _ in range(60):
        t += spread(r, max(1, r.choice([3, bits - 6])))
        b = r.randint(1, len(s.buckets))
        near = r.choice([-1, 0, 0, 1, 1])
        x = r.random()
        if x < 0.35:
            s.take(t, b, clip(s.payable(b, t) + near))
        elif x < 0.5:
            s.take(t, b, clip(s.payable(b, t) // 2 + near))
        elif x < 0.75:
            s.put(t, b, clip(s.room(b, t) + near))
        elif x < 0.95:
            s.ask(t, b, clip(r.choice([s.payable(b, t), s.capacity(b), s.payable(b, END)]) + near))
        else:
            s.change(t, b, *bucket())
    return s.text()


def crumbs(r):
    """Puts into buckets whose level has a fraction close to their capacity."""
    def bucket():
        d = r.choice([2, 3, 10, 2**32 + 1, END])
        return r.randint(1, 9), r.randint(1, max(1, min(d - 1, d // 3 + 1))), d

    s = tree(r, r.randint(1, 4), bucket, 0.9)
    t = 0
    for _ in range(35):
        b = r.randint(1, len(s.buckets))
        s.take(t, b, r.randint(1, 1 + s.payable(b, t)))
        t += r.randint(1, 3)
        s.put(t, b, clip(s.room(b, t) + r.choice([0, 1, 1, 2, 9])))
        if r.random() < 0.3:
            s.ask(t, b, s.capacity(b))
    return s.text()


def gaps(r):
    """Capacities, rates and gaps close to 2^64, so that a refill has close to 128 bits."""
    def bucket():
        return END - spread(r, 40), END - spread(r, r.choice([3, 63])), END - spread(r, r.choice([3, 63]))

    s = tree(r, r.randint(1, 3), bucket, 0.9)
    b = len(s.buckets)
    s.take(r.randint(0, 9), b, spread(r, 50) + 1)
    for _ in range(4):
        s.take(s.now, r.randint(1, b), spread(r, 60) + 1)
        s.ask(s.now, b, END)
    s.ask(END - spread(r, 8), b, END)
    s.take(s.now, b, END - spread(r, 10))
    s.put(END - r.randint(0, 2), b, spread(r, 64))
    s.take(END, 1, spread(r, 64))
    return s.text()


def crowded(r):
    """The tokens of a chain add up to more than 2^64."""
    def bucket():
        return END - spread(r, 62), spread(r, 40), max(1, spread(r, 40))

    n = r.randint(2, 9)
    s = Script([(k, *bucket()) for k in range(n)])
    t = 0
    for _ in range(30):
        t += spread(r, 58)
        b = r.randint(2, n)
        x = r.random()
        if x < 0.6:
            s.take(t, b, r.choice([END, END - spread(r, 40), spread(r), clip(s.payable(b, t))]))
        elif x < 0.75:
            s.put(t, b, spread(r))
        else:
            s.ask(t, b, r.choice([END, END - spread(r, 50)]))
    return s.text()


def finale(r):
    """The answer to a W is the last time, a time next to it, or a time after it."""
    small_rates = r.random() < 0.5

    def bucket():
        if small_rates:
            return r.randint(1, 50), r.randint(0, 5), r.randint(1, 50)
        return spread(r, 60) + 1, spread(r, 50) + 1, spread(r, 60) + 1

    while True:
        s = tree(r, r.randint(1, 5), bucket, 0.9)
        t = 0
        for _ in range(6):
            t += r.randint(0, 3)
            b = r.randint(1, len(s.buckets))
            s.take(t, b, clip(s.payable(b, t) - r.choice([0, 0, 1])))
        b = r.randint(1, len(s.buckets))
        have, most = s.payable(b, t), min(END, s.capacity(b))
        goal = r.randint(have, most)
        last = s.wait(b, goal, 2**63)
        if last is None or last == s.now:
            continue
        s.ask(t, b, goal)
        for near in (-1, 1, 2):
            s.ask(t, b, clip(goal + near))
        for k in range(1, len(s.buckets) + 1):
            s.ask(t, k, r.randint(0, min(END, s.capacity(k))))
        s.take(last - 1, b, goal)
        s.take(last, b, goal)
        return s.text(END - last)


def rates(r):
    """Capacity and rate change again and again, across gaps in which the old rate counts."""
    bits = r.choice([5, 32, 64])

    def bucket():
        return spread(r, bits), spread(r, bits), max(1, spread(r, bits))

    s = tree(r, r.randint(1, 4), bucket)
    t = 0
    for _ in range(45):
        b = r.randint(1, len(s.buckets))
        c, p, d = s.rate[b]
        if r.random() < 0.6:
            s.take(t, b, r.choice([clip(s.payable(b, t)), r.randint(0, 1 + s.at(b, max(t, s.now)) // d)]))
        # Long enough for a part of the capacity, however slow or fast the rate is.
        t = clip(t + min(2**56, r.randint(0, 1 + c * d // (p + 1))))
        x = r.random()
        if x < 0.2:
            s.change(t, b, c, p, d)
        elif x < 0.45:
            s.change(t, b, c, r.choice([0, spread(r, bits)]), max(1, r.choice([d - 1, clip(d + 1), spread(r, bits)])))
        elif x < 0.6:
            s.change(t, b, r.choice([0, s.at(b, max(t, s.now)) // d, c // 2]), p, d)
        else:
            s.change(t, b, *bucket())
        if r.random() < 0.3:
            s.ask(t, b, r.randint(0, min(END, s.capacity(b) + 1)))
    return s.text()


def seams(r):
    """Numbers next to 2^32, 2^63 and 2^64."""
    values = [2**k + i for k in (31, 32, 33, 63) for i in (-1, 0, 1)]
    values += [END, END - 1, 2**64 - 2**32, 2**64 - 2**32 - 1, 2**64 - 2**32 + 1, 2**63 + 2**32 - 1, 1, 0]

    def bucket():
        return r.choice(values), r.choice(values), max(1, r.choice(values))

    s = tree(r, r.randint(1, 3), bucket, 0.8)
    t = 0
    for _ in range(50):
        t = clip(t + r.choice([0, 1, 2, 2**32 - 1, 2**32, 2**32 + 1, 2**31]))
        b = r.randint(1, len(s.buckets))
        x = r.random()
        if x < 0.45:
            s.take(t, b, r.choice([clip(s.payable(b, t)), r.choice(values), spread(r)]))
        elif x < 0.6:
            s.put(t, b, r.choice(values))
        elif x < 0.85:
            s.ask(t, b, r.choice(values))
        else:
            s.change(t, b, *bucket())
    return s.text()


def zeros(r):
    """Zero capacities, zero rates, zero amounts and time zero."""
    def bucket():
        return r.choice([0, 0, 1, 5]), r.choice([0, 0, 1, 3]), r.choice([1, 2, 5])

    s = tree(r, r.randint(1, 5), bucket)
    return mixed(r, s, 60, lambda: r.choice([0, 0, 0, 1, 4]), lambda b: r.choice([0, 0, 1, 2, 5]), bucket).text()


def idle(r):
    """Buckets that no command touches, or no commands at all."""
    n = r.randint(20, 60)
    s = tree(r, n, lambda: (spread(r), spread(r), max(1, spread(r))))
    if r.random() < 0.7:
        s.take(3, n, clip(s.payable(n, 3)))
        s.take(5, n // 2, clip(s.payable(n // 2, 5)))
        s.ask(5 + spread(r, 20), 1, 1)
    return s.text()


KINDS = [(small, 6), (drip, 3), (late, 3), (ladder, 3), (family, 2), (edges, 5), (crumbs, 3), (gaps, 6),
         (crowded, 4), (finale, 6), (rates, 5), (seams, 4), (zeros, 2), (idle, 2)]


def hidden(seed):
    r = random.Random(f'leaky-hierarchy hidden {seed}')
    cases = [['no-commands', '1 0\n0 7 1 2\n'],
             ['full-range', f'1 4\n0 {END} {END} {END}\nT 0 1 {END}\nW 0 1 {END}\nT {END} 1 {END}\nT 0 1 0\n']]
    for make, count in KINDS:
        cases += [[f'{make.__name__}-{i}', make(r)] for i in range(1, count + 1)]
    return cases


def perf(seed):
    r = random.Random(f'leaky-hierarchy perf {seed}')
    n, q = 20000, 200000
    step = END // (q + 1)

    def bucket():
        c = r.randint(2**52, 2**57)
        d = r.randint(2**40, 2**64 - 1)
        # A bucket fills up in 100 to 100000 steps.
        return c, clip(c * d // (step * int(100 * 1000 ** r.random()))), d

    up, depth, total, buckets = [0], [0], [0], []
    for k in range(1, n + 1):
        f = r.randint(max(0, k - 40), k - 1)
        while depth[f] >= 32:
            f = up[f]
        b = bucket()
        up.append(f)
        depth.append(depth[f] + 1)
        total.append(total[f] + b[0])
        buckets.append((f, *b))
    lines = [f'{n} {q}'] + [' '.join(map(str, b)) for b in buckets]
    t = 0
    for i in range(q):
        if r.random() < 0.5:
            t += r.randint(1, step)
        at = max(0, t - r.randint(0, step)) if r.random() < 0.05 else t
        b = r.randint(1, n)
        x = r.random()
        if i % 32 == 0:
            lines.append(f'W {at} {b} {total[b] - r.randint(0, total[b] // 3)}')
        elif x < 0.75:
            lines.append(f'T {at} {b} {r.randint(1, total[b])}')
        elif x < 0.93:
            lines.append(f'P {at} {b} {r.randint(1, total[b] // 2)}')
        else:
            _, p, d = bucket()
            lines.append(f'S {at} {b} {buckets[b - 1][1]} {p} {d}')
    return '\n'.join(lines) + '\n'


def main():
    mode = sys.argv[1]
    if mode == 'public':
        print(json.dumps(PUBLIC))
    elif mode == 'hidden':
        print(json.dumps(hidden(int(sys.argv[2]))))
    elif mode == 'perf':
        sys.stdout.write(perf(int(sys.argv[2])))
    else:
        raise SystemExit('usage: gen.py public | hidden SEED | perf SEED')


if __name__ == '__main__':
    main()
