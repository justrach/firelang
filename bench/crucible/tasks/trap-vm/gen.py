#!/usr/bin/env python3
"""Inputs for trap-vm.

gen.py hidden SEED   JSON list of [name, input_text]
gen.py perf SEED     one large input
gen.py public        JSON list with the two examples of spec.md
"""
import json
import random
import sys

TOP = (1 << 64) - 1
NAMES = 'halt push get set pick add sub mul div mod lt jmp jz call ret'.split()
WITH_OPERAND = ('push', 'get', 'set', 'pick', 'jmp', 'jz', 'call')
EDGES = [0, 1, 2, 3, (1 << 31) - 1, 1 << 31, (1 << 32) - 1, 1 << 32, (1 << 32) + 1, (1 << 63) - 1, 1 << 63,
         (1 << 63) + 1, TOP - 1, TOP]


def assemble(text):
    """Words and labels of a program. 'x:' sets a label, '@x' is its position, a number is a plain word."""
    words, labels = [], {}
    for token in text.split():
        if token.endswith(':'):
            labels[token[:-1]] = len(words)
        elif token in NAMES:
            words.append(NAMES.index(token))
        else:
            words.append(token)
    return [labels[w[1:]] if isinstance(w, str) and w[0] == '@' else int(w) for w in words], labels


def show(code, size, runs):
    """runs: list of (budget, register values)."""
    lines = ['%d %d %d' % (len(code), size, len(runs)), ' '.join(map(str, code))]
    lines += [' '.join(map(str, [budget, len(values), *values])) for budget, values in runs]
    return '\n'.join(lines) + '\n'


SUM_SQUARES = '''
    top: get 0 jz @end  get 1 get 0 get 0 mul add set 1  get 0 push 1 sub set 0  jmp @top
    end: get 1 halt'''
# Position 1 holds 14, so a jump to it runs a RET.
INTO_OPERAND = 'push 14 get 0 call 1 get 1 ret'


def public():
    first = show(assemble(SUM_SQUARES)[0], 3, [
        (43, [3]), (42, [3]), (9, []), (50, [1, TOP])])
    second = show(assemble(INTO_OPERAND)[0], 3, [(20, [5, 9]), (20, [5, 1])])
    return [['example-1', first], ['example-2', second]]


# Kernels start at label #. Register 0 is free, 1 and up are parameters. Each comes with a function
# (rng, amount) -> values of registers 1 and up for a run of about `amount` instructions.

def kernels(rng):
    def word32():
        return rng.randrange(1 << 28, 1 << 32) | 1

    def big():
        return rng.getrandbits(rng.randint(40, 64))

    def counted(cost, *more):
        return lambda rng, amount: [max(1, amount // cost), *[f() for f in more]]

    return [
        ('mix', '''#: get 2 push %d mul push %d add push %d mod set 2 get 3 get 2 add set 3
            get 1 push 1 sub set 1 get 1 push 1 lt jz @#  get 3 halt''' % (word32(), word32(), word32()),
         counted(20, word32)),
        ('gcd', '''#: get 2 set 4 get 1 push %d mul set 5
            #a: get 5 jz @#b get 4 get 5 mod get 5 set 4 set 5 jmp @#a
            #b: get 3 get 4 add set 3 get 1 push 1 sub set 1 get 1 jz @#c jmp @#
            #c: get 3 halt''' % (word32() >> rng.randint(0, 12)),
         counted(190, big)),
        ('hail', '''#: get 2 set 4
            #a: get 4 push 2 lt jz @#m
            get 2 push 1 add set 2 get 1 push 1 sub set 1 get 1 push 1 lt jz @# get 3 halt
            #m: get 3 push 1 add set 3 get 4 push 2 mod jz @#e
            get 4 push 3 mul push 1 add set 4 jmp @#a
            #e: get 4 push 2 div set 4 jmp @#a''',
         lambda rng, amount: [max(1, amount // 2000), rng.choice((rng.randrange(1, 200000), big()))]),
        ('odd-divisors', '''#: get 2 set 4 push 3 set 5
            #a: get 4 get 5 get 5 mul lt jz @#t get 3 push 1 add set 3 jmp @#n
            #t: get 4 get 5 mod jz @#n get 5 push 2 add set 5 jmp @#a
            #n: get 2 push 2 add set 2 get 1 push 1 sub set 1 get 1 push 1 lt jz @#
            get 3 halt''',
         lambda rng, amount: [max(1, amount // 330), rng.randrange(1000, 40000) * 2 + 1]),
        ('fib', '''#: get 1 call @#f set 6 get 7 halt
            #f: pick 1 push 2 lt jz @#r pick 1 set 7 ret
            #r: pick 1 push 1 sub call @#f set 6 get 7
            pick 2 push 2 sub call @#f set 6 get 7 add set 7 ret''',
         lambda rng, amount: [next(i for i in range(40) if 20 * 1.618 ** i > amount)]),
        ('power', '''#: get 1 get 2 add push {m} mod set 4 push {e} set 5 push 1 set 6
            #a: get 5 push 2 mod jz @#s get 6 get 4 mul push {m} mod set 6
            #s: get 4 get 4 mul push {m} mod set 4 get 5 push 2 div set 5 get 5 push 1 lt jz @#a
            get 3 get 6 add push {m} mod set 3 get 1 push 1 sub set 1 get 1 jz @#d jmp @#
            #d: get 3 halt'''.format(m=word32(), e=rng.getrandbits(rng.randint(8, 40)) | 1),
         counted(570, word32)),
        ('root', '''#: get 2 get 1 div set 4 get 4 push 2 div push 1 add set 5
            #a: get 5 get 4 get 5 div add push 2 div set 6 get 6 get 5 lt jz @#d get 6 set 5 jmp @#a
            #d: get 3 get 5 add set 3 get 1 push 1 sub set 1 get 1 push 1 lt jz @# get 3 halt''',
         counted(420, big)),
        ('pairs', '''#: get 1
            #i: push %d
            #j: pick 1 pick 1 mul push %d mod get 3 add set 3 push 1 sub pick 0 push 1 lt jz @#j
            set 6 push 1 sub pick 0 jz @#d jmp @#i
            #d: get 3 halt''' % (rng.randint(20, 90), rng.randint(3, 5000)),
         counted(850)),
        ('endless', '''#: get 2 push %d add get 3 mod set 2 jmp @#''' % word32(),
         lambda rng, amount: [0, big(), word32()]),
        ('grow', '''#: get 2 get 3 mul set 2 get 4 push 1 add set 4 jmp @#''',
         lambda rng, amount: [0, 1, rng.randint(2, 99)]),
        ('shrink', '''#: get 2 get 3 sub set 2 get 4 push 1 add set 4 jmp @#''',
         lambda rng, amount: (lambda d: [0, d * (amount // 9) + rng.randrange(d), d])(word32())),
        ('nest', '''#: get 1 push 1 add set 1 call @#''',
         lambda rng, amount: [big() >> 1]),
    ]


def collect(rng, copies):
    """A program with `copies` versions of every kernel. Register 0 selects the start position."""
    text, parts = ['get 0 ret'], []
    for i in range(copies):
        for name, body, values in kernels(rng):
            label = '%s%d' % (name, i)
            text.append(body.replace('#', label))
            parts.append((name, label, values))
    order = list(range(1, len(text)))
    rng.shuffle(order)
    code, labels = assemble(' '.join([text[0]] + [text[i] for i in order]))
    return code, [(name, labels[label], values) for name, label, values in parts]


def entries(bodies):
    """A program that jumps to the body whose position is in register 0. Returns (code, positions).

    In a body, {n} is the number of words of the whole program.
    """
    text = 'get 0 ret ' + ' '.join('e%d: %s' % (i, body) for i, body in enumerate(bodies))
    n = len(assemble(text.replace('{n}', '0'))[0])
    code, labels = assemble(text.replace('{n}', str(n)))
    return code, [labels['e%d' % i] for i in range(len(bodies))]


def some(rng):
    """A register value or constant, often a special one."""
    return rng.choice((rng.randrange(10), rng.randrange(10), rng.choice(EDGES), rng.getrandbits(32),
                       rng.getrandbits(rng.randint(1, 64))))


def pair(rng, op):
    """Operands for op, close to the point where it traps or changes its result."""
    kind = rng.randrange(6)
    if kind == 0:
        return rng.choice(EDGES), rng.choice(EDGES)
    if kind == 1:
        return some(rng), some(rng)
    a = rng.getrandbits(rng.randint(1, 64)) + (rng.random() < 0.3)
    a = min(a, TOP)
    if op == 'add':
        b = TOP - a + rng.randrange(-1, 3)
    elif op == 'mul':
        if kind == 2:                       # the product modulo 2^64 is at least a
            a = rng.randrange(1 << 32, 1 << 40)
            b = rng.randrange(1 << 32, 1 << 40)
        else:
            b = TOP // max(a, 1) + rng.randrange(0, 2)
    elif op in ('sub', 'lt'):
        b = a + rng.randrange(-1, 2) if kind < 5 else a ^ 1 << 63
    else:
        b = rng.choice((0, 0, 1, a, a + 1, TOP, a >> rng.randrange(1, 64)))
    return (a, max(0, min(b, TOP))) if rng.random() < 0.7 else (max(0, min(b, TOP)), a)


def scramble(rng, length, size):
    """Random code after a jump to the position in register 0. Returns (code, positions of instructions).

    It keeps an estimate of the stack depth, so that most instructions can complete.
    """
    code = assemble(' '.join(['push 6'] * rng.randrange(max(1, size - 1))) + ' get 0 ret')[0]
    starts, jumps, depth = [], [], 0
    pool = ('push get get set pick add sub mul div mod lt jz jz jmp call ret halt '
            'push get set add mod lt pick').split()
    while len(starts) < length:
        op = rng.choice(pool)
        pops = {'set': 1, 'jz': 1, 'ret': 1, 'halt': 1}.get(op, 0 if op in WITH_OPERAND else 2)
        push = op not in ('set', 'jz', 'jmp', 'ret', 'halt')
        if (depth < pops or (op in ('halt', 'ret', 'jmp') and rng.random() < 0.6)
                or (pops == 0 and push and depth >= size)) and rng.random() < 0.985:
            continue
        starts.append(len(code))
        if op == 'ret' and rng.random() < 0.8:       # give it a sensible target
            jumps.append(len(code) + 1)
            code += [NAMES.index('push'), 0]
        code.append(NAMES.index(op))
        depth = max(0, depth - pops) + push
        if op in ('get', 'set'):
            code.append(rng.randrange(8) if rng.random() < 0.98 else rng.choice((8, 9, 1 << 32, TOP)))
        elif op == 'pick':
            code.append(rng.randrange(depth + 1) if rng.random() < 0.9 else rng.choice((depth, TOP, 1 << 32)))
        elif op == 'push':
            code.append(some(rng))
        elif op in WITH_OPERAND:
            jumps.append(len(code))
            code.append(0)
        if rng.random() < 0.01:
            code.append(rng.choice((15, 16, 255, 1 << 32, TOP)))
    for at in jumps:
        kind = rng.random()
        if kind < 0.82:
            code[at] = rng.choice(starts)
        elif kind < 0.92:
            code[at] = rng.randrange(len(code))
        else:
            code[at] = rng.choice((len(code), len(code) + 1, len(code) - 1, 1 << 32, TOP))
    if rng.random() < 0.3:
        del code[-1]
    return code, starts


def expression(rng, depth):
    if depth == 0 or rng.random() < 0.2:
        return rng.choice(('get %d' % rng.randrange(8), 'get %d' % rng.randrange(8),
                           'push %d' % rng.randrange(1, 9), 'push %d' % some(rng)))
    op = rng.choice(('add', 'add', 'add', 'mul', 'mul', 'div', 'mod', 'mod', 'mod', 'lt', 'lt', 'lt', 'sub'))
    right = 'pick 0' if rng.random() < 0.1 else expression(rng, depth - 1)
    if op in ('div', 'mod') and rng.random() < 0.9:
        right = 'push %d' % rng.randrange(1, 999)
    return '%s %s %s' % (expression(rng, depth - 1), right, op)


def statements(rng, count):
    """Random statements that leave the stack as it was, with jumps and calls between them.

    Returns (code, positions of statements). Register 0 selects the first statement.
    """
    text = ['get 0 ret']
    for i in range(count):
        to = '@s%d' % rng.randrange(count)
        value = expression(rng, rng.randint(1, 3))
        text.append('s%d: ' % i + rng.choice(
            [value + ' set %d' % rng.randrange(8)] * 11 + [value + ' jz ' + to] * 5 + ['call ' + to] * 2
            + ['jmp ' + to, 'ret', 'ret', value + ' halt', value]))
    code, labels = assemble(' '.join(text))
    return code, list(labels.values())


def some_values(rng):
    return [some(rng) for _ in range(rng.randint(0, 8))]


def hidden(seed):
    rng = random.Random('trap-vm hidden %d' % seed)
    cases = []

    def add(name, code, size, runs):
        cases.append(['%s-%02d' % (name, len(cases)), show(code, size, runs)])

    def add_entries(name, size, bodies, values, budgets=(1000,)):
        """Runs every body with every list of values for registers 1 and up."""
        code, positions = entries(bodies)
        runs = [(budget, [at, *v]) for at in positions for v in values for budget in budgets]
        rng.shuffle(runs)
        add(name, code, size, runs)

    # Tiny programs and empty lists.
    add('no-runs', [NAMES.index('push'), 5, 0], 1, [])
    add('one-word', [0], 1, [(b, [9][:b]) for b in (0, 1, 2, TOP)])
    add('one-word', [rng.choice((1, 2, 4, 11, 12, 13))], 1, [(0, []), (1, []), (TOP, some_values(rng))])
    add('one-word', [rng.choice((15, 14 + (1 << 32), TOP))], 1, [(1, []), (0, []), (5, [1])])
    add('two-words', [NAMES.index('push'), 7], 1, [(b, []) for b in range(4)])
    add('two-words', [NAMES.index('jmp'), 0], 1, [(b, []) for b in (0, 1, 2, 777, 5000)])

    # The step budget: every value around the length of a run, and very large ones.
    for text, size, values in (
            (SUM_SQUARES, 3, [rng.randint(1, 3)]),
            ('get 0 push 1 add set 0 get 0 set 1', 2, [rng.randrange(1000)]),
            ('push 3 get 0 div call {n}', 2, [rng.randrange(2)]),
            ('top: get 0 jz {n} get 0 push 1 sub set 0 jmp @top', 2, [rng.randint(2, 5)]),
            ('get 0 jz @a push 1 get 9 a: push 77 ret', 2, [rng.randrange(2)]),
            ('push 1 call @f halt f: pick 1 call @g add ret g: get 0 set 1 ret', 5, [5])):
        code, _ = assemble(text.replace('{n}', '99'))
        add('budget', code, size, [(b, values) for b in range(rng.randint(48, 60))])
    code, _ = assemble(SUM_SQUARES)
    large = [1 << 32, (1 << 32) + 3, 1 << 63, TOP - 1, TOP, (1 << 33) + 13, 200]
    add('budget-large', code, 3, [(b, [i % 5]) for i, b in enumerate(large * 2)])

    # Arithmetic close to its limits.
    ops = ('add', 'sub', 'mul', 'div', 'mod', 'lt')
    code, positions = entries(['get 1 get 2 %s halt' % op for op in ops])
    for _ in range(4):
        runs = []
        for _ in range(240):
            i = rng.randrange(6)
            runs.append((rng.choice((6, 7, 1000, 1 << 32)), [positions[i], *pair(rng, ops[i])]))
        add('arithmetic', code, 2, runs)
    chain = ' '.join('get %d %s' % (i, rng.choice(('add', 'mul', 'sub', 'add', 'mul'))) for i in range(1, 8))
    add('chain', assemble('get 0 %s halt' % chain)[0], 2,
        [(99, [rng.getrandbits(rng.choice((3, 20, 33, 62))) for _ in range(8)]) for _ in range(60)])

    # Every opcode number, register number, distance and target that is just inside or outside.
    odd = [15, 16, 17, 31, 32, 128, 255, 256, 65536, 1 << 31, 1 << 32, (1 << 32) + 1, 1 << 63, TOP]
    add_entries('opcode', 3, ['push 41 push 6 %d 3 halt' % w for w in odd + list(range(15))], [[], [3, 4, 5, 6]])
    odd = list(range(10)) + [15, 16, 255, 256, 1 << 32, (1 << 32) + 2, 1 << 63, TOP]
    add_entries('register', 2, ['get %d halt' % r for r in odd] + ['push 5 set %d get 3 halt' % r for r in odd],
                [[11, 22, 33, 44, 55, 66, 77], [11, 22]], ((1 << 32) + 1, 5))
    odd = list(range(6)) + [255, 256, 1 << 32, (1 << 32) + 1, 1 << 63, TOP - 2, TOP - 1, TOP]
    for size in (4, 3):
        add_entries('distance', size, [' '.join('push %d' % (100 + i) for i in range(d)) + ' pick %d halt' % x
                                       for d in range(5) for x in odd], [[]], (rng.choice((99, 1 << 32, 1 << 63)),))
    odd = ['{n}', '@z', '@z1', '{n}0', str(1 << 32), str((1 << 32) + 3), str(1 << 63), str(TOP), str(TOP - 1)]
    jumps = [form % t for t in odd for form in ('jmp %s', 'get 1 jz %s get 2 halt', 'call %s', 'push %s ret')]
    add_entries('target', 1, jumps + ['push 8 halt z: get 1 z1: halt'], [[0, 6], [1, 6]])
    # Several checks apply to the same instruction.
    full = 'push 1 push 2 push 3 '
    both = ['set 8', 'jz {n}', 'ret', full + 'get 8', full + 'call {n}', full + 'call @x', full + 'pick 3',
            full + 'pick 2', full + 'pick %d' % TOP, full + 'get 7', full + 'push 4', full + 'jmp {n}',
            full + 'jz {n}', full + 'set 6 set 5 set 9', full + 'mul mul halt', 'push 0 div', 'push 1 mod',
            'add', 'sub', 'push 4 mul', 'halt', 'x: halt push 0 push 0 div', 'push 0 jz {n}', full + 'ret']
    add_entries('order', 3, both, [[]], (1000, 0, 2, 3, 4, 5, 6))
    add_entries('order', 1, both, [[1]], (1000, 3))
    for op in rng.sample(WITH_OPERAND, 4):
        size = rng.randint(1, 3)
        fill = rng.randint(0, size)
        code, _ = assemble('push 1 ' * fill + op)
        add('cut-off', code, size, [(b, [0]) for b in (fill, fill + 1, fill + 2, 1000)])

    # Every position as the start, also inside instructions.
    for _ in range(3):
        code, _ = scramble(rng, 60, 4)
        add('any-start', code, 4, [(rng.choice((40, 90)), [at, *some_values(rng)[:7]])
                                   for at in range(len(code) + 2)])

    # Nothing is left over from an earlier run.
    text = 'get 0 ' + ' '.join('push 7 mul get %d add' % i for i in range(1, 8)) + ' halt'
    add('carry-over', assemble(text)[0], 2,
        [(60, [rng.randrange(1, 1 << 30) for _ in range(rng.choice((8, 0, 3, 7, 1)))]) for _ in range(20)])
    code, _ = assemble('get 0 jz @h get 0 push 1 sub jz @o push 1 push 2 push 3 o: push 4 push 5 h: halt')
    add('carry-over', code, 3, [(60, [rng.randrange(3)]) for _ in range(30)])

    # Random code.
    for length, size, count in ((8, 2, 12), (20, 3, 25), (60, 5, 60), (400, 7, 120)):
        code, starts = scramble(rng, length, size)
        add('random', code, size, [(rng.choice((rng.randrange(20), 100, 400, 1500)),
                                    [rng.choice(starts), *some_values(rng)[:7]]) for _ in range(count)])
    for length, size, count in ((3, 4, 12), (5, 5, 15), (8, 6, 20), (12, 5, 20), (20, 7, 30), (30, 9, 30),
                                (60, 6, 40), (150, 8, 60)):
        code, starts = statements(rng, length)
        runs = []
        for _ in range(count):
            values = some_values(rng)[:7] if rng.random() < 0.3 else [rng.randrange(1, 99) for _ in range(7)]
            runs.append((rng.choice((rng.randrange(40), 100, 400, 1500)), [rng.choice(starts), *values]))
        add('statements', code, size, runs)

    # Larger programs with loops and calls.
    for copies, size, amount in ((1, 12, 150), (1, 24, 600), (2, 40, 2000)):
        code, parts = collect(rng, copies)
        runs = []
        for _, at, values in parts * 2:
            steps = rng.randrange(20, amount)
            runs.append((rng.choice((steps, amount, 4 * amount)), [at, *values(rng, steps)]))
        rng.shuffle(runs)
        add('kernels', code, size, runs)
    code, parts = collect(rng, 1)
    runs = [(rng.choice((90000, 150000)), [at, *values(rng, 120000)]) for _, at, values in parts]
    add('longer', code, 300, runs)

    # A deep stack and a program with positions up to 65535.
    code, _ = assemble('''call @f get 7 halt
        f: get 0 jz @b get 0 get 0 push 1 sub set 0 call @f get 7 add set 7 b: ret''')
    add('deep', code, 65536, [(TOP, [d]) for d in (32765, 32766, 32767, 32768, 65535)])
    head = 'get 0 ret a: get 1 halt '
    tail = ' x: push 3 get 1 mul jz @a jmp @y y: get 1 push 1 sub set 1 jmp @x 1'
    room = 65536 - len(assemble(head + tail)[0])
    filler = ' '.join(rng.choice(('0', '1', '2', '5', '7', '11', '14')) for _ in range(room))
    code, labels = assemble(head + filler + tail)
    far = [labels['x'], labels['y'], 65536, 65537, 131072, labels['x'] - 1] + list(range(65520, 65536))
    add('wide', code, 65536, [(budget, [at, rng.randrange(5)]) for at in far for budget in (50, 3000)])
    return cases


def perf(seed):
    rng = random.Random('trap-vm perf %d' % seed)
    code, parts = collect(rng, 12)
    groups = {}
    for name, at, values in parts:
        groups.setdefault(name, []).append((at, values))
    share = {'grow': 2, 'shrink': 5, 'nest': 1}
    plan = [name for name in groups for _ in range(share.get(name, 10))]
    runs = []
    for i in range(33000):
        name = plan[i % len(plan)]
        at, values = rng.choice(groups[name])
        amount = rng.randrange(500, 5900)
        budget = amount if name == 'endless' or i % 16 == 5 else rng.randrange(1 << 20, 1 << 40)
        runs.append((budget, [at, *values(rng, amount)]))
    rng.shuffle(runs)
    return show(code, 4096, runs)


def main():
    mode = sys.argv[1]
    if mode == 'public':
        json.dump(public(), sys.stdout)
    elif mode == 'hidden':
        json.dump(hidden(int(sys.argv[2])), sys.stdout)
    elif mode == 'perf':
        sys.stdout.write(perf(int(sys.argv[2])))
    else:
        raise SystemExit('usage: gen.py hidden SEED | perf SEED | public')


if __name__ == '__main__':
    main()
