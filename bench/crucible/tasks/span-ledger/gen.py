#!/usr/bin/env python3
"""Case generator for span-ledger.

gen.py hidden SEED   JSON list of [name, input]
gen.py perf SEED     one large input
gen.py public        JSON list with the examples of the spec
"""
import json
import random
import sys
from bisect import bisect_left, bisect_right

TOP = 2**64 - 1
HALF = 2**63
MAX_RUNS = 20000
MAX_OWNER = 65535

EXAMPLES = [
    ['example-1', '8\np 10 19 7\np 20 24 7\nr\np 15 16 3\ne 0 12\nr\no 12\nt 7\n'],
    ['example-2', '6\np 18446744073709551000 18446744073709551615 2\np 50 18446744073709551000 1\np 60 40 2\n'
                  'o 18446744073709551615\nt 1\nt 2\n'],
]


class Script:
    """A list of operations. It follows the ledger, to know the edges of the runs and to respect the run limit."""

    def __init__(self, r):
        self.r = r
        self.ops = []
        self.starts = [0]     # a segment reaches from its start to the start of the next one
        self.owners = [None]
        self.runs = 0
        self.used = set()

    def put(self, first, last, owner):
        """Adds one paint, or an erase if the owner is None."""
        if owner is None:
            self.ops.append(f'e {first} {last}')
        else:
            self.ops.append(f'p {first} {last} {owner}')
            self.used.add(owner)
        if first > last:
            return
        starts, owners = self.starts, self.owners
        i, j = bisect_left(starts, first), bisect_right(starts, last)
        behind = owners[j - 1]
        new = []
        if i == 0 or owners[i - 1] != owner:
            new.append((first, owner))
        if last < TOP:
            if j < len(starts) and starts[j] == last + 1:
                if owners[j] == owner:
                    j += 1
            elif behind != owner:
                new.append((last + 1, behind))
        self.runs -= (j - i) - owners[i:j].count(None)
        self.runs += sum(o is not None for _, o in new)
        starts[i:j] = [s for s, _ in new]
        owners[i:j] = [o for _, o in new]
        assert self.runs <= MAX_RUNS

    def owner_of(self, x):
        self.ops.append(f'o {x}')

    def total(self, owner):
        self.ops.append(f't {owner}')

    def count(self):
        self.ops.append('r')

    def edge(self):
        """A position at, or right next to, a place where the owner changes."""
        x = self.r.choice(self.starts) + self.r.choice([-1, -1, 0, 0, 1])
        return min(max(x, 0), TOP)

    def ask(self, owners):
        k = self.r.random()
        if k < 0.4:
            self.owner_of(self.edge())
        elif k < 0.75:
            self.total(self.r.choice(owners))
        else:
            self.count()

    def audit(self, limit=40):
        """Asks for the runs, for the totals, and on both sides of the edges."""
        self.count()
        used = sorted(self.used)
        for owner in used if len(used) <= limit else self.r.sample(used, limit):
            self.total(owner)
        edges = self.starts if len(self.starts) <= limit else sorted(self.r.sample(self.starts, limit))
        for x in edges:
            if x:
                self.owner_of(x - 1)
            self.owner_of(x)
        self.owner_of(TOP)

    def text(self):
        return '\n'.join([str(len(self.ops))] + self.ops) + '\n'


def mix(s, count, point, owners, erase=0.2, ask=0.3, empty=0.03):
    """Random operations. point draws a position, and the two ends of a span are put in order."""
    r = s.r
    while count > 0:
        count -= 1
        if r.random() < ask:
            s.ask(owners)
            continue
        a, b = point(), point()
        if a > b:
            a, b = b, a
        if r.random() < empty and a < b:
            a, b = b, a
        s.put(a, b, None if r.random() < erase else r.choice(owners))


def hidden(r):
    cases = []

    def script():
        return Script(r)

    def add(name, s):
        cases.append([name, s.text()])

    def some_owners(count):
        return r.sample(range(MAX_OWNER + 1), count)

    # Few positions and few owners, so that spans overlap, touch and repeat all the time.
    for k in range(6):
        s, size = script(), r.choice([6, 12, 25, 40])
        mix(s, 80, lambda: r.randint(0, size), list(range(r.randint(1, 4))), r.choice([0.1, 0.25]))
        s.audit()
        add(f'low-{k}', s)
    for k in range(5):
        s, size = script(), r.choice([6, 12, 25, 40])
        mix(s, 80, lambda: TOP - r.randint(0, size), [0, MAX_OWNER] + some_owners(r.randint(0, 2)), 0.2)
        s.audit()
        add(f'high-{k}', s)
    for k in range(2):
        s = script()
        mix(s, 80, lambda: HALF + r.randint(-12, 12), some_owners(3), 0.2)
        s.audit()
        add(f'middle-{k}', s)

    # Positions around the powers of two and at both ends, with huge spans between them.
    marks = [0, 1, 2, 2**31, 2**32 - 1, 2**32, 2**53, 2**53 + 1, HALF - 1, HALF, HALF + 1, TOP - 2, TOP - 1, TOP]
    for k in range(5):
        s = script()
        mix(s, 100, lambda: r.choice(marks), [0, 1] + some_owners(r.randint(1, 3)), 0.15)
        s.audit()
        add(f'marks-{k}', s)
    for k in range(3):
        s, near = script(), r.sample(marks, 5) + [r.randint(0, TOP) for _ in range(4)]
        mix(s, 150, lambda: min(max(r.choice(near) + r.randint(-2, 2), 0), TOP), some_owners(4), 0.2)
        s.audit()
        add(f'near-{k}', s)
    for k in range(3):
        s = script()
        mix(s, 400, lambda: r.randint(0, TOP), some_owners(r.choice([2, 5, 20])), 0.2, 0.4)
        s.audit()
        add(f'wide-{k}', s)

    # One owner has every position, reached in one step or in several.
    s, w = script(), r.randint(1, MAX_OWNER)
    s.put(0, TOP, w)
    s.audit()
    s.put(0, TOP, w)
    s.audit()
    s.put(0, TOP, None)
    s.audit()
    s.put(0, TOP, 0)
    s.audit()
    s.put(TOP, TOP, w)
    s.audit()
    add('everything', s)
    s, w = script(), r.randint(0, MAX_OWNER)
    for low, high in ((HALF, TOP), (0, HALF - 1)):
        s.put(low, high, w)
        s.audit()
    x = r.randint(1, TOP - 1)
    s.put(x, x, None)
    s.audit()
    s.put(x, x, w)
    s.audit()
    add('two-halves', s)
    for k in range(2):
        s, w = script(), r.randint(0, MAX_OWNER)
        ends = [-1] + sorted(r.randint(1, TOP - 1) for _ in range(r.randint(4, 12))) + [TOP]
        parts = [(low + 1, high) for low, high in zip(ends, ends[1:])]
        r.shuffle(parts)
        for low, high in parts:
            s.put(low, high, w)
            s.count()
            s.total(w)
        s.audit()
        other = (w + 1 + k) % (MAX_OWNER + 1)
        r.shuffle(parts)
        for low, high in parts:
            s.put(low, high, other)
            s.count()
            s.total(w)
            s.total(other)
        add(f'filled-{k}', s)

    # The first and the last position alone.
    s, (v, w) = script(), some_owners(2)
    s.put(TOP, TOP, v)
    s.put(0, 0, v)
    s.audit()
    s.put(1, TOP - 1, w)
    s.audit()
    s.put(TOP - 1, TOP, w)
    s.put(0, 1, v)
    s.audit()
    s.put(TOP, TOP, None)
    s.put(0, 0, None)
    s.audit()
    add('both-ends', s)

    # Spans that touch, painted in different orders and with one or several owners.
    for name, order in (('up', lambda i: i), ('down', lambda i: -i), ('odd-first', lambda i: (i % 2 == 0, i)),
                        ('mixed', lambda i: r.random())):
        s, n, (v, w) = script(), r.randint(8, 14), some_owners(2)
        sizes = [r.randint(1, 9) for _ in range(n)]
        x = r.choice([0, r.randint(1, TOP - 1000), TOP + 1 - sum(sizes)])
        lows = [x + sum(sizes[:i]) for i in range(n)]
        for i in sorted(range(n), key=order):
            s.put(lows[i], lows[i] + sizes[i] - 1, w)
            s.count()
            s.total(w)
        for i in sorted(range(n), key=order):
            s.put(lows[i], lows[i] + sizes[i] - 1, v if i % 3 else None)
            s.ask([v, w])
            s.count()
        s.audit()
        add(f'touch-{name}', s)

    # A gap between two runs is closed, or closed except for one position on one side.
    for k in range(3):
        s, owners, x = script(), some_owners(2), r.randint(0, 2**40)
        for _ in range(12):
            gap, w = r.randint(1, 5), r.choice(owners)
            s.put(x, x + 9, w)
            s.put(x + 10 + gap, x + 19 + gap, w)
            s.count()
            low, high = r.choice([(0, 0), (0, 0), (1, 0), (0, 1), (-1, -1), (-9, -9), (-10, -10)])
            s.put(x + 10 + low, x + 9 + gap - high, r.choice([w, w, w, owners[0], None]))
            s.count()
            s.total(w)
            x += 20 + gap + r.choice([0, 0, 1, 3])
        s.audit()
        add(f'gaps-{k}', s)

    # A span goes on top of many runs, or exactly on one, or inside one.
    for k in range(3):
        s, owners = script(), some_owners(5)
        for _ in range(4):
            x = r.randint(0, 2**63)
            edges = [x]
            for _ in range(r.randint(10, 25)):
                edges.append(edges[-1] + r.choice([1, 1, 2, 5, 1000, 2**50]))
            for low, high in zip(edges, edges[1:]):
                s.put(low, high - 1, r.choice(owners + [None]))
            for _ in range(8):
                i = r.randrange(len(edges) - 1)
                j = min(i + r.choice([1, 1, 2, 5, 12]), len(edges) - 1)
                s.put(edges[i] - r.choice([0, 0, 1]), edges[j] - r.choice([0, 1, 1, 1, 2]),
                      r.choice(owners + [None]))
                s.count()
                for w in owners:
                    s.total(w)
        s.audit()
        add(f'cover-{k}', s)
    for k in range(2):
        s, (v, w), x = script(), some_owners(2), r.randint(0, HALF)
        s.put(x, x + 100, w)
        for _ in range(20):
            a = x + r.randint(0, 100)
            b = min(a + r.choice([0, 0, 1, 7, 30]), x + 100)
            s.put(a, b, r.choice([v, w, w, None]))
            s.count()
            s.total(w)
            s.total(v)
        s.audit()
        add(f'inside-{k}', s)

    # Empty spans, mostly right behind their own start.
    for k in range(3):
        s, owners = script(), some_owners(3)
        for _ in range(40):
            a = r.choice([1, 5, 20, HALF, TOP - 9, TOP - 1, TOP, r.randint(1, TOP)])
            if r.random() < 0.4:
                s.put(a, min(a + r.randint(0, 9), TOP), r.choice(owners))
            else:
                b = r.choice([a - 1, a - 1, 0, r.randint(0, a - 1)])
                s.put(a, b, r.choice(owners + [None]))
            s.ask(owners)
        s.audit()
        add(f'empty-spans-{k}', s)

    # Questions about an empty ledger, and inputs that ask nothing.
    s = script()
    s.count()
    for w in (0, 1, MAX_OWNER):
        s.total(w)
    for x in (0, 1, HALF, TOP):
        s.owner_of(x)
    s.put(0, TOP, None)
    s.count()
    s.total(0)
    add('nobody', s)
    add('no-operations', script())
    s = script()
    s.put(0, 5, 0)
    s.put(3, TOP, None)
    add('no-questions', s)

    # Exactly the largest number of runs: with a gap around each of them, and without any gap.
    s, owners = script(), some_owners(50)
    places = [2 * i + 1 for i in range(MAX_RUNS)]
    r.shuffle(places)
    for x in places:
        s.put(x, x, r.choice(owners))
    s.audit()
    s.put(r.randint(100, 2000), r.randint(30000, 39000), owners[0])
    s.audit()
    add('most-runs-apart', s)
    s, owners = script(), some_owners(50)
    s.put(0, TOP, owners[0])
    places = [TOP - 2 * i for i in range(MAX_RUNS // 2)]
    r.shuffle(places)
    for x in places:
        s.put(x, x, r.choice(owners[1:]))
    s.audit()
    s.put(0, TOP - 1, None)
    s.audit()
    add('most-runs-touching', s)
    return cases


def perf(r, count=200000):
    """Many short spans keep the ledger close to the run limit. Sometimes a long span removes a part of it."""
    s = Script(r)
    owners = r.sample(range(MAX_OWNER + 1), 3000)
    width = TOP // (2 * MAX_RUNS)  # about the mean distance between two edges when the ledger is full
    while len(s.ops) < count - 60:
        k = r.random()
        if k < 0.10:
            s.owner_of(s.edge() if k < 0.05 else r.randint(0, TOP))
        elif k < 0.17:
            s.total(r.choice(owners))
        elif k < 0.20:
            s.count()
        else:
            first = r.randint(0, TOP)
            i = bisect_right(s.starts, first) - 1
            if s.runs > MAX_RUNS - 2 or r.random() < 0.0002:  # at least four whole segments, so no run is added
                i = min(i, len(s.starts) - 10)
                first = s.starts[i]
                j = i + (r.randint(4, 40) if s.runs > MAX_RUNS - 2 else r.randint(200, 6000))
                last = s.starts[j] - 1 if j < len(s.starts) else TOP
            else:
                if r.random() < 0.3:
                    first = s.starts[i]
                last = min(first + int(r.expovariate(1.0) * width * r.choice([0.05, 0.5, 1.5])), TOP)
            near = s.owners[i - 1] if i else None
            if r.random() < 0.2:
                owner = None
            elif near is not None and r.random() < 0.25:
                owner = near
            else:
                owner = r.choice(owners)
            s.put(first, last, owner)
    s.count()
    for w in r.sample(owners, 40):
        s.total(w)
    s.put(0, TOP, owners[0])
    s.total(owners[0])
    s.total(owners[1])
    s.count()
    return s.text()


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else ''
    if mode == 'public':
        print(json.dumps(EXAMPLES))
    elif mode == 'hidden' and len(sys.argv) == 3:
        print(json.dumps(hidden(random.Random(int(sys.argv[2])))))
    elif mode == 'perf' and len(sys.argv) == 3:
        sys.stdout.write(perf(random.Random(int(sys.argv[2]))))
    else:
        raise SystemExit(__doc__)


if __name__ == '__main__':
    main()
