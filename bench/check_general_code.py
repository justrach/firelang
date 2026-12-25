#!/usr/bin/env python3
"""Differential fuzzer for ordinary code generation: random expressions, branches,
calls, byte stores and self-tail loops must give the values that a Python model of
the language gives. Some functions are small and stay in the registers of their
parameters. Some loops are large and permute their arguments, which suits
the frame path. The others are small, for a register loop pass: scans that load
and store at offsets that they compute or have loaded, and loops whose operands
write memory or call functions that do."""
from pathlib import Path
import argparse
import functools
import itertools
import platform
import random
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FIREC = ROOT / '.fire-build/firec'
RUNTIME = [str(ROOT / 'runtime' / name) for name in ('heap.c', 'os.c', 'float.c')]
MASK = 2**64 - 1
TEXT = b'fire and stone'
WORDS = [0, 1, 2, 7, 63, 64, 127, 128, 255, 256, 2**31 - 1, 2**31, 2**32 - 1, 2**32, 2**63, MASK]
# Added to an index: around the limits of 8-bit, 12-bit and 32-bit displacements, and negative.
OFFSETS = [0, 1, 3, 4, 8, 12, 16, 56, 60, 64, 120, 127, 128, 255, 256, 4095, 4096, 2**31 - 8, 2**31, 2**32, 2**63,
           MASK, MASK - 3, MASK - 7, MASK - 127, MASK - 128, 2**64 - 2**31]
SUFFIX = {1: '', 4: '32', 8: '64'}
LOADS = """def load8(b: Bytes, o: u64) : u64 := if o < byteLen(b) then byteGet(b, o) else 300
def load32(b: Bytes, o: u64) : u64 := if byteLen(b) >= 4 && o <= byteLen(b) - 4 then byteGet32(b, o) else 301
def load64(b: Bytes, o: u64) : u64 := if byteLen(b) >= 8 && o <= byteLen(b) - 8 then byteGet64(b, o) else 302
"""
ARITHMETIC = {'Bit.add': lambda a, b: a + b, 'Bit.sub': lambda a, b: a - b, 'Bit.mul': lambda a, b: a * b,
              'Bit.and': lambda a, b: a & b, 'Bit.or': lambda a, b: a | b, 'Bit.xor': lambda a, b: a ^ b}
COMPARE = {'<': lambda a, b: a < b, '<=': lambda a, b: a <= b, '>': lambda a, b: a > b,
           '>=': lambda a, b: a >= b, '=': lambda a, b: a == b, '!=': lambda a, b: a != b}


class Gen:
    """Every method returns (source text, function from an environment to the value)."""

    def __init__(self, seed):
        self.rng = random.Random(seed)
        self.functions = []  # name, parameter types, result type, Python function, takes memory
        self.names = 0

    def fresh(self):
        self.names += 1
        return f'v{self.names}'

    def leaf(self, kind, scope):
        names = [name for name, k in scope if k == kind]
        if names and self.rng.random() < .75:
            name = self.rng.choice(names)
            return name, lambda env: env[name]
        value = self.rng.choice(WORDS) if kind == 'u64' else self.rng.random() < .5
        return (str(value) if kind == 'u64' else str(value).lower()), lambda env: value

    def call(self, scope, depth, kind):
        options = [f for f in self.functions if f[2] == kind and (not f[4] or ('m', 'MutBytes') in scope)]
        if not options:
            return self.leaf(kind, scope)
        name, kinds, _, run, memory = self.rng.choice(options)
        args = [self.expr(k, scope, depth - 1) for k in kinds]
        return (f'{name}({", ".join(["m"] * memory + [a[0] for a in args])})',
                lambda env: run(env.get('m'), *[a[1](env) for a in args]))

    def memory(self, scope, depth):
        """Reads and writes make the order and the number of evaluations visible."""
        i = self.rng.randrange(8)
        if self.rng.random() < .5:
            return f'byteGet(m, {i})', lambda env: env['m'][i]
        a = self.expr('u64', scope, depth - 1)

        def store(env):
            env['m'][i] = value = a[1](env) & 255
            return value
        return f'byteSet(m, {i}, Bit.and({a[0]}, 255))', store

    def expr(self, kind, scope, depth):
        rng = self.rng
        if depth <= 0 or rng.random() < .12:
            return self.leaf(kind, scope)
        pick = rng.random()
        if pick < .18:
            c, a, b = self.expr('bool', scope, depth - 1), self.expr(kind, scope, depth - 1), self.expr(kind, scope, depth - 1)
            return f'(if {c[0]} then {a[0]} else {b[0]})', lambda env: a[1](env) if c[1](env) else b[1](env)
        if pick < .36:
            name, k = self.fresh(), rng.choice(['u64', 'u64', 'bool'])
            a = self.expr(k, scope, depth - 1)
            b = self.expr(kind, scope + [(name, k)], depth - 1)
            return f'(let {name} := {a[0]}; {b[0]})', lambda env: b[1]({**env, name: a[1](env)})
        if pick < .52:
            return self.call(scope, depth, kind)
        if kind == 'bool':
            if pick < .7:
                op = rng.choice(list(COMPARE))
                a, b = self.expr('u64', scope, depth - 1), self.expr('u64', scope, depth - 1)
                return f'({a[0]} {op} {b[0]})', lambda env: COMPARE[op](a[1](env), b[1](env))
            a, b = self.expr('bool', scope, depth - 1), self.expr('bool', scope, depth - 1)
            if pick < .76:
                return f'(!{a[0]})', lambda env: not a[1](env)
            if pick < .79:
                return f'({a[0]} = {b[0]})', lambda env: a[1](env) == b[1](env)
            if pick < .86:
                return f'({a[0]} -> {b[0]})', lambda env: not a[1](env) or b[1](env)
            if pick < .93:
                return f'({a[0]} && {b[0]})', lambda env: a[1](env) and b[1](env)
            return f'({a[0]} || {b[0]})', lambda env: a[1](env) or b[1](env)
        if ('m', 'MutBytes') in scope and rng.random() < .4:
            return self.memory(scope, depth)
        a = self.expr('u64', scope, depth - 1)
        if pick < .6:
            return self.shift(a, self.leaf('u64', scope))
        if pick < .64:
            return self.divide(a, self.expr('u64', scope, depth - 2))
        if pick < .68:
            n, op = rng.choice([1, 3, 10, 256, 2**32]), rng.choice('/%*')
            if op == '*':
                return f'({a[0]} % 65536 * {n})', lambda env: a[1](env) % 65536 * n
            return f'({a[0]} {op} {n})', lambda env: a[1](env) // n if op == '/' else a[1](env) % n
        if pick < .76 and ('text', 'Bytes') in scope:
            name = self.fresh()
            return (f'(let {name} := {a[0]} % 16; if {name} < byteLen(text) then byteGet(text, {name}) else 300)',
                    lambda env: TEXT[i] if (i := a[1](env) % 16) < len(TEXT) else 300)
        op, b = rng.choice(list(ARITHMETIC)), self.expr('u64', scope, depth - 1)
        return f'{op}({a[0]}, {b[0]})', lambda env: ARITHMETIC[op](a[1](env), b[1](env)) & MASK

    def shift(self, a, by):
        """a shifted by a constant or by the low bits of `by`, or the number of zeros below its lowest set bit."""
        rng = self.rng
        if rng.random() < .3:
            return f'ctz({a[0]})', lambda env: ((x := a[1](env)) & -x).bit_length() - 1 if a[1](env) else 64
        n = rng.choice([0, 1, 5, 31, 32, 63])
        text, by = (f'Bit.and({by[0]}, 63)', by[1]) if rng.random() < .5 else (n, lambda env: n)
        left = rng.random() < .5
        return (f'Bit.{"shl" if left else "shr"}({a[0]}, {text})',
                lambda env: (a[1](env) << (by(env) & 63)) & MASK if left else a[1](env) >> (by(env) & 63))

    def divide(self, a, b):
        """a divided by b with its lowest bit set, which is not 0. Small operands may use a shorter division."""
        by, quotient = self.rng.choice([0, 0, 33, 60]), self.rng.random() < .5
        text = f'Bit.shr({b[0]}, {by})' if by else b[0]
        return (f'({a[0]} {"/" if quotient else "%"} Bit.or({text}, 1))',
                lambda env: a[1](env) // (b[1](env) >> by | 1) if quotient else a[1](env) % (b[1](env) >> by | 1))

    def index(self, scope, lets=None):
        """An offset: a variable, moved, masked or scaled. With `lets`, some steps are bound there."""
        rng, x = self.rng, self.leaf('u64', scope)

        def moved(x, k):
            form, sign = rng.choice([('Bit.add({}, {})', 1), ('Bit.add({1}, {0})', 1), ('Bit.sub({}, {})', -1)])
            return form.format(x[0], k), lambda env: x[1](env) + sign * k & MASK

        def step(x):
            if lets is None or rng.random() < .6:
                return x
            name = self.fresh()
            lets.append(f'let {name} := {x[0]}; ')
            return name, x[1]
        shape = rng.random()
        if shape < .2:
            x = step((f'Bit.and({x[0]}, 63)', lambda env, x=x[1]: x(env) & 63))
        elif shape < .4:
            if rng.random() < .5:
                x = step(moved(x, rng.choice([1, 1, 2, 5])))
            text = rng.choice(['Bit.mul({}, 8)', 'Bit.mul(8, {})', 'Bit.shl({}, 3)', 'Bit.mul({}, 24)', 'Bit.shl({}, 2)'])
            scale = {'24)': 24, ' 2)': 4}.get(text[-3:], 8)
            x = step((text.format(x[0]), lambda env, x=x[1]: x(env) * scale & MASK))
        for _ in range(rng.choice([0, 1, 1, 1, 2])):
            x = step(moved(x, rng.choice(OFFSETS[:12] if rng.random() < .7 else OFFSETS)))
        return x

    def load(self, scope, place):
        """A guarded load from b: through helpers, or with the offset bound or repeated in guard and load.
        Returns bindings for the statement in front of it too. The loop passes take a let there or in an
        arm of an if, but not in an operand."""
        rng, lets = self.rng, []
        size, shape = rng.choice([1, 4, 4, 8]), rng.random()
        helpers, bound = shape < .3 and not self.stores, place != 'operand' and shape < .75
        at = self.index(scope, lets if bound and not helpers else None)
        name, miss = SUFFIX[size], {1: 300, 4: 301, 8: 302}[size]

        def read(env, i, n=size):
            return int.from_bytes(env['b'][i:i + n], 'little')
        if helpers:  # one or two levels of helpers
            helper, inner = f'load{8 * size}', lambda i: i
            if place == 'arm' and rng.random() < .6:
                helper, inner = rng.choice([h for h in self.helpers if h[2] == size])[:2]
            if place != 'arm':
                at = self.leaf('u64', scope)
            return '', f'{helper}(b, {at[0]})', lambda env: read(env, i) if (i := inner(at[1](env))) <= 64 - size else miss
        i = self.fresh() if bound else at[0]
        bind = ''.join(lets) + (f'let {i} := {at[0]}; ' if bound else '')
        if rng.random() < .25:  # two loads under one guard
            text = (f'if byteLen(b) >= {size + 4} && {i} <= byteLen(b) - {size + 4} then '
                    f'Bit.xor(byteGet{name}(b, {i}), byteGet32(b, Bit.add({i}, {size}))) else {miss}')
            run = lambda env: read(env, j) ^ read(env, j + size, 4) if (j := at[1](env)) <= 60 - size else miss
        else:
            text = f'if byteLen(b) >= {size} && {i} <= byteLen(b) - {size} then byteGet{name}(b, {i}) else {miss}'
            run = lambda env: read(env, j) if (j := at[1](env)) <= 64 - size else miss
        return (bind, f'({text})', run) if place == 'statement' else ('', f'({bind}{text})', run)

    def small(self, scope, depth, place='operand'):
        rng, pick = self.rng, self.rng.random()
        if depth == 0 or pick < .15:
            return self.leaf('u64', scope)
        if pick < .55:
            return self.load(scope, place)[1:]
        inner = place if pick >= .8 else 'arm'
        a, b = self.small(scope, depth - 1, inner), self.small(scope, depth - 1, inner)
        if pick < .8:
            op, x, n = rng.choice(list(COMPARE)), self.leaf('u64', scope), rng.choice([0, 1, 7, 8, 31, 63, 300, 301])
            return f'(if {x[0]} {op} {n} then {a[0]} else {b[0]})', lambda env: a[1](env) if COMPARE[op](x[1](env), n) else b[1](env)
        a, b = self.small(scope, depth - 1), self.small(scope, depth - 1)
        if rng.random() < .15:
            return self.divide(a, b)
        op = rng.choice(list(ARITHMETIC))
        return f'{op}({a[0]}, {b[0]})', lambda env: ARITHMETIC[op](a[1](env), b[1](env)) & MASK

    def scan(self, name):
        """A small loop over 64 bytes, and a start function that fills them. Many words are small offsets."""
        rng, store = self.rng, None
        self.stores = rng.random() < .35
        scope, step, body, binds = [('o', 'u64'), ('acc', 'u64'), ('x', 'u64')], rng.choice([1, 1, 4, 4, 8, 3]), '', []
        for q in 'qr'[:rng.choice([1, 1, 2])]:
            bind, text, run = self.load(scope if binds or rng.random() < .3 else scope[:1], 'statement')
            body += f'  {bind}let {q} := {text};\n'
            binds.append((q, run))
            scope += [(q, 'u64')] * 3
        value, next_x = self.small(scope, 2), self.leaf('u64', scope if rng.random() < .5 else [('x', 'u64')])
        mix = rng.choice(['Bit.add', 'Bit.xor'])
        again = f'{name}(b, Bit.add(o, {step}), stop, {mix}(acc, {value[0]}), {next_x[0]})'
        if self.stores:
            at, v, size, p = self.index(scope), self.leaf('u64', scope), rng.choice([1, 4, 8]), self.fresh()
            store = at[1], v[1], size
            bind, p = (f'let {p} := {at[0]};\n  ', p) if rng.random() < .6 else ('', at[0])
            again = (f'{bind}if byteLen(b) >= {size} && {p} <= byteLen(b) - {size} then\n    let u := byteSet'
                     f'{SUFFIX[size]}(b, {p}, {v[0]});\n    {again}\n  else {name}(b, Bit.add(o, {step}), stop, acc, x)')
        words = [rng.choice([rng.randrange(64), rng.randrange(64), rng.getrandbits(32)]) for _ in range(16)]
        data = b''.join(w.to_bytes(4, 'little') for w in words)
        text = (f'partial def {name}(b: {"MutBytes" if store else "Bytes"}, o: u64, stop: u64, acc: u64, x: u64) : u64 :=\n'
                f'  if o >= stop then acc else\n{body}  {again}\n'
                f'partial def s{name}(stop: u64, acc: u64, x: u64) : u64 :=\n  let b0 := byteBuf(64);\n')
        text += ''.join(f'  let b{i + 1} := byteBufSet64(b{i}, {i}, {int.from_bytes(data[8 * i:8 * i + 8], "little")});\n' for i in range(8))
        text += f'  let r0 := {name}({"byteBufMutBytes" if store else "byteBufBytes"}(b8), 0, stop, acc, x);\n'
        text += ''.join(f'  let r{i + 1} := Bit.add(Bit.mul(r{i}, 31), byteBufGet64(b8, {i}));\n' for i in range(8)) + '  r8\n'

        def run(stop, acc, x):
            env = {'b': bytearray(data), 'o': 0, 'acc': acc, 'x': x}
            while env['o'] < stop:
                for q, load in binds:
                    env[q] = load(env)
                more = {'o': env['o'] + step}
                if store:
                    at, size = store[0](env), store[2]
                    if at > 64 - size:
                        env.update(more)
                        continue
                    env['b'][at:at + size] = (store[1](env) & 2**(8 * size) - 1).to_bytes(size, 'little')
                more.update(acc=ARITHMETIC[mix](env['acc'], value[1](env)) & MASK, x=next_x[1](env))
                env.update(more)
            r = env['acc']
            for i in range(8):
                r = r * 31 + int.from_bytes(env['b'][8 * i:8 * i + 8], 'little') & MASK
            return r
        return text, run

    def scans(self, count):
        self.helpers = []
        source = LOADS
        for size in (1, 4, 8):
            for level in range(3):
                k, name = self.rng.choice(OFFSETS), f'next{8 * size}x{level}'
                source += f'def {name}(b: Bytes, q: u64) : u64 := load{8 * size}(b, Bit.add(q, {k}))\n'
                self.helpers.append((name, lambda i, k=k: i + k & MASK, size))
        want = []
        for n in range(count):
            text, run = self.scan(f'scan{n}')
            source += text
            for _ in range(6):
                args = self.rng.choice([0, 1, 5, 16, 60, 64]), self.rng.choice(WORDS), self.rng.choice(WORDS[:8] + [self.rng.randrange(64)])
                source += f'#eval sscan{n}({", ".join(map(str, args))})\n'
                want.append(str(run(*args)))
        return source, want

    def function(self, depth):
        rng, name = self.rng, f'f{len(self.functions)}'
        kinds = [rng.choice(['u64', 'u64', 'u64', 'bool']) for _ in range(rng.randint(0, 7))]
        kind = rng.choice(['u64', 'u64', 'bool'])
        memory = rng.random() < .4
        scope = [(f'p{i}', k) for i, k in enumerate(kinds)]
        names = [n for n, _ in scope]
        scope += [('m', 'MutBytes')] * memory
        head = ', '.join(['m: MutBytes'] * memory + [f'{n}: {k}' for n, k in zip(names, kinds)])
        need = '\n  requires byteLen(m) = 8' if memory else ''
        shape = rng.random()
        if shape < .5 or not kinds:  # straight-line body
            body = self.expr(kind, scope, depth)
            text = f'partial def {name}({head}) : {kind}{need} :=\n  {body[0]}\n'
            run = lambda m, *args: body[1]({**dict(zip(names, args)), 'm': m})
        else:  # a self-tail loop; the arguments permute and mix the parameters
            owner = rng.choice([None, None, 'Buffer', 'ByteBuf'])
            inner = scope + [('n', 'u64'), ('text', 'Bytes')]
            stop = self.expr('bool', inner, depth - 2)
            steps = [[self.leaf(k, inner) if rng.random() < .5 else self.expr(k, inner, depth - 2) for k in kinds]
                     for _ in range(2)]
            choose, last = self.expr('bool', inner, depth - 3), self.expr(kind, inner, depth - 2)
            store = self.expr('u64', inner, depth - 3)
            new, length, get, put = {'Buffer': ('buffer', 'len', 'get', 'set'), None: ('', '', '', '')}.get(
                owner, ('byteBuf', 'byteBufLen', 'byteBufGet', 'byteBufSet'))
            guard, own, end = 'n = 0', '', last[0]
            if owner:
                guard = f'n = 0 || n >= {length}(b)'
                own = f'{put}(b, n, Bit.and({store[0]}, 255)), '
                word = f'(if 3 < {length}(b) then {get}(b, 3) else 0)'
                end = f'{word} = 7' if kind == 'bool' else f'Bit.add({last[0]}, {word})'
                end = f'(let r := {end}; let d := {"drop(b)" if owner == "Buffer" else "byteBufDrop(b)"}; r)'
            calls = [f'{name}l(n - 1, text, {own}{", ".join(["m"] * memory + [a[0] for a in step])})' for step in steps]
            text = (f'partial def {name}l(n: u64, text: Bytes, {f"b: {owner}, " if owner else ""}{head}) : {kind}{need} :=\n'
                    f'  if {guard} || {stop[0]} then {end} else\n  if {choose[0]} then {calls[0]} else {calls[1]}\n'
                    f'partial def {name}({head}) : {kind}{need} := {name}l(6, lit("{TEXT.decode()}"), '
                    f'{new + "(8), " if owner else ""}{", ".join(["m"] * memory + names)})\n')
            if len(kinds) + memory > (5 if owner else 6):
                return self.function(depth)

            def run(m, *args):
                env, data = {**dict(zip(names, args)), 'n': 6, 'm': m}, bytearray(8)
                while env['n'] and not stop[1](env):
                    step = steps[0] if choose[1](env) else steps[1]
                    if owner:
                        data[env['n']] = store[1](env) & 255
                    env = {**dict(zip(names, [a[1](env) for a in step])), 'n': env['n'] - 1, 'm': m}
                if not owner:
                    return last[1](env)
                return data[3] == 7 if kind == 'bool' else (last[1](env) + data[3]) & MASK
        self.functions.append((name, kinds, kind, run, memory))
        return text

    def word(self, scope, depth, helpers):
        """An expression without boolean values, which the register loop passes mostly refuse."""
        rng, pick = self.rng, self.rng.random()
        if depth <= 0 or pick < .1:
            return self.leaf('u64', scope if rng.random() < .85 else [])
        sub = [self.word(scope, depth - 1, helpers) for _ in range(4)]
        a, b = sub[0][1], sub[1][1]
        if pick < .15:
            return self.divide(sub[0], sub[1])
        if pick < .4:
            op = rng.choice(list(ARITHMETIC))
            return f'{op}({sub[0][0]}, {sub[1][0]})', lambda env: ARITHMETIC[op](a(env), b(env)) & MASK
        if pick < .65:
            size = rng.choice([1, 1, 1, 4, 8])
            mask, name, i = 8 - size, SUFFIX[size], self.leaf('u64', scope)
            at = f'Bit.and({i[0]}, {mask})' if mask else '0'
            if pick < .53:
                return f'byteGet{name}(m, {at})', lambda env: int.from_bytes(env['m'][(k := i[1](env) & mask):k + size], 'little')
            limit = 2**(8 * size) - 1

            def store(env):
                k = i[1](env) & mask
                value = a(env) & limit
                env['m'][k:k + size] = value.to_bytes(size, 'little')
                return value
            value = f'Bit.and({sub[0][0]}, 255)' if size == 1 else sub[0][0]
            return f'byteSet{name}(m, {at}, {value})', store
        if pick < .8 and helpers:
            name, kinds, _, run, _ = rng.choice(helpers)
            args = sub[:len(kinds)]
            return f'{name}({", ".join(["m"] + [x[0] for x in args])})', lambda env: run(env['m'], *[x[1](env) for x in args])
        if pick < .92:
            op, c, d = rng.choice(list(COMPARE)), sub[2][1], sub[3][1]
            return (f'(if {sub[0][0]} {op} {sub[1][0]} then {sub[2][0]} else {sub[3][0]})',
                    lambda env: c(env) if COMPARE[op](a(env), b(env)) else d(env))
        name = self.fresh()
        c = self.word(scope + [(name, 'u64')] * 2, depth - 1, helpers)
        return f'(let {name} := {sub[0][0]}; {c[0]})', lambda env: c[1]({**env, name: a(env)})

    def effects(self, count):
        """Small loops whose operands write memory, themselves or in helpers of every size."""
        source, helpers, loops = '', [], []
        for depth in (1, 2, 2, 5):  # the last one is mostly too large to be copied into its callers
            name, names = f'h{len(helpers)}', [f'p{i}' for i in range(self.rng.randint(0, 2))]
            body = self.word([(n, 'u64') for n in names], depth, helpers)
            head = ', '.join(['m: MutBytes'] + [f'{n}: u64' for n in names])
            i = self.rng.randrange(4)
            source += (f'partial def {name}({head}) : u64\n  requires byteLen(m) = 8 :=\n  let r := {body[0]};\n'
                       f'  Bit.add(r, byteSet(m, {i}, Bit.and(Bit.add(r, 1), 255)))\n')

            def helper(m, *args, names=names, body=body, i=i):
                r = body[1]({**dict(zip(names, args)), 'm': m})
                m[i] = r + 1 & 255
                return r + m[i] & MASK
            helpers.append((name, ['u64'] * len(names), 'u64', helper, True))
        for i in range(count):
            name, names = f'e{i}', ['p0', 'p1', 'p2'][:self.rng.randint(1, 3)]
            scope = [(n, 'u64') for n in ['n', *names]]
            q, last = self.word(scope, 2, helpers), self.word(scope, 1, helpers)
            inner = scope + [('q', 'u64')] * 2
            op, x, y = self.rng.choice(list(COMPARE)), self.word(inner, 1, helpers), self.word(inner, 1, helpers)
            steps = [[self.word(inner, self.rng.choice([0, 1, 2, 3]), helpers) for _ in names] for _ in range(2)]
            calls = [f'{name}(n - 1, m, {", ".join(a[0] for a in step)})' for step in steps]
            head = f'm: MutBytes, {", ".join(f"{n}: u64" for n in names)}'
            source += (f'partial def {name}(n: u64, {head}) : u64\n  requires byteLen(m) = 8 :=\n'
                       f'  if n = 0 then {last[0]} else\n  let q := {q[0]};\n  if {x[0]} {op} {y[0]} then {calls[0]} else {calls[1]}\n'
                       f'partial def r{name}({head}) : u64\n  requires byteLen(m) = 8 := {name}(9, m, {", ".join(names)})\n')

            def run(m, *args, names=names, q=q, op=op, x=x, y=y, last=last, steps=steps):
                env = {**dict(zip(names, args)), 'n': 9, 'm': m}
                while env['n']:
                    env['q'] = q[1](env)
                    step = steps[0] if COMPARE[op](x[1](env), y[1](env)) else steps[1]
                    env = {**dict(zip(names, [a[1](env) for a in step])), 'n': env['n'] - 1, 'm': m}
                return last[1](env)
            loops.append((f'r{name}', ['u64'] * len(names), 'u64', run, True))
        return source, loops

    def crowded(self, count):
        """Loops with many live variables and calls of a function that is too large to be copied into them."""
        rng, source, loops = self.rng, '', []
        for i in range(count):
            name, names = f'c{i}', ['p0', 'p1', 'p2', 'p3'][:rng.randint(1, 4)]
            scope, size, lets = [(n, 'u64') for n in ['n', *names]], rng.randint(1, 2), []

            def value(depth):
                kind = rng.random()
                if depth <= 0 or kind < .3:
                    return self.leaf('u64', scope)
                a, b, c, d = (value(depth - 1) for _ in range(4))
                op = rng.choice(list(ARITHMETIC if kind < .85 else COMPARE))
                if kind < .4:
                    return self.divide(a, b)
                if kind < .85:
                    return f'{op}({a[0]}, {b[0]})', lambda env: ARITHMETIC[op](a[1](env), b[1](env)) & MASK
                return (f'(if {a[0]} {op} {b[0]} then {c[0]} else {d[0]})',
                        lambda env: c[1](env) if COMPARE[op](a[1](env), b[1](env)) else d[1](env))

            def arm(calls):
                if rng.random() > calls:
                    return value(1)
                args = [value(1) for _ in range(6)]
                return f'mix({", ".join(a[0] for a in args)})', lambda env: mix(*[a[1](env) for a in args])
            for j in range(rng.randint(1, 6)):
                x = value(size)
                if rng.random() < .45:
                    op, a, b, c, d = rng.choice(list(COMPARE)), value(1), value(1), arm(1), arm(.4)
                    if rng.random() < .5:
                        c, d = d, c
                    x = (f'if {a[0]} {op} {b[0]} then {c[0]} else {d[0]}',
                         lambda env, op=op, a=a, b=b, c=c, d=d: (c if COMPARE[op](a[1](env), b[1](env)) else d)[1](env))
                lets.append((f'v{j}', x))
                scope.append((f'v{j}', 'u64'))
            pairs = [(n, rng.choice(scope)[0]) for n in names[1:]]
            total = names[0]
            for v, _ in lets:
                total = f'Bit.xor(Bit.add({total}, 1), {v})'
            steps = [total, *(f'Bit.add({n}, {v})' for n, v in pairs)]
            head = ', '.join(f'{n}: u64' for n in names)
            source += (f'partial def {name}l(n: u64, {head}) : u64 :=\n  if n = 0 then {names[0]} else\n'
                       + ''.join(f'  let {v} := {x[0]};\n' for v, x in lets) + f'  {name}l(n - 1, {", ".join(steps)})\n'
                       f'partial def {name}({head}) : u64 := {name}l(9, {", ".join(names)})\n')

            def run(m, *args, names=names, lets=lets, pairs=pairs):
                env = {**dict(zip(names, args)), 'n': 9}
                while env['n']:
                    for v, x in lets:
                        env[v] = x[1](env)
                    a = env[names[0]]
                    for v, _ in lets:
                        a = (a + 1 & MASK) ^ env[v]
                    env = {**{n: env[n] + env[v] & MASK for n, v in pairs}, names[0]: a, 'n': env['n'] - 1}
                return env[names[0]]
            loops.append((name, ['u64'] * len(names), 'u64', run, False))
        return source, loops

    def registers(self, count):
        """Functions of one to six words without calls or memory: most run without a frame, in the registers of
        their parameters. #eval calls them directly."""
        rng, source, functions = self.rng, '', []

        def value(scope, depth):
            pick = rng.random()
            if depth <= 0 or pick < .1:
                return self.leaf('u64', scope)
            a, b = value(scope, depth - 1), value(scope, rng.choice([0, 0, 1, depth - 1]))
            if pick < .5:
                op = rng.choice(list(ARITHMETIC))
                return f'{op}({a[0]}, {b[0]})', lambda env: ARITHMETIC[op](a[1](env), b[1](env)) & MASK
            if pick < .75:
                return self.shift(a, b)
            if pick < .78:
                return self.divide(a, b)
            if pick < .8:
                n = rng.choice([1, 3, 10, 256, 2**32])
                return f'({a[0]} % {n})', lambda env: a[1](env) % n
            if pick < .9:
                op, c, d = rng.choice(list(COMPARE)), value(scope, 1), value(scope, 1)
                return (f'(if {a[0]} {op} {b[0]} then {c[0]} else {d[0]})',
                        lambda env: c[1](env) if COMPARE[op](a[1](env), b[1](env)) else d[1](env))
            name = self.fresh()
            c = value(scope + [(name, 'u64')] * 2, depth - 1)
            return f'(let {name} := {a[0]}; {c[0]})', lambda env: c[1]({**env, name: a[1](env)})
        for i in range(count):
            name, names = f'r{i}', [f'p{k}' for k in range(rng.randint(1, 6))]
            body = value([(n, 'u64') for n in names], rng.choice([3, 4, 5, 6]))
            # Every parameter is read again after the rest.
            for n in names:
                body = f'Bit.add(Bit.mul({body[0]}, 3), {n})', lambda env, x=body[1], n=n: x(env) * 3 + env[n] & MASK
            source += f'partial def {name}({", ".join(f"{n}: u64" for n in names)}) : u64 :=\n  {body[0]}\n'
            functions.append((name, ['u64'] * len(names), 'u64', lambda m, *args, names=names, body=body: body[1](dict(zip(names, args))), False))
        return source, functions

    def start(self, name, kinds, kind):
        """A wrapper that #eval can call: its result depends on every byte that `name` leaves behind."""
        head, args = ', '.join(f'p{i}: {k}' for i, k in enumerate(kinds)), ''.join(f', p{i}' for i in range(len(kinds)))
        word = f'(if {name}(byteBufMutBytes(b){args}) then 1 else 0)' if kind == 'bool' else f'{name}(byteBufMutBytes(b){args})'
        return (f'partial def t{name}({head}) : u64 :=\n  let b := byteBufSet64(byteBuf(8), 0, 1234567890123456789);\n'
                f'  let r := {word}; Bit.xor(r, byteBufGet64(b, 0))\n')

    def program(self, count=5, depth=5):
        source, want = self.scans(6)
        text, loops = self.effects(8)
        source += text
        for _ in range(count):
            source += self.function(depth)
        text, more = self.crowded(8)
        source += MIX + text
        text, small = self.registers(12)
        source += text
        self.functions += loops + more + small
        for name, kinds, kind, run, memory in self.functions:
            source += self.start(name, kinds, kind) if memory else ''
            for _ in range(6):
                args = [self.rng.choice(WORDS + [self.rng.getrandbits(64)]) if k == 'u64' else self.rng.random() < .5
                        for k in kinds]
                source += f'#eval {"t" * memory}{name}({", ".join(str(a).lower() for a in args)})\n'
                m = bytearray((1234567890123456789).to_bytes(8, 'little'))
                value = run(m, *args)
                want.append(str(int(value) ^ int.from_bytes(m, 'little') if memory else value).lower())
        return source, want


# An offset that a helper receives as base + constant, tested in its guard and used by its loads. A loop
# pass once added the constant twice: to the register for the guard and again in the address of the load.
# Of two constants it took the small one for the displacement and for the base as well.
MOVED = LOADS + """def pair(b: Bytes, o: u64) : u64 :=
  if byteLen(b) >= 12 && o <= byteLen(b) - 12 then Bit.xor(byteGet32(b, o), byteGet64(b, Bit.add(o, 4))) else 303
def next(b: Bytes, q: u64) : u64 := load32(b, Bit.add(q, 8))
def afterNext(b: Bytes, q: u64) : u64 := next(b, Bit.add(q, 4))
"""


def moved_offsets():
    """The program and its expected output. Byte i of the buffer is i, except that the first word is 7."""
    data = (7).to_bytes(4, 'little') + bytes(range(4, 64))

    def get(at, size, miss):
        return int.from_bytes(data[at:at + size], 'little') if (at := at & MASK) <= 64 - size else miss

    def pair(at):
        return get(at, 4, 0) ^ get(at + 4, 8, 0) if at & MASK <= 52 else 303
    cases = [('next(b, q)', lambda q, x: get(q + 8, 4, 301)), ('afterNext(b, q)', lambda q, x: get(q + 12, 4, 301)),
             ('pair(b, Bit.add(q, 8))', lambda q, x: pair(q + 8)), ('pair(b, Bit.sub(q, 4))', lambda q, x: pair(q - 4))]
    for size, miss in ((1, 300), (4, 301), (8, 302)):
        load = f'load{8 * size}'
        for k in (1, 8, 127, 128, 2**31, MASK - 3, MASK - 127, MASK - 128):
            cases.append((f'{load}(b, Bit.add(x, {k}))', lambda q, x, k=k, size=size, miss=miss: get(x + k, size, miss)))
        for a, k in ((2, MASK), (8, MASK - 3), (3, 2)):
            cases.append((f'{load}(b, Bit.add({a}, {k}))', lambda q, x, at=a + k, size=size, miss=miss: get(at, size, miss)))
        for scaled in ('Bit.mul(q, 8)', 'Bit.shl(q, 3)', 'Bit.mul(8, q)'):
            cases.append((f'{load}(b, Bit.sub({scaled}, 40))', lambda q, x, size=size, miss=miss: get(8 * q - 40, size, miss)))
            cases.append((f'{load}(b, Bit.add({scaled}, 1))', lambda q, x, size=size, miss=miss: get(8 * q + 1, size, miss)))
    source, want = MOVED, []
    fill = ''.join(f'  let b{i + 1} := byteBufSet64(b{i}, {i}, {int.from_bytes(data[8 * i:8 * i + 8], "little")});\n' for i in range(8))
    for n, (text, value) in enumerate(cases):
        source += (f'partial def sum{n}(b: Bytes, o: u64, stop: u64, x: u64, acc: u64) : u64 :=\n  if o >= stop then acc else\n'
                   f'  let q := load32(b, o);\n  sum{n}(b, Bit.add(o, 4), stop, x, Bit.add(acc, if q = 7 then {text} else 1))\n'
                   f'partial def run{n}(x: u64) : u64 :=\n  let b0 := byteBuf(64);\n{fill}  sum{n}(byteBufBytes(b8), 0, 8, x, 0)\n')
        for x in {0, 7, *(20 - k & MASK for k in (127, 128, 2**31, MASK - 3, MASK - 127, MASK - 128) if str(k) in text)}:
            source += f'#eval run{n}({x})\n'
            want.append(str(value(7, x) + 1 & MASK))
    return source, want


def connectives():
    """Truth tables of two nested connectives, negated or not, as a condition and as a value."""
    ops = {'&&': lambda a, b: a and b, '||': lambda a, b: a or b, '->': lambda a, b: not a or b}
    source, want = '', []
    for n, (outer, inner, left, flip) in enumerate(itertools.product(ops, ops, (True, False), range(8))):
        inside = f'(x > 3 {inner} y < 3)'
        inside, other = ('!' if flip & 1 else '') + inside, ('!' if flip & 2 else '') + '(z = 3)'
        text = ('!' if flip & 4 else '') + (f'({inside} {outer} {other})' if left else f'({other} {outer} {inside})')
        source += f'def if{n}(x: u64, y: u64, z: u64) : u64 := if {text} then 1 else 0\n'
        source += f'def is{n}(x: u64, y: u64, z: u64) : bool := {text}\n'
        source += f'def all{n}(k: u64) : u64 :=\n'
        for i in range(8):
            args = f'{4 - (i & 1)}, {2 + (i >> 1 & 1)}, {3 + (i >> 2 & 1)}'
            source += f'  let k{i} := Bit.add(Bit.mul({f"k{i - 1}" if i else "k"}, 4), if{n}({args}) + (if is{n}({args}) then 2 else 0));\n'
        source += f'  k7\n#eval all{n}(0)\n'
        k = 0
        for i in range(8):
            a, b = ops[inner](not i & 1, not i & 2) != bool(flip & 1), (not i & 4) != bool(flip & 2)
            k = 4 * k + 3 * (ops[outer](*((a, b) if left else (b, a))) != bool(flip & 4))
        want.append(str(k))
    return source, want


# A let keeps its value when the memory that it was read from changes afterwards. Address modes that scale an index
# looked through the let and computed its value again: they read the new contents, or repeated an effect.
def captured_lets():
    """Lets used as a scaled offset or as a bit after a write to what they were read from."""
    source = """partial def tick(c: MutBytes) : u64 requires byteLen(c) = 8 :=
  let x := byteGet(c, 0);
  let u := byteSet(c, 0, Bit.add(x, 1));
  x
"""
    want, n = [], 0
    data = [0x0102030405060708 * (i + 1) for i in range(8)]
    fill = ''.join(f'  let b{i + 1} := byteBufSet64(b{i}, {i}, {w});\n' for i, w in enumerate(data))
    values = {'byteGet(c, 0)': lambda v: v, 'Bit.and(byteGet(c, 0), 3)': lambda v: v & 3, 'tick(c)': lambda v: v, 'q': lambda v: v}
    scales = {'Bit.mul({}, 8)': lambda v: 8 * v, 'Bit.shl({}, 3)': lambda v: 8 * v, 'Bit.mul(Bit.sub({}, 1), 8)': lambda v: 8 * v - 8,
              'Bit.mul({}, 4)': lambda v: 4 * v}
    accesses = {'byteGet64(s, off)': (8, False), 'byteGet32(s, off)': (4, False), 'byteSet64(s, off, k)': (8, True),
                'byteSet32(s, off, k)': (4, True)}

    def add(params, body, args, run):
        """f runs body on 64 bytes s, whose words are data, and 8 bytes c, which start with 2."""
        nonlocal source, n
        source += (f'partial def f{n}(s: MutBytes, c: MutBytes{params}) : u64 requires byteLen(c) = 8 :=\n{body}'
                   f'partial def g{n}() : u64 :=\n  let b0 := byteBuf(64);\n{fill}  let d := byteBufSet64(byteBuf(8), 0, 2);\n'
                   f'  if byteBufLen(d) = 8 then f{n}(byteBufMutBytes(b8), byteBufMutBytes(d){args}) else 5\n#eval g{n}()\n')
        want.append(str(run(bytearray(b''.join(w.to_bytes(8, 'little') for w in data)), bytearray([2])) & MASK))
        n += 1

    for value, scale, access, loop in itertools.product(values, scales, accesses, (False, True)):
        (size, store), rounds = accesses[access], 3 if loop else 1

        def run(s, c, value=value, scale=scale, size=size, store=store, rounds=rounds):
            k = 0
            for _ in range(rounds):
                q = c[0]
                off, c[0] = scales[scale](values[value](q)) & MASK, q + 1 + (value == 'tick(c)')
                if off > 56:
                    got = 999
                elif store:
                    got = k & 256**size - 1
                    s[off:off + size] = got.to_bytes(size, 'little')
                else:
                    got = int.from_bytes(s[off:off + size], 'little')
                w = q ^ 21
                k = 31 * k + got + w * (w + 1) & MASK
            return k
        add(', i: u64, k: u64' if loop else ', k: u64',
            ('  if i = 0 then k else\n' if loop else '') + '  let q := byteGet(c, 0);\n  let w := Bit.xor(q, 21);\n'
            f'  let off := {scale.format(value)};\n  let u := byteSet(c, 0, Bit.add(byteGet(c, 0), 1));\n'
            '  let x := Bit.add(w, 1);\n  let y := Bit.mul(w, x);\n'
            f'  let r := if byteLen(s) >= 8 && off <= byteLen(s) - 8 then {access} else 999;\n  '
            + (f'f{n}(s, c, i - 1, ' if loop else '(') + 'Bit.add(Bit.add(Bit.mul(k, 31), r), y))\n', ', 3, 0' if loop else ', 0', run)
    for shift, named, setting in itertools.product(('{} / 8', 'Bit.shr({}, 3)'), (False, True), (False, True)):
        def run(s, c, setting=setting):
            k = 0
            for j in range(90, 0, -1):
                b = s[j // 8]
                s[j // 8] = b ^ 255
                if setting:
                    s[j // 8] = b | 1 << j % 8
                k = 3 * k + (s[j // 8] if setting else b >> j % 8 & 1) & MASK
            return k
        bit = 'm' if named else 'Bit.and(j, 7)'
        add(', j: u64, k: u64',
            f'  if j = 0 then k else\n  let i := {shift.format("j")};\n  if i >= byteLen(s) then 999 else\n'
            + ('  let m := Bit.and(j, 7);\n' if named else '') + '  let b := byteGet(s, i);\n  let u := byteSet(s, i, Bit.xor(b, 255));\n'
            + (f'  let r := byteSet(s, i, Bit.or(b, Bit.shl(1, {bit})));\n' if setting else f'  let r := Bit.and(Bit.shr(b, {bit}), 1);\n')
            + f'  f{n}(s, c, j - 1, Bit.add(Bit.mul(k, 3), r))\n', ', 90, 0', run)
    return source, want


def constants():
    """Helpers with constant arguments: the compiler computes these results itself."""
    big = 2**63 + 5
    pairs = [(4, 5), (5, 5), (6, 5), (0, 1), (big, 5), (5, big), (big, big), (MASK, 1)]
    ops = {'<': lambda a, b: a < b, '<=': lambda a, b: a <= b, '>': lambda a, b: a > b, '>=': lambda a, b: a >= b,
           '=': lambda a, b: a == b, '!=': lambda a, b: a != b,
           'Bit.add': lambda a, b: a + b, 'Bit.sub': lambda a, b: a - b, 'Bit.mul': lambda a, b: a * b,
           'Bit.and': lambda a, b: a & b, 'Bit.or': lambda a, b: a | b, 'Bit.xor': lambda a, b: a ^ b,
           '/': lambda a, b: a // b, '%': lambda a, b: a % b}
    source, want = '', []
    for n, (op, f) in enumerate(ops.items()):
        needs = ' requires y > 0' if op in '/%' else ''
        body = f'{op}(x, y)' if op.startswith('Bit') else f'x {op} y' if needs else f'if x {op} y then 1 else 0'
        source += f'def c{n}(x: u64, y: u64) : u64{needs} := {body}\ndef cs{n}(k: u64) : u64 :=\n'
        k = 0
        for i, (x, y) in enumerate(pairs):
            source += f'  let k{i} := Bit.add(Bit.mul({f"k{i - 1}" if i else "k"}, 3), c{n}({x}, {y}));\n'
            k = 3 * k + (int(f(x, y)) & MASK) & MASK
        source += f'  k{len(pairs) - 1}\n#eval cs{n}(0)\n'
        want.append(str(k))
    return source, want


def divisions():
    """Operands on both sides of 2**32 in every combination: x64 divides in 32 bits if both are below it. Once in a
    function without a loop, once in a loop, and once in a loop whose other variables fill the registers of DIV."""
    source = """def one(a: u64, b: u64) : u64 := if b = 0 then 0 else Bit.add(Bit.mul(a / b, 31), a % b)
partial def loop(n: u64, a: u64, b: u64, r: u64) : u64 :=
  if n = 0 || b = 0 then r else loop(n - 1, a, b, Bit.add(Bit.mul(Bit.add(Bit.mul(r, 3), a / b), 31), Bit.add(a, n) % b))
partial def full(n: u64, a: u64, b: u64, c: u64, d: u64, e: u64, f: u64) : u64 :=
  if n = 0 || b = 0 then Bit.add(Bit.mul(Bit.add(Bit.mul(Bit.add(Bit.mul(c, 3), d), 3), e), 3), f) else
  let q := a / b; let r := Bit.add(a, c) % b; full(n - 1, a, b, Bit.add(d, q), Bit.add(e, r), Bit.xor(f, q), Bit.add(c, r))
"""
    want = []
    for a in (0, 7, 2**31, 2**32 - 1, 2**32, 2**32 + 7, 2**63 + 9, MASK):
        for b in (1, 5, 2**32 - 1, 2**32, 2**32 + 1, 2**33 + 5, MASK):
            r = 1
            for n in range(5, 0, -1):
                r = (r * 3 + a // b) * 31 + (a + n & MASK) % b & MASK
            c, d, e, f = 1, 2, 3, 4
            for _ in range(5):
                q, m = a // b, (a + c & MASK) % b
                c, d, e, f = d + q & MASK, e + m & MASK, f ^ q, c + m & MASK
            source += f'#eval one({a}, {b})\n#eval loop(5, {a}, {b}, 1)\n#eval full(5, {a}, {b}, 1, 2, 3, 4)\n'
            want += [str(a // b * 31 + a % b & MASK), str(r), str(((c * 3 + d) * 3 + e) * 3 + f & MASK)]
    # A literal power of two takes a different path in a register loop. A shift
    # by zero must leave the input intact, and the top bit is unsigned.
    for shift in range(64):
        d = 1 << shift
        source += (f'partial def div{shift}(n: u64, x: u64) : u64 :=\n'
                   f'  if n = 0 then x else div{shift}(n - 1, x / {d})\n')
        for x in (d - 1, d, d + 1, MASK):
            for n in (1, 2):
                source += f'#eval div{shift}({n}, {x})\n'
                want.append(str(x // (d ** n)))
    return source, want


def addresses():
    """Loads and stores at x * scale + k and x * scale - k around the limits of an 8-bit displacement, with the offset
    written out or in a let; and offsets in a let whose own operand is dead, so that its register has another value.
    The bytes do not repeat after 256: a displacement with the wrong sign is off by that much."""
    source = """partial def fill(b: MutBytes, i: u64) : u64 :=
  if i >= byteLen(b) then i else let w := byteSet(b, i, Bit.and(Bit.shr(Bit.mul(Bit.add(i, 3), 40503), 7), 255)); fill(b, i + 1)
"""
    want, n, zero = [], 0, bytes((i + 3) * 40503 >> 7 & 255 for i in range(1024))
    for size, scale in ((1, 1), (4, 1), (4, 4), (4, 8), (8, 4), (8, 8)):
        for k in (1, 4, 8, 127, 128, 129, 136, -1, -4, -8, -127, -128, -129, -136):
            for named in (False, True):
                x = 'i' if scale == 1 else f'Bit.mul(i, {scale})' if n % 2 else f'Bit.shl(i, {scale.bit_length() - 1})'
                at, name = f'Bit.{"add" if k > 0 else "sub"}({x}, {abs(k)})', SUFFIX[size]
                use = 'at' if named else at
                source += (f'partial def a{n}(b: MutBytes, i: u64, stop: u64, acc: u64) : u64 :=\n  if i >= stop then acc else\n'
                           + (f'  let at := {at};\n' if named else '')
                           + f'  if byteLen(b) >= {size} && {use} <= byteLen(b) - {size} then\n'
                           f'    let v := byteGet{name}(b, {use});\n    let w := byteSet{name}(b, {use}, Bit.and(Bit.add(v, i), {2**(8 * size) - 1}));\n'
                           f'    a{n}(b, i + 1, stop, Bit.add(Bit.mul(acc, 31), v))\n  else a{n}(b, i + 1, stop, Bit.add(acc, 1))\n'
                           f'partial def s{n}() : u64 := let b := byteBuf(1024); let f := fill(byteBufMutBytes(b), 0); '
                           f'let r := a{n}(byteBufMutBytes(b), 0, 40, 1); a{n}(byteBufMutBytes(b), 0, 40, r)\n#eval s{n}()\n')
                data, acc = bytearray(zero), 1
                for i in [*range(40)] * 2:
                    o = i * scale + k & MASK
                    if o > 1024 - size:
                        acc = acc + 1 & MASK
                        continue
                    v = int.from_bytes(data[o:o + size], 'little')
                    data[o:o + size] = (v + i & 2**(8 * size) - 1).to_bytes(size, 'little')
                    acc = acc * 31 + v & MASK
                want.append(str(acc))
                n += 1
    for size, scale in ((4, 4), (8, 8), (1, 1)):
        for lets in (2, 4, 6):
            ys = [f'y{j}' for j in range(lets)]
            total = 'v'
            for y in ys:
                total = f'Bit.xor(Bit.mul({total}, 3), {y})'
            source += (f'partial def d{n}(b: Bytes, i: u64, stop: u64, acc: u64) : u64 :=\n  if i >= stop then acc else\n'
                       f'  let x := Bit.and(Bit.mul(acc, 5), 31);\n  let at := Bit.add(Bit.mul(x, {scale}), 8);\n'
                       + ''.join(f'  let {y} := Bit.add(Bit.mul({"acc" if j == 0 else ys[j - 1]}, 7), i);\n' for j, y in enumerate(ys))
                       + f'  let v := if byteLen(b) >= {size} && at <= byteLen(b) - {size} then byteGet{SUFFIX[size]}(b, at) else 9;\n'
                       f'  d{n}(b, i + 1, stop, {total})\n'
                       f'partial def s{n}() : u64 := let b := byteBuf(1024); let f := fill(byteBufMutBytes(b), 0); d{n}(byteBufBytes(b), 0, 50, 1)\n#eval s{n}()\n')
            acc = 1
            for i in range(50):
                o, y, values = (acc * 5 & 31) * scale + 8, acc, []
                for _ in ys:
                    y = y * 7 + i & MASK
                    values.append(y)
                acc = int.from_bytes(zero[o:o + size], 'little')
                for y in values:
                    acc = acc * 3 & MASK ^ y
            want.append(str(acc))
            n += 1
    return source, want


def masks():
    """Every word that ARM64 has as an immediate operand, and for each third one a neighbour, which mostly is none."""
    words = []
    for size in (2, 4, 8, 16, 32, 64):
        for ones in range(1, size):
            for turn in range(size):
                run = (1 << ones) - 1
                element = (run >> turn | run << size - turn) & (1 << size) - 1
                words.append(sum(element << place for place in range(0, 64, size)))
    assert len(set(words)) == 5334
    source, want, start = 'def mix(v: u64, x: u64) : u64 := Bit.add(Bit.mul(v, 31), x)\n', [], 0x0123456789ABCDEF
    ops = [('and', lambda a, b: a & b), ('or', lambda a, b: a | b), ('xor', lambda a, b: a ^ b)]
    for first in range(0, len(words), 127):
        source += f'partial def m{first}(n: u64, x: u64, v0: u64) : u64 := if n = 0 then v0 else\n'
        value, tests = 1, []
        for i, word in enumerate(words[first:first + 127]):
            tests += [(*ops[i % 3], w) for w in ([word, word ^ 1 << i % 64] if i % 3 == first % 3 else [word])]
        for i, (name, op, word) in enumerate(tests):
            source += f'  let v{i + 1} := mix(v{i}, Bit.{name}(x, {word}));\n'
            value = value * 31 + op(start, word) & MASK
        source += f'  m{first}(n - 1, x, v{len(tests)})\n#eval m{first}(1, {start}, 1)\n'
        want.append(str(value))
    return source, want


# The ARM64 loop pass keeps a product a*7 for later in a register. It must forget it when a gets a new value.
PRODUCTS = """partial def mix(a: u64, b: u64) : u64 := Bit.add(Bit.mul(a, 7), b)
partial def products(n: u64, a: u64, b: u64, c: u64, d: u64, e: u64, f: u64, g: u64) : u64 :=
  if n = 0 then mix(mix(mix(mix(mix(mix(mix(mix(1, n), a), b), c), d), e), f), g) else
  if d % 4 = 0 then products(n - 1, e, 255, n, f, g, e, e) else products(n - 1, e, 1099511627776, d, a, c, 2, 943)
partial def nested(n: u64, a: u64, b: u64) : u64 :=
  if n = 0 then
    let z := (let x := Bit.add(a, 1); Bit.add(Bit.mul(x, 7), x));
    let w := Bit.mul(z, 7);
    Bit.add(z, w)
  else if a % 4 = 0 then nested(n - 1, b, a) else nested(n - 1, a, b)
#eval products(1, 341122, 18446744073709551615, 100, 18446744073709551615, 3, 7, 65535)
#eval nested(3, 1, 2)
"""


def parked_products():
    """The program and its expected output."""
    a = 1
    for v in (0, 3, 2**40, MASK, 341122, 100, 2, 943):
        a = 7 * a + v & MASK
    return PRODUCTS, [str(a), str(8 * 2 + 7 * (8 * 2))]


# The ARM64 loop pass leaves out the result of a store when the store is the value of a let that nothing uses. A store
# further inside such a let still needs its result.
UNUSED = """partial def unused(m: MutBytes, n: u64, a: u64) : u64 requires byteLen(m) = 8 :=
  if n = 0 then Bit.add(a, byteGet(m, 3)) else
  let q := (let r := (let s := n; Bit.add(s, byteSet(m, 0, Bit.and(Bit.add(s, 1), 255)))); Bit.add(r, byteSet(m, 3, Bit.and(Bit.add(r, 1), 255))));
  unused(m, n - 1, a)
partial def start() : u64 :=
  let b := byteBufSet64(byteBuf(8), 0, 5);
  if byteBufLen(b) != 8 then 0 else unused(byteBufMutBytes(b), 9, 1)
#eval start()
"""


def unused_store():
    """The program and its expected output: in the last round r is 1 + 2, and byte 3 becomes r + 1."""
    return UNUSED, [str(1 + (1 + 2) + 1)]


# The x64 loop pass takes the second operand of a comparison first. Here the first one must be read or called before.
ORDER = """partial def fill(m: MutBytes, v: u64) : u64 requires byteLen(m) = 8 :=
  let a := byteSet(m, 0, Bit.and(v, 255)); let b := byteSet(m, 1, a); let c := byteSet(m, 2, b); let d := byteSet(m, 3, c);
  let e := byteSet(m, 4, d); let f := byteSet(m, 5, e); let g := byteSet(m, 6, f); byteSet(m, 0, Bit.and(Bit.add(g, 1), 255))
partial def first(m: MutBytes, n: u64, a: u64) : u64 requires byteLen(m) = 8 :=
  if n = 0 then a else
  let r := if n % 2 = 0 then 7 else (if byteGet(m, 0) < fill(m, Bit.mul(n, 37)) then 1 else 2);
  first(m, n - 1, Bit.add(Bit.mul(a, 3), r))
partial def second(m: MutBytes, n: u64, a: u64) : u64 requires byteLen(m) = 8 :=
  if n = 0 then a else
  let r := if n % 2 = 0 then 7 else (if fill(m, Bit.mul(n, 37)) < byteGet(m, Bit.and(n, 3)) then 1 else 2);
  second(m, n - 1, Bit.add(Bit.mul(a, 3), r))
partial def start(k: u64) : u64 :=
  let b := byteBufSet64(byteBuf(8), 0, 5);
  if byteBufLen(b) != 8 then 0 else if k = 0 then first(byteBufMutBytes(b), 21, 1) else second(byteBufMutBytes(b), 21, 1)
#eval start(0)
#eval start(1)
"""


def operand_order():
    """The program and its expected output."""
    want = []
    for swap in (False, True):
        m, a = [5] + 7 * [0], 1

        def fill(v):
            m[:7] = 7 * [v & 255]
            m[0] = v + 1 & 255
            return m[0]
        for n in range(21, 0, -1):
            x = 7
            if n % 2:
                x = 1 if (fill(37 * n) < m[n & 3] if swap else m[0] < fill(37 * n)) else 2
            a = 3 * a + x
        want.append(str(a))
    return ORDER, want


# The x64 loop pass moves a variable to an XMM register when the arguments of a call need its general one.
# The call then brought its own result back in that XMM register.
MIX = """partial def mix(a: u64, b: u64, c: u64, d: u64, e: u64, f: u64) : u64 :=
  if a = 12345678 then mix(b, c, d, e, f, a) else
  Bit.mul(Bit.add(a, Bit.mul(Bit.add(b, Bit.mul(Bit.add(c, Bit.mul(Bit.add(d, Bit.mul(Bit.add(e, Bit.mul(f, 3)), 3)), 3)), 3)), 3)), 1000003)
"""
SPILLED = MIX + """partial def loop(n: u64, p: u64, q: u64, r: u64) : u64 :=
  if n = 0 then p else
  let a := Bit.add(p, q); let c := Bit.mul(q, r); let e := Bit.xor(a, c); let f := Bit.add(e, a);
  let b := if p < q then mix(1, 2, 3, 4, 5, f) else a;
  loop(n - 1, Bit.add(b, r), Bit.add(a, c), Bit.xor(e, Bit.add(f, r)))
#eval loop(9, 5, 1000003, 77)
#eval loop(20, 18446744073709551615, 3, 4)
"""


def mix(*args):
    r = 0
    for x in reversed(args):
        r = 3 * r + x
    return r * 1000003 & MASK


def spilled_values():
    """The program and its expected output."""
    want = []
    for n, p, q, r in ((9, 5, 1000003, 77), (20, MASK, 3, 4)):
        for _ in range(n):
            a, c = p + q & MASK, q * r & MASK
            e = a ^ c
            f = e + a & MASK
            b = mix(1, 2, 3, 4, 5, f) if p < q else a
            p, q, r = b + r & MASK, a + c & MASK, e ^ (f + r & MASK)
        want.append(str(p))
    return SPILLED, want


def helper_order():
    """An earlier length or byte read must stay ahead of a subsequent write after inlining."""
    source = """partial def pair(a: u64, b: u64) : u64 := Bit.add(Bit.mul(a, 1000), b)
partial def grow(b: ByteBuf, i: u64, s: u64) : u64 :=
  if i >= 5 || byteBufLen(b) >= 100 then let d := byteBufDrop(b); s else
  let r := pair(byteBufLen(b), (let c := byteBufPush(b, 1); let n := byteBufLen(c); let d := byteBufDrop(c); n));
  grow(byteBuf(3), i + 1, Bit.add(s, r))
def twice(c: u64) : u64 := if c > 9 && c < 20 then Bit.mul(c, c) else Bit.add(c, c)
partial def note(b: MutBytes, i: u64, x: u64) : u64 :=
  if i >= byteLen(b) then 0 else let old := byteGet(b, i); let w := byteSet(b, i, x); old
partial def scan(b: MutBytes, i: u64, s: u64) : u64 :=
  if i >= byteLen(b) then s else scan(b, i + 1, Bit.add(Bit.mul(s, 7), Bit.sub(twice(byteGet(b, i)), twice(note(b, i, 12)))))
partial def bytes(n: u64) : u64 :=
  let b := byteBuf(4); let x := note(byteBufMutBytes(b), 1, n); let r := scan(byteBufMutBytes(b), 0, 1); let d := byteBufDrop(b); r
#eval grow(byteBuf(3), 0, 0)
#eval bytes(15)
#eval bytes(200)
"""
    # Five pairs have lengths 3 and 4. In scan both operands read the same
    # old byte, so their difference vanishes and the seed becomes 7**4.
    return source, [str(5 * 3004), str(7**4), str(7**4)]


def staged_moves():
    """Cross the ABI register limit with a cycle, a duplicate, and an unchanged argument."""
    source = """partial def rotate(n: u64, a: u64, b: u64, c: u64, d: u64, e: u64, f: u64,
                   g: u64, h: u64, i: u64, j: u64, k: u64, l: u64) : u64 :=
  if n = 0 then
    a +% b *% 2 +% c *% 4 +% d *% 8 +% e *% 16 +% f *% 32 +%
    g *% 64 +% h *% 128 +% i *% 256 +% j *% 512 +% k *% 1024 +% l *% 2048
  else rotate(n - 1, j, a, b, d, k, l, f, d, g, c, e, a)
"""
    want = []
    for n in range(14):
        source += f'#eval rotate({n}, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12)\n'
        words = tuple(range(1, 13))
        for _ in range(n):
            words = tuple(words[i] for i in (9, 0, 1, 3, 10, 11, 5, 3, 6, 2, 4, 0))
        want.append(str(sum(w << k for k, w in enumerate(words))))
    return source, want


# The compiler looked at the instruction before a branch, and there is none when the object begins with one.
FIRST = {'p': lambda p, q, a: p, '!p': lambda p, q, a: not p, 'p && q': lambda p, q, a: p and q, '!p || a = 7': lambda p, q, a: not p or a == 7,
         'p = q': lambda p, q, a: p == q, 'a != 0': lambda p, q, a: a != 0}


def first_branch(test):
    """The program whose object begins with this test, and its expected output."""
    calls = [(p, q, a) for p in (True, False) for q in (True, False) for a in (0, 7, MASK)]
    evals = '\n'.join(f'#eval first({str(p).lower()}, {str(q).lower()}, {a})' for p, q, a in calls)
    return (f'def first(p: bool, q: bool, a: u64) : u64 := if {test} then (if q then 3 else a) else Bit.add(a, 5)\n{evals}\n',
            [str((3 if q else a) if FIRST[test](p, q, a) else a + 5 & MASK) for p, q, a in calls])


FIXED = {'moved offsets': moved_offsets, 'connectives': connectives, 'captured lets': captured_lets,
         'parked products': parked_products, 'unused stores': unused_store, 'operand order': operand_order,
         'helper order': helper_order, 'staged moves': staged_moves, 'spilled values': spilled_values,
         'constants': constants, 'masks': masks, 'divisions': divisions, 'addresses': addresses,
         **{f'first branch on {test}': functools.partial(first_branch, test) for test in FIRST}}


def variants():
    """Every way this host can run one checked program."""
    cc = shutil.which('clang') or shutil.which('gcc')
    yield 'native', [], [cc], []
    yield 'reference', ['--reference'], [cc], []
    info = Path('/proc/cpuinfo')
    if platform.machine() == 'x86_64' and info.exists() and ' avx2 ' in info.read_text():
        yield 'linux-x64-v3', ['--linux-x64-v3'], [cc], []
    cross, qemu = shutil.which('aarch64-linux-gnu-gcc'), shutil.which('qemu-aarch64-static') or shutil.which('qemu-aarch64')
    if platform.machine() == 'x86_64' and cross and qemu:
        yield 'linux-arm64', ['--linux-arm64'], [cross, '-static'], [qemu]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--programs', type=int, default=30)
    parser.add_argument('--seed', type=int, default=1)
    parser.add_argument('--compiler', type=Path, default=FIREC)
    args = parser.parse_args()
    ways, rejected, checked = list(variants()), 0, 0
    with tempfile.TemporaryDirectory() as tmp:
        obj, exe, src = Path(tmp, 'p.o'), Path(tmp, 'p'), Path(tmp, 'p.fire')
        for seed in [*FIXED, *range(args.seed, args.seed + args.programs)]:
            source, want = FIXED[seed]() if seed in FIXED else Gen(seed).program()
            src.write_text(source)
            for name, flags, link, runner in ways:
                for _ in range(4):  # Z3 4.15.4 itself sometimes dies with an assertion on the same input
                    got = subprocess.run([str(args.compiler), *flags], input=source.encode(), capture_output=True, timeout=300)
                    if b'ASSERTION VIOLATION' not in got.stderr:
                        break
                if got.returncode:
                    message = got.stderr.decode().strip()
                    if 'frame exceeds' not in message:
                        sys.exit(f'{source}\nseed {seed} {name}: {message}')
                    rejected += 1
                    break
                obj.write_bytes(got.stdout)
                subprocess.run([*link, str(obj), *RUNTIME, '-pthread', '-lm', '-o', str(exe)], check=True)
                out = subprocess.run([*runner, str(exe)], capture_output=True, text=True, timeout=60)
                lines = [line.rpartition(' = ')[2] for line in out.stdout.splitlines()]
                if out.returncode or lines != want:
                    bad = [i for i, w in enumerate(want) if i >= len(lines) or lines[i] != w]
                    evals = [line for line in source.splitlines() if line.startswith('#eval')]
                    detail = [f'{evals[i]} wants {want[i]}, got {lines[i] if i < len(lines) else "nothing"}' for i in bad[:5]]
                    sys.exit('\n'.join([source, f'seed {seed} {name} exit {out.returncode}', *detail]))
                checked += len(want)
    print(f'PASS: {checked} results of {", ".join(FIXED)} and {args.programs - rejected} random programs match the model on '
          f'{", ".join(w[0] for w in ways)}')


if __name__ == '__main__':
    main()
