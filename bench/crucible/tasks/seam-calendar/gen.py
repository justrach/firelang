#!/usr/bin/env python3
"""Inputs for seam-calendar: gen.py hidden SEED | gen.py perf SEED | gen.py public"""
import json
import random
import sys

MAX = 2**64 - 1
SLOTS = 1 << 20

PUBLIC = [
    ['public-window', '10 7 6\nR 0 100 4\nR 12 17 3\nF 8 2\nA 5\nR 0 100 6\nF 11 4\n'],
    ['public-top', '4 18446744073709551600 5\nR 18446744073709551602 18446744073709551615 2\n'
                   'F 18446744073709551603 2\nA 12\nA 11\nR 0 18446744073709551615 4\n'],
]


class Script:
    """Writes operations and follows their effect in a plain window (index 0 is slot B)."""

    def __init__(self, r, C, B):
        self.r, self.C, self.B = r, C, B
        self.first = f'{C} {B}'
        self.window = bytearray(C)
        self.live = []                        # (start, length) of earlier successful reservations
        self.ops = []

    def reserve(self, a, b, L):
        a, b, L = (min(max(v, 0), MAX) for v in (a, b, L))
        self.ops.append(f'R {a} {b} {L}')
        lo, hi = max(a - self.B, 0), min(b - self.B, self.C)
        if 0 < L <= hi - lo:
            at = self.window.find(bytes(L), lo, hi)
            if at >= 0:
                self.window[at:at + L] = b'\1' * L
                self.live.append((self.B + at, L))

    def free(self, s, L):
        s, L = (min(max(v, 0), MAX) for v in (s, L))
        self.ops.append(f'F {s} {L}')
        lo, hi = s - self.B, s - self.B + L
        if L and lo >= 0 and hi <= self.C and 0 not in self.window[lo:hi]:
            self.window[lo:hi] = bytes(L)

    def advance(self, d):
        d = min(max(d, 0), MAX)
        self.ops.append(f'A {d}')
        if self.B + d + self.C <= MAX:
            self.B += d
            self.window = self.window[d:] + bytes(min(d, self.C))
            self.live = [x for x in self.live if x[0] + x[1] > self.B]

    def length(self):
        r, C = self.r, self.C
        return r.choice([1, 2, r.randint(1, 9), 63, 64, 65, r.randint(1, C), r.randint(1, C), r.randint(1, C // 4 + 1),
                         r.randint(1, C // 8 + 1), C - 1, C, C + 1])

    def random_reserve(self):
        r, C, B = self.r, self.C, self.B
        a, b = B, B + C
        kind = r.randrange(8)
        if kind == 0:
            a, b = 0, MAX
        elif kind == 1:
            a = B - r.randint(0, C)
        elif kind == 2:
            b = B + C + r.randint(0, C)
        elif kind == 3:
            a, b = B + r.randrange(C), B + r.randrange(C + 1)
        elif kind == 4:
            a = B + r.randrange(C)
            b = a + self.length()
        elif kind == 5:
            a = B + r.randrange(C)
        self.reserve(a, b, self.length())

    def random_free(self):
        r, C, B = self.r, self.C, self.B
        if self.live and r.random() < 0.8:
            s, L = r.choice(self.live)
            kind = r.randrange(6)
            if kind == 0:
                L += r.choice([-1, 1])
            elif kind == 1:
                s += r.choice([-1, 1])
            elif kind == 2:
                skip = r.randrange(L)
                s, L = s + skip, r.randint(1, L - skip)
            elif s < B and r.random() < 0.5:
                s, L = B, s + L - B
            self.free(s, L)
        else:
            self.free(B + r.randrange(C), r.choice([1, 2, r.randint(1, C)]))

    def random_advance(self):
        r, C = self.r, self.C
        self.advance(r.choice([0, 1, 2, r.randint(0, C // 4), r.randint(0, C // 4), r.randint(0, C // 2),
                               63, 64, 65, r.randint(0, C), C - 1, C, C + 1, r.randint(C, 5 * C), C * r.randint(2, 9)]))

    def extreme(self):
        """An operation with values at the edge of the 64-bit range or of the window."""
        r, C, B = self.r, self.C, self.B
        kind = r.randrange(10)
        if kind == 0:
            self.reserve(r.choice([0, B, B + 1]), MAX, r.choice([MAX, MAX - 1, 2**63, MAX - B, MAX - B + 1, MAX - B + 2]))
        elif kind == 1:
            self.reserve(r.choice([MAX, MAX - 1, B + C]), r.choice([MAX, B + C]), r.choice([1, 2, MAX]))
        elif kind == 2:
            self.reserve(B + r.randrange(C), r.choice([0, B, B + 1]), r.choice([1, 2, 64]))
        elif kind == 3:
            self.reserve(B, B + C, 0)
        elif kind == 4:
            s = B + r.randrange(C)
            self.free(s, MAX + 1 - s + r.choice([0, 0, 1, B, B + C, s - 1]))
        elif kind == 5:
            self.free(r.choice([B, B + C - 1, B + C, MAX]), r.choice([0, 1, 2, MAX, MAX - 1]))
        elif kind == 6:
            self.advance(r.choice([MAX, MAX - 1, 2**63 + r.randrange(2**63)]))
        elif kind == 7:
            self.advance(MAX + 1 - B + r.choice([0, 1, -C, -C + 1, -1]))
        elif kind == 8:
            self.free(B + C - 1, r.choice([1, 2]))
        else:
            self.advance(MAX - C - B + r.choice([1, 2, C]))

    def mix(self, n, extremes=0.06):
        for _ in range(n):
            x = self.r.random()
            if x < extremes:
                self.extreme()
            elif x < 0.58:
                self.random_reserve()
            elif x < 0.86:
                self.random_free()
            else:
                self.random_advance()
        return self

    def fill_and_punch(self, holes):
        """Makes the window busy, frees separate holes and asks for lengths near the hole sizes."""
        r, C = self.r, self.C
        self.advance(C)
        self.reserve(self.B, self.B + C, C)
        cuts = sorted(r.sample(range(C + 1), min(2 * holes, (C + 1) // 2 * 2)))
        sizes = [y - x for x, y in zip(cuts[::2], cuts[1::2])]
        for x, y in r.sample(list(zip(cuts[::2], cuts[1::2])), len(sizes)):
            self.free(self.B + x, y - x)
        for L in r.sample(sizes, len(sizes)):
            self.reserve(0, MAX, L + r.choice([0, 0, 0, 1]))
        self.advance(0)
        return self

    def across_the_ring(self, rounds):
        """Long free runs and frees placed around slot numbers that are multiples of C."""
        r, C = self.r, self.C
        for _ in range(rounds):
            turn = (self.B // C + 1) * C      # the multiple of C inside (B, B + C]
            left, right = turn - self.B, self.B + C - turn
            self.reserve(self.B, self.B + C, C)
            x, y = r.randint(1, left), r.randint(0, right)
            self.free(turn - x, x + y)
            self.reserve(self.B, self.B + C, x + y + 1)
            self.reserve(turn - x, turn + y, x + y)
            self.free(turn - x, x)
            self.reserve(0, MAX, r.randint(1, x))
            self.advance(r.choice([r.randint(1, C), left, left + 1, C, C + r.randint(1, C)]))
        return self

    def text(self):
        return ''.join(line + '\n' for line in [f'{self.first} {len(self.ops)}'] + self.ops)


def hidden(seed):
    r = random.Random(f'seam-calendar hidden {seed}')
    cases = []

    def add(name, script):
        cases.append([f'{len(cases):02d}-{name}', script.text()])

    def start(C):
        return r.choice([r.randrange(4 * C), r.randrange(2**40), r.randrange(2**63)])

    add('no-operations', Script(r, r.randint(1, SLOTS), r.randrange(2**63)))
    for C in [1, 1, 2, 3, r.randint(4, 8), r.randint(4, 12), r.randint(9, 20)]:
        add('tiny', Script(r, C, start(C)).mix(60))
    for C in [31, 63, 64, 65, 127, 128, 129, 192, 256]:
        add('round', Script(r, C, start(C)).mix(90))
    for _ in range(7):
        C = r.randint(70, 700)
        add('random', Script(r, C, start(C)).mix(220))
    for C in [r.randint(5, 30), 64, r.randint(65, 127), 128, r.randint(130, 500), r.randint(130, 500)]:
        add('around', Script(r, C, start(C)).across_the_ring(12))
    for C in [r.randint(10, 60), r.randint(65, 190), 256, r.randint(300, 900)]:
        script = Script(r, C, start(C))
        for holes in (2, 6, 20):
            script.fill_and_punch(holes)
        add('holes', script)
    for C in [1, 8, 64, 100, r.randint(65, 300), r.randint(65, 300)]:
        script = Script(r, C, MAX - C - r.randint(1, 3 * C)).mix(25, 0.4)
        script.advance(MAX - C - script.B + 1)
        script.advance(MAX - C - script.B)
        add('top', script.mix(25, 0.4))
    for C in [r.randint(1, 64), r.randint(65, 300)]:
        add('zero', Script(r, C, 0).mix(60, 0.2))
    for C in [r.randint(1, 64), r.randint(65, 300)]:
        add('middle', Script(r, C, 2**63 - r.randint(0, C)).mix(60, 0.2))
    for C in [r.randint(5000, 9000), r.randint(9000, 20000), 16384, r.randint(20000, 70000)]:
        add('large', Script(r, C, start(C)).mix(150))
    for C in [r.randint(9000, 20000), r.randint(20000, 70000)]:
        add('large-holes', Script(r, C, start(C)).across_the_ring(6).fill_and_punch(12))
    add('widest', Script(r, SLOTS, start(SLOTS)).mix(50))
    add('widest', Script(r, SLOTS - 1, start(SLOTS)).across_the_ring(4).fill_and_punch(8))
    return cases


def perf(seed):
    r = random.Random(f'seam-calendar perf {seed}')
    C = SLOTS - 1 - r.randrange(63)
    B = r.randrange(2**62, 2**63)
    first = f'{C} {B}'
    ops = [f'R {B} {B + C} {C // 64}' for _ in range(64)]
    while len(ops) < 100000:
        x = r.random()
        if x < 0.05:
            d = r.randint(0, 600)
            B += d
            ops.append(f'A {d}')
        elif x < 0.30:
            L = r.randint(1, 6) if r.random() < 0.7 else r.randint(40, 400)
            ops.append(f'F {B + r.randrange(C)} {L}')
        else:
            y = r.random()
            L = r.randint(1, 64) if y < 0.1 else r.randint(65, 700) if y < 0.4 else r.randint(500, 5000)
            a, b = B, B + C
            z = r.random()
            if z < 0.2:
                a = B + r.randrange(C // 2)
            elif z < 0.3:
                b = B + C - r.randrange(C // 2)
            elif z < 0.4:
                a, b = B - r.randrange(C), B + C + r.randrange(C)
            ops.append(f'R {a} {b} {L}')
    sys.stdout.write(''.join(line + '\n' for line in [f'{first} {len(ops)}'] + ops))


def main():
    mode = sys.argv[1]
    if mode == 'public':
        json.dump(PUBLIC, sys.stdout)
    elif mode == 'hidden':
        json.dump(hidden(int(sys.argv[2])), sys.stdout)
    elif mode == 'perf':
        perf(int(sys.argv[2]))
    else:
        raise SystemExit('usage: gen.py hidden SEED | perf SEED | public')


main()
