#!/usr/bin/env python3
"""Case generator for quarantine-shelf.

gen.py hidden SEED   JSON list of [name, input]
gen.py perf SEED     one large input
gen.py public        JSON list with the examples of the spec
"""
import json
import random
import sys

TOP = 2**64 - 1
HALF = 2**63

EXAMPLES = [
    ['example-1', '60 2 1 99 5\na 0 10 1\na 1 20 16\na 1 5 1\nf 0\nf 0\n'],
    ['example-2', '32 2 5 8 6\na 0 8 1\na 1 16 16\nf 1\nf 0\na 1 25 1\na 1 24 8\n'],
]


def show(space, slots, max_blocks, max_bytes, ops):
    head = f'{space} {slots} {max_blocks} {max_bytes} {len(ops)}'
    lines = [head] + [' '.join(map(str, op)) for op in ops]
    return '\n'.join(lines) + '\n'


class Mix:
    """Random operations. It remembers which slots should hold a block, without knowing about failures."""

    def __init__(self, r, slots):
        self.r = r
        self.empty = list(range(slots))
        self.live = []
        self.slots = slots
        self.ops = []

    def pick(self, pool):
        i = self.r.randrange(len(pool))
        pool[i], pool[-1] = pool[-1], pool[i]
        return pool.pop()

    def allocate(self, size, align):
        if self.empty:
            slot = self.pick(self.empty)
            self.live.append(slot)
            self.ops.append(('a', slot, size, align))
        else:
            self.free()

    def free(self):
        if self.live:
            slot = self.pick(self.live)
            self.empty.append(slot)
            self.ops.append(('f', slot))

    def run(self, count, size, align, grow=0.55, odd=0.04):
        """Adds count operations. size and align are functions that draw a value."""
        while count > 0:
            count -= 1
            if self.r.random() < odd:  # any slot, so this can be busy or empty
                slot = self.r.randrange(self.slots)
                op = ('f', slot) if self.r.random() < 0.5 else ('a', slot, size(), align())
                self.ops.append(op)
            elif not self.live or self.r.random() < grow:
                self.allocate(size(), align())
            else:
                self.free()
        return self.ops


def hidden(r):
    cases = []

    def add(name, space, slots, max_blocks, max_bytes, ops):
        cases.append([name, show(space, slots, max_blocks, max_bytes, ops)])

    def powers(*exponents):
        return lambda: 1 << r.choice(exponents)

    def between(low, high):
        return lambda: r.randint(low, high)

    def one_of(*values):
        return lambda: r.choice(values)

    # Small regions with every kind of event.
    for k in range(6):
        slots = r.randint(3, 8)
        ops = Mix(r, slots).run(60, between(1, 9), powers(0, 0, 1, 2, 3))
        add(f'small-{k}', r.randint(24, 60), slots, r.randint(0, 4), r.randint(0, 25), ops)
    for k in range(5):
        slots = r.randint(6, 20)
        ops = Mix(r, slots).run(200, between(1, 40), powers(0, 1, 3, 4, 5), 0.6)
        add(f'medium-{k}', r.randint(150, 500), slots, r.randint(1, 8), r.randint(20, 150), ops)

    # Equal and round sizes, so that totals meet the byte limit exactly and ranges touch.
    for k in range(5):
        slots = r.randint(4, 10)
        ops = Mix(r, slots).run(100, one_of(8, 16, 16, 24, 32), powers(0, 3, 4, 5), 0.6)
        add(f'round-{k}', r.choice([128, 192, 256]), slots, r.randint(2, 6), 8 * r.randint(2, 9), ops)
    ops = Mix(r, 12).run(300, one_of(1), powers(0), 0.55)
    add('single-bytes', 9, 12, 3, 3, ops)

    # One of the two quarantine limits decides alone, or nothing can stay in quarantine.
    ops = Mix(r, 12).run(200, between(1, 30), powers(0, 2, 4))
    add('count-limit-only', 300, 12, 3, TOP, ops)
    ops = Mix(r, 12).run(200, between(1, 30), powers(0, 2, 4))
    add('byte-limit-only', 300, 12, 2000, 60, ops)
    ops = Mix(r, 12).run(200, between(1, 30), powers(0, 2, 4))
    add('no-blocks-held', 200, 12, 0, 1000, ops)
    ops = Mix(r, 12).run(200, between(1, 30), powers(0, 2, 4))
    add('no-bytes-held', 200, 12, 50, 0, ops)
    ops = Mix(r, 30).run(200, between(1, 30), powers(0, 2, 4), 0.5)
    add('never-released', 1500, 30, 2000, TOP, ops)

    # A big block pushes many small ones out, and sometimes itself as well.
    for k in range(3):
        ops, limit = [], r.randint(30, 60)
        for _ in range(6):
            small = r.sample(range(10), r.randint(4, 9))
            ops += [('a', s, r.randint(1, 6), 1) for s in small]
            ops.append(('a', 10, limit + r.choice([-9, -3, -1, 0, 1, 5]), r.choice([1, 4])))
            r.shuffle(small)
            ops += [('f', s) for s in small]
            ops += [('f', 10), ('a', 11, r.randint(1, 20), 1), ('f', 11)]
        add(f'pushed-out-{k}', r.randint(160, 260), 12, r.randint(6, 12), limit, ops)

    # The same few slots are used again while their old blocks are still in quarantine.
    for k in range(3):
        ops, slots = [], r.randint(1, 3)
        for i in range(60):
            s = i % slots
            ops += [('f', s), ('a', s, r.randint(1, 12), r.choice([1, 1, 2, 4]))]
        add(f'slot-reuse-{k}', r.randint(60, 120), slots, r.randint(2, 6), r.randint(20, 50), ops)

    # A row of blocks is freed in a chosen order, which joins ranges below, above and on both sides.
    for name, order in (('up', lambda i: i), ('down', lambda i: -i), ('odd-first', lambda i: (i % 2 == 0, i)),
                        ('mixed', lambda i: r.random())):
        n = r.randint(8, 14)
        sizes = [r.randint(1, 9) for _ in range(n)]
        ops = [('a', i, sizes[i], 1) for i in range(n)]
        for i in sorted(range(n), key=order):
            ops += [('f', i), ('a', n, sizes[i] + r.randint(0, 4), 1), ('f', n)]
        ops.append(('a', n, sum(sizes), 1))
        add(f'join-{name}', sum(sizes) + r.choice([0, 0, 3]), n + 1, r.choice([0, 0, 1]), TOP, ops)

    # Blocks that fit exactly, or miss by one, behind an alignment gap.
    for k in range(3):
        ops, align, slot = [], 1 << r.randint(3, 6), 0
        space = align * 12 + r.randrange(align)
        for i in range(5):
            size = align + r.randint(1, align - 1)
            ops += [('a', slot, size, r.choice([1, align])), ('a', slot + 1, align, align)]
            slot += 2
        for i in range(0, slot, 2):
            ops += [('f', i), ('a', slot, align + r.choice([0, 1]), align), ('a', slot + 1, 2 * align, 2 * align),
                    ('a', slot + 2, r.randint(1, 3), 1)]
            slot += 3
        add(f'gap-{k}', space, slot, 0, 0, ops)

    # The top of the address space.
    for k in range(4):
        space = TOP - r.choice([0, 0, 1, r.randrange(50)])
        ops = [('a', 0, HALF + r.randint(1, 99), 1), ('a', 1, r.choice([1, 77]), HALF),
               ('a', 2, TOP - r.randrange(9), 1), ('a', 3, r.randint(1, 1 << 20), 1 << 62),
               ('a', 4, r.randint(1, 1 << 60), 1 << r.choice([40, 61])), ('a', 5, HALF, 1), ('f', 0),
               ('a', 6, HALF, HALF), ('a', 7, HALF, r.choice([1, HALF])), ('a', 5, (1 << 62) - r.randrange(2), 1),
               ('f', 4), ('a', 0, TOP - (1 << r.randint(1, 60)), 2), ('f', 3), ('f', 6), ('f', 7)]
        add(f'top-{k}', space, 8, r.choice([0, 1, 2]), r.choice([0, HALF, TOP]), ops)
    for k in range(4):
        def size():
            return r.choice([1, 2, 1 << 61, HALF - 1, HALF, HALF + 1, TOP, TOP - r.randrange(5),
                             r.randrange(1, 1 << 62), r.randrange(1, 1 << 60)])
        ops = Mix(r, 9).run(80, size, powers(0, 1, 12, 60, 61, 62, 63), 0.6)
        add(f'huge-{k}', TOP - r.choice([0, 1, r.randrange(1 << 20)]), 9, r.randint(0, 4),
            r.choice([HALF, HALF - 1, TOP, 1 << 62]), ops)
    ops = [('a', 0, TOP, HALF), ('a', 1, 1, 1), ('f', 0), ('a', 1, 1, 1), ('a', 0, TOP, 1), ('f', 1), ('a', 0, TOP, 1),
           ('a', 1, TOP - 1, 1), ('f', 0), ('f', 1), ('a', 0, TOP, 1)]
    add('whole-space', TOP, 2, 1, TOP - 1, ops)
    add('huge-sizes-small-region', r.randint(20, 90), 6, 2, 20,
        Mix(r, 6).run(60, one_of(3, 7, 10, TOP, TOP - 3, TOP - 9, TOP - 20, HALF), powers(0, 1, 3, 63), 0.6))

    # Empty things.
    add('no-space', 0, 2, 1, 5, [('a', 0, 1, 1), ('f', 0), ('a', 1, TOP, HALF), ('a', 0, TOP, 1)])
    add('no-operations', r.randint(1, 99), 1, 0, 0, [])
    add('nothing', 0, 1, 0, 0, [])
    add('one-byte', 1, 2, 1, 0, [('a', 0, 1, HALF), ('a', 1, 1, 1), ('a', 0, 1, 1), ('f', 0), ('f', 0), ('a', 1, 1, 2)])

    # Longer runs.
    ops = Mix(r, 200).run(3000, lambda: int(2 ** r.uniform(0, 9)), powers(0, 3, 4, 6), 0.6)
    add('long-tight', r.randint(9000, 12000), 200, 40, 3000, ops)
    ops = Mix(r, 2000).run(6000, lambda: int(2 ** r.uniform(3, 16)), powers(0, 3, 4, 4, 6, 12), 0.7)
    add('long-wide', r.randint(1 << 24, 1 << 40), 2000, 2000, 1 << 22, ops)
    return cases


def perf(r):
    slots, count = 2000, 300000
    empty, live = list(range(slots)), []
    r.shuffle(empty)
    ops = []

    def pick(pool):
        i = r.randrange(len(pool))
        pool[i], pool[-1] = pool[-1], pool[i]
        return pool.pop()

    for i in range(count):
        if i % 20000 == 0:  # the number of live blocks changes from phase to phase
            target = r.choice([slots, slots * 9 // 10, slots * 3 // 4])
        kind = r.random()
        if kind < 0.004:
            ops.append(('f', r.choice(empty or live)))
        elif not live or empty and kind < (0.75 if len(live) < target else 0.3):
            slot = pick(empty)
            live.append(slot)
            kind = r.random()
            exponent = r.uniform(3, 10) if kind < 0.6 else r.uniform(10, 16) if kind < 0.95 else r.uniform(16, 22)
            align = r.choice([1, 8, 8, 16, 16, 16, 64, 256, 4096]) if r.random() < 0.97 else 1 << r.randrange(12, 21)
            ops.append(('a', slot, int(2 ** exponent), align))
        else:
            slot = pick(live)
            empty.append(slot)
            ops.append(('f', slot))
    return show(r.randint(110, 130) * 10**6, slots, r.randint(500, 700), r.randint(10, 13) * 10**6, ops)


def main():
    mode = sys.argv[1]
    if mode == 'public':
        json.dump(EXAMPLES, sys.stdout)
    elif mode == 'hidden':
        json.dump(hidden(random.Random('hidden ' + sys.argv[2])), sys.stdout)
    elif mode == 'perf':
        sys.stdout.write(perf(random.Random('perf ' + sys.argv[2])))
    else:
        sys.exit('usage: gen.py hidden SEED | perf SEED | public')


if __name__ == '__main__':
    main()
