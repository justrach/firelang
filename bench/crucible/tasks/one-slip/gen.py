"""Inputs for one-slip.

gen.py public | gen.py hidden SEED   print a JSON list of [name, input_text]
gen.py perf SEED                     prints one large input
"""
import json
import random
import sys

MAX = 2**64 - 1
TOP_PRIME = 2**64 - 59          # the largest prime below 2^64

PUBLIC = [
    ['example-1', '''101 60 8 6
5 9 5 9 60 0 7 7
1 4 28 74
1 4 28 78
1 4 28 70
3 5 12 100
5 4 75 5
9 0 0 0
'''],
    ['example-2', '''18446744073709551557 18446744073709551615 5 5
18446744073709551615 9223372036854775808 3 0 18446744073709551556
1 5 9223372036854775868 121
1 3 78 101
2 4 9223372036854775806 9223372036854775802
4 2 18446744073709551556 18446744073709551556
4 1 18446744073709551557 18446744073709551557
'''],
]


def is_prime(x):
    if x < 2:
        return False
    small = (2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37)
    for f in small:
        if x % f == 0:
            return x == f
    odd, twos = x - 1, 0
    while odd % 2 == 0:
        odd, twos = odd // 2, twos + 1
    for f in small:
        y = pow(f, odd, x)
        if y in (1, x - 1):
            continue
        for _ in range(twos - 1):
            y = y * y % x
            if y == x - 1:
                break
        else:
            return False
    return True


def prime_from(x):
    """The smallest prime >= x, or the largest one below 2^64."""
    if x >= TOP_PRIME:
        return TOP_PRIME
    while not is_prime(x):
        x += 1
    return x


def spread(r):
    """An integer in 0..2^64-1 with a random bit length."""
    return r.getrandbits(r.randint(0, 64))


class Sheet:
    """A tape and the messages cut from it."""

    def __init__(self, r, p, m, tape):
        self.r, self.p, self.m, self.tape, self.n = r, p, m, tape, len(tape)
        self.plain, self.weighted = [0], [0]
        for j, x in enumerate(tape, 1):
            self.plain.append(self.plain[-1] + x)
            self.weighted.append(self.weighted[-1] + j * x)
        self.lines = []

    def text(self):
        head = f'{self.p} {self.m} {self.n} {len(self.lines)}\n{" ".join(map(str, self.tape))}\n'
        return head + ''.join('%d %d %d %d\n' % line for line in self.lines)

    def put(self, s, k, add_a=0, add_b=0, over_a=0, over_b=0):
        """A message whose stated sums differ from the received ones by add_a and add_b (mod P). With over_a or
        over_b set, that sum is stated P (or a multiple) too high, if there is room for that."""
        e = s - 1 + k
        a = self.plain[e] - self.plain[s - 1]
        b = self.weighted[e] - self.weighted[s - 1] - (s - 1) * a
        a, b = (a + add_a) % self.p, (b + add_b) % self.p
        if over_a:
            a += self.p * self.r.choice([1, (MAX - a) // self.p]) if a + self.p <= MAX else 0
        if over_b:
            b += self.p * self.r.choice([1, (MAX - b) // self.p]) if b + self.p <= MAX else 0
        self.lines.append((s, k, a, b))

    def shift(self, s, k, i, d, **over):
        """As if the true symbol at position i were the received one plus d. Nothing has to be legal."""
        self.put(s, k, d, i * d, **over)

    def window(self, least=1, most=None):
        k = self.r.randint(min(least, self.n), min(most or self.n, self.n))
        return self.r.randint(1, self.n - k + 1), k

    # One method per kind of message.

    def clean(self, *size):
        self.put(*self.window(*size))

    def sub(self, *size):
        s, k = self.window(*size)
        i = self.r.choice([1, k, self.r.randint(1, k), self.r.randint(1, k)])
        v = self.r.choice([0, self.m, self.r.randint(0, self.m), self.r.randint(0, self.m)])
        self.shift(s, k, i, v - self.tape[s + i - 2])

    def swap(self, *size):
        s, k = self.window(*size)
        if k > 1:
            j = s - 1 + self.r.choice([1, k - 1, self.r.randint(1, k - 1), self.r.randint(1, k - 1)])
            self.put(s, k, 0, self.tape[j - 1] - self.tape[j])

    def straddle(self, *size):
        """The swap that would explain the sums has only one of its two symbols inside the message."""
        s, k = self.window(*size)
        j = self.r.choice([s - 1, s + k - 1, s + k - 1])
        if 1 <= j < self.n:
            self.put(s, k, 0, self.tape[j - 1] - self.tape[j])

    def backwards(self, *size):
        """A swap with the wrong sign."""
        s, k = self.window(*size)
        if k > 1:
            j = s - 1 + self.r.randint(1, k - 1)
            self.put(s, k, 0, self.tape[j] - self.tape[j - 1])

    def off_end(self, *size):
        """A substitution just outside the message."""
        s, k = self.window(*size)
        i = self.r.choice([0, k + 1, k, 1, -1, k + 2, self.r.randint(k + 1, k + self.n)])
        self.shift(s, k, i, self.r.choice([1, -1, self.r.randint(1, max(1, self.m))]))

    def off_range(self, *size):
        """A substitution by a value next to the legal range or next to a multiple of P."""
        s, k = self.window(*size)
        i = self.r.randint(1, k)
        v = self.r.choice([-1, self.m + 1, self.m, 0, self.p, self.p - 1, self.m - self.p, self.m - self.p + 1,
                           self.m + self.r.randint(1, 9), -self.r.randint(1, 9)])
        self.shift(s, k, i, v - self.tape[s + i - 2])

    def twice(self, *size):
        """Two slips."""
        s, k = self.window(*size)
        i, j = self.r.randint(1, k), self.r.randint(1, k)
        d, e = self.r.randint(0, self.m) - self.tape[s + i - 2], self.r.randint(0, self.m) - self.tape[s + j - 2]
        self.put(s, k, d + e, i * d + j * e)

    def second_only(self, *size):
        """The first sum is right and the second one is not."""
        self.put(*self.window(*size), 0, self.r.choice([1, -1, spread(self.r), self.r.randint(0, self.m)]))

    def noise(self, *size):
        s, k = self.window(*size)
        self.lines.append((s, k, self.r.randrange(self.p), self.r.randrange(self.p)))

    def too_high(self, *size):
        """Sums that would explain themselves if they were reduced first."""
        s, k = self.window(*size)
        over = self.r.choice([{'over_a': 1}, {'over_b': 1}, {'over_a': 1, 'over_b': 1}])
        i = self.r.randint(1, k)
        t = self.r.random()
        if t < 0.4:
            self.put(s, k, **over)
        elif t < 0.8 or i == k:
            self.shift(s, k, i, self.r.randint(0, self.m) - self.tape[s + i - 2], **over)
        else:
            self.put(s, k, 0, self.tape[s + i - 2] - self.tape[s + i - 1], **over)

    def stated_high(self, *size):
        """Any 64-bit value as a stated sum, mostly near P and near 2^64."""
        s, k = self.window(*size)
        pick = lambda: self.r.choice([self.p, min(MAX, self.p + 1), self.p - 1, MAX, 0, 1, spread(self.r)])
        self.lines.append((s, k, pick(), pick()))

    def empty(self, *size):
        s = self.r.choice([1, self.n, self.n + 1, self.r.randint(1, self.n + 1)])
        self.lines.append((s, 0, *self.r.choice([(0, 0), (0, 0), (0, 1), (1, 0), (self.p - 1, self.p - 1),
                                                 (self.p, 0), (0, self.p)])))

    KINDS = [('clean', 3), ('sub', 8), ('swap', 8), ('straddle', 4), ('backwards', 1), ('off_end', 4),
             ('off_range', 5), ('twice', 2), ('second_only', 2), ('noise', 1), ('too_high', 2),
             ('stated_high', 1), ('empty', 1)]

    def mix(self, count, *size, only=None):
        kinds = [(name, w) for name, w in self.KINDS if only is None or name in only]
        names, weights = zip(*kinds)
        while len(self.lines) < count:
            getattr(self, self.r.choices(names, weights)[0])(*size)
        return self.text()


def draw(r, m, n):
    return [r.randint(0, m) for _ in range(n)]


def small(r):
    n = r.randint(1, 8)
    p = prime_from(r.randint(n + 1, 40))
    m = r.choice([1, 2, 5, 12, 30, p - 1, p, 2 * p])
    return Sheet(r, p, m, draw(r, m, n)).mix(60)


def octets(r):
    n = r.randint(20, 90)
    p = r.choice([97, 251, 257, 257, 65521, 2**32 - 5, 2**61 - 1])
    return Sheet(r, p, 255, [r.choice([0, 255, r.randint(0, 255), r.randint(0, 255)]) for _ in range(n)]).mix(80)


def wide(r):
    """Modulus and symbols just below 2^64."""
    n = r.randint(2, 60)
    p = r.choice([TOP_PRIME, prime_from(MAX - r.getrandbits(r.randint(8, 60)))])
    m = r.choice([MAX, p - 1, p, r.randint(2**63, MAX)])
    return Sheet(r, p, m, [r.choice([r.randint(0, m), m - r.randint(0, 9), r.randint(0, 9)]) for _ in range(n)]).mix(80)


def halves(r):
    """Modulus and symbols around 2^63 and 2^32."""
    n = r.randint(2, 40)
    p = prime_from(r.choice([2**63 - 25, 2**63, 2**63 + r.getrandbits(40), 2**32 - 5, 2**32, 2**33, 2**62, 3 * 2**62]))
    m = r.choice([2**63, 2**63 - 1, 2**64 - 2**32, 2**32, p, MAX])
    seams = [x for x in (0, 1, 2**31, 2**32 - 1, 2**32, 2**63 - 1, 2**63, 2**64 - 2**32, p - 1, p, m) if x <= m]
    return Sheet(r, p, m, [r.choice([r.choice(seams), r.randint(0, m)]) for _ in range(n)]).mix(80)


def ties(r):
    """Few distinct symbols, so the same swap effect turns up in many places."""
    n = r.randint(5, 50)
    p = r.choice([prime_from(n + 1), 65521, 2**32 - 5, TOP_PRIME])
    m = r.choice([1, 9, 255, MAX])
    letters = draw(r, m, r.randint(2, 4))
    tape = [r.choice(letters) for _ in range(n)]
    return Sheet(r, p, m, tape).mix(80, 1, r.choice([4, 8, n]),
                                    only=('swap', 'straddle', 'backwards', 'second_only', 'clean', 'sub'))


def stairs(r):
    """Long runs and even steps, with windows that end next to the only place that fits."""
    p = r.choice([101, 65521, 2**61 - 1, TOP_PRIME])
    m = r.choice([100, 2**40, MAX])
    step = r.randint(1, 3)
    tape = []
    while len(tape) < 40:
        x = r.randint(0, m)
        tape += [min(m, x + step * j) if r.random() < 0.5 else x for j in range(r.randint(1, 6))]
    return Sheet(r, p, m, tape).mix(80, 1, 9, only=('swap', 'straddle', 'backwards', 'off_end', 'second_only'))


def aliases(r):
    """The symbol limit sits near a multiple of P, so a value can have a twin."""
    n = r.randint(1, 30)
    p = prime_from(r.choice([n + 1, 251, 65521, 2**32, 2**62 + r.getrandbits(50), 2**63 + r.getrandbits(60)]))
    m = min(MAX, max(0, p * r.choice([1, 1, 1, 2, 3]) + r.choice([-2, -1, 0, 1, r.randint(0, p - 1)])))
    near = [x for x in (0, 1, p - 1, p, p + 1, m - p, m - 1, m) if 0 <= x <= m]
    tape = [r.choice([r.choice(near), r.randint(0, m)]) for _ in range(n)]
    return Sheet(r, p, m, tape).mix(80, only=('sub', 'off_range', 'swap', 'clean', 'off_end', 'second_only'))


def reduced(r):
    """Stated sums at P and above."""
    n = r.randint(1, 20)
    p = prime_from(r.choice([n + 1, 101, 65521, 2**32, 2**63 + r.getrandbits(50), 2**62]))
    m = r.choice([9, 255, p - 1, 2**63])
    return Sheet(r, p, m, draw(r, m, n)).mix(60, only=('too_high', 'stated_high', 'clean', 'sub', 'empty'))


def scales(r):
    """Every symbol and every length has its own magnitude."""
    n = r.randint(10, 80)
    p = prime_from(max(n + 1, spread(r)))
    m = max(spread(r), spread(r))
    return Sheet(r, p, m, [min(m, spread(r)) for _ in range(n)]).mix(80)


def crowd(r, n, count, letters):
    p = r.choice([TOP_PRIME, prime_from(2**63 + r.getrandbits(62))])
    m = r.randint(2**63, MAX)
    pool = draw(r, m, letters)
    return Sheet(r, p, m, [r.choice(pool) for _ in range(n)]).mix(count)


def fixed(r):
    one = Sheet(r, 2, 1, [1])
    for a in range(4):
        for b in range(4):
            one.lines += [(1, 1, a, b), (1, 0, a, b), (2, 0, a, b)]
    zero = Sheet(r, 7, 0, [0] * 6)
    for k in range(7):
        zero.lines += [(1, k, 0, 0), (7 - k, k, 0, 1), (1, k, 1, k % 7), (1, k, 6, 0)]
    top = Sheet(r, TOP_PRIME, MAX, [MAX] * 40)
    for k in range(1, 41):
        top.clean(k, k)
        top.shift(1, k, k, -MAX)
        top.shift(41 - k, k, 1, -MAX + r.choice([57, 58, 59]))
        top.put(1, k, 0, 1)
    pair = Sheet(r, 3, 2, [0, 2])
    pair.lines = [(1, 2, a, b) for a in range(3) for b in range(3)]
    return [
        ['no-messages', '5 9 3 0\n1 2 3\n'],
        ['one-symbol', one.text()],
        ['only-zeros', zero.text()],
        ['all-max', top.text()],
        ['two-symbols', pair.text()],
        ['whole-word-moduli', Sheet(r, TOP_PRIME, TOP_PRIME - 1, [TOP_PRIME - 1, 0] * 20).mix(80)],
    ]


FAMILIES = [(small, 7), (octets, 5), (wide, 6), (halves, 6), (ties, 6), (stairs, 4), (aliases, 5), (reduced, 4),
            (scales, 4)]


def hidden(seed):
    r = random.Random(f'one-slip hidden {seed}')
    cases = fixed(r)
    for make, count in FAMILIES:
        cases += [[f'{make.__name__}-{k}', make(r)] for k in range(1, count + 1)]
    cases.append(['crowd-varied', crowd(r, 3000, 3000, 3000)])
    cases.append(['crowd-few-letters', crowd(r, 3000, 3000, 12)])
    return cases


def perf(seed):
    """200000 symbols and 200000 messages of all lengths."""
    r = random.Random(f'one-slip perf {seed}')
    p = prime_from(2**64 - 2**61 + r.getrandbits(60))
    m = r.randint(2**64 - 2**60, MAX)
    letters = r.sample(range(10000), 3)
    tape = []
    while len(tape) < 200000:
        if r.random() < 0.7:
            tape += draw(r, m, 1000)
        else:
            tape += [r.choice(letters) for _ in range(1000)]
    sheet = Sheet(r, p, m, tape)
    for size, count in ((200000, 120000), (2000, 170000), (12, 200000)):
        sheet.mix(count, 1, size)
    r.shuffle(sheet.lines)
    return sheet.text()


def main():
    mode = sys.argv[1]
    if mode == 'public':
        print(json.dumps(PUBLIC))
    elif mode == 'hidden':
        print(json.dumps(hidden(int(sys.argv[2]))))
    else:
        sys.stdout.write(perf(int(sys.argv[2])))


main()
