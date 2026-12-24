#!/usr/bin/env python3
"""Random programs in which functions change the buffers that they get, against the same program in Python, on x86-64,
with --reference and on ARM64 (under qemu).

In Fire a function that changes its ByteBuf moves it, and bootstrap/give.fire moves it back into the caller. To the
programmer it is one buffer, as a list is in Python. So a program is written twice from one tree, as Fire and as Python
with a list for each buffer: calls stand in statements, sums, conditions, arguments, bounds and texts, in the arms of an
`if`, in loops and behind a return, functions call themselves and each other, and some return one of their buffers.
What a call changed must be there for the next operand, which is read from left to right.
A refusal is a failure too, except for a function that needs too much stack: no program here gives a buffer away and uses
it again.

usage: fuzz_giving.py [--seed N] [--batches N] [--functions N] [--arm64] [--reference] [--firec PATH] [--keep DIR] [--only BATCH] [--shrink]
"""
import argparse
import random
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
M = (1 << 64) - 1
RUNTIME = [str(ROOT / 'runtime' / f) for f in ('os.c', 'heap.c', 'float.c')]

FIRE = '''def code(b: ByteBuf) : u64 { let h := len(b); for x in bytes(b) { h := h *% 31 +% x; } return h; }
def add(b: ByteBuf, x: u64) : u64 { push(b, x); return len(b); }
def pop(b: ByteBuf) : u64 {
  if len(b) = 0 { return 77; }
  let x := b[len(b) - 1];
  b := byteBufTrunc(b, len(b) - 1);
  return x;
}
def mark(b: ByteBuf, i: u64) : u64 { if i < len(b) { set(b, i, b[i] +% 1); return b[i]; } return 1; }
def pour(a: ByteBuf, b: ByteBuf) : u64 { append(a, b); if len(b) > 1 { b := byteBuf(1); } return len(a); }
def keep(v: u64, b: ByteBuf) : ByteBuf { push(b, v); return b; }
def both(a: ByteBuf, b: ByteBuf, v: u64) : ByteBuf { push(a, v); push(b, v ^ 9); return b; }
def check(x: u64) : u64 throws [Aa, Bb(u64)] { if x % 5 = 0 { throw Aa; } if x % 5 = 1 { throw Bb(x); } return x *% 3; }
'''


class Stop(Exception):
    """The Python program runs for too long."""


class Aa(Exception):
    pass


class Bb(Exception):
    def __init__(self, v):
        self.v = v


def world():
    """The functions above in Python, and a clock for programs that would run for too long."""
    left = [20000]

    def tick():
        left[0] -= 1
        if left[0] < 0:
            raise Stop

    def add(b, x):
        tick()
        if len(b) > 3000:
            raise Stop
        b.append(x & 255)
        return len(b)

    def code(b):
        h = len(b)
        for x in b:
            h = h * 31 + x & M
        return h

    def pop(b):
        tick()
        return b.pop() if b else 77

    def mark(b, i):
        if i < len(b):
            b[i] = b[i] + 1 & 255
            return b[i]
        return 1

    def pour(a, b):
        if len(a) + len(b) > 3000:
            raise Stop
        a.extend(b)
        if len(b) > 1:
            b[:] = [0]
        return len(a)

    def keep(v, b):
        add(b, v)
        return b

    def both(a, b, v):
        add(a, v)
        add(b, v ^ 9)
        return b

    def check(x):
        if x % 5 == 0:
            raise Aa
        if x % 5 == 1:
            raise Bb(x)
        return x * 3 & M

    def caught(f, a, b):
        try:
            return f()
        except Aa:
            return a()
        except Bb as e:
            return b(e.v)

    def at(b, i):
        return b[i] if i < len(b) else 0

    def set_at(b, i, x):
        if i < len(b):
            b[i] = x & 255

    def text(b, s):
        b.extend(s.encode())

    def fresh(b, *xs):
        for x in xs:
            b.append(x & 255)
        return b
    return dict(tick=tick, add=add, code=code, pop=pop, mark=mark, pour=pour, keep=keep, both=both, check=check,
                caught=caught, at=at, set_at=set_at, text=text, fresh=fresh, M=M, Aa=Aa, Bb=Bb)


class Function:
    """A name begins with b (buffer), u (number), c (truth value) or i (counter)."""

    def __init__(self, rng, name, others):
        self.r, self.name, self.others, self.fresh = rng, name, others, 0
        self.buffers = rng.randint(1, 3)
        self.numbers = rng.randint(1, 2)
        self.gives = rng.randrange(self.buffers) if rng.random() < .25 else None    # it returns this buffer
        self.again = 2 if rng.random() < .5 else 0
        self.pair = self.again and rng.random() < .4                                # NAMEz calls it too
        self.lines, self.py, self.end = [], {}, False
        kinds = ['b'] * self.buffers + ['u'] * self.numbers
        rng.shuffle(kinds)
        self.params = [f'{k}{i}' for i, k in enumerate(kinds)]

    def new(self, kind):
        self.fresh += 1
        return f'{kind}{self.fresh + 9}'

    def of(self, name):
        return self.py.get(name, name)

    # expressions: (Fire, Python). `calls` tells if one may change a buffer here.
    def number(self, scope, depth=2, calls=True):
        r, k = self.r, self.r.random()
        bs = [n for n in scope if n[0] == 'b']
        if depth and calls and bs and r.random() < .35:
            return self.call(scope, depth)
        if bs and k < .3:
            b = r.choice(bs)
            if depth and r.random() < .4:
                a = self.number(scope, depth - 1, calls)
                return f'at({b}, {a[0]} % 7)', f'at({self.of(b)}, {a[1]} % 7)'
            return r.choice([(f'len({b})', f'len({self.of(b)})'), (f'code({b})', f'code({self.of(b)})')])
        if depth == 0 or k < .5:
            names = [n for n in scope if n[0] in 'ui']
            if names and r.random() < .7:
                n = r.choice(names)
                return n, self.of(n)
            c = str(r.choice([0, 1, 2, 3, 5, 9, 200, r.getrandbits(64)]))
            return c, c
        if k < .62:
            c, a, b = self.truth(scope, depth - 1, calls), self.number(scope, depth - 1, calls), self.number(scope, depth - 1, calls)
            return f'(if {c[0]} then {a[0]} else {b[0]})', f'({a[1]} if {c[1]} else {b[1]})'
        if k < .7:
            a, n = self.number(scope, depth - 1, calls), self.new('u')
            b, c = self.number(scope, 0, False), self.number(scope + [n], 0, False)
            return (f'(try check({a[0]}) catch Aa then {b[0]} catch Bb({n}) then {c[0]})',
                    f'caught(lambda: check({a[1]}), lambda: {b[1]}, lambda {n}: {c[1]})')
        a, b, o = self.number(scope, depth - 1, calls), self.number(scope, depth - 1, calls), r.choice(['+%', '-%', '*%', '&', '|', '^'])
        return f'({a[0]} {o} {b[0]})', f'(({a[1]} {o[0]} {b[1]}) & M)'

    def truth(self, scope, depth=2, calls=True):
        r, k = self.r, self.r.random()
        if depth > 0 and k < .3:
            a, b, o = self.truth(scope, depth - 1, calls), self.truth(scope, depth - 1, calls), r.choice(['&&', '||'])
            return f'({a[0]} {o} {b[0]})', f'({a[1]} {"and" if o == "&&" else "or"} {b[1]})'
        if depth > 0 and k < .4:
            a = self.truth(scope, depth - 1, calls)
            return f'!({a[0]})', f'(not {a[1]})'
        a, b, o = self.number(scope, 1, calls), self.number(scope, 1, calls), r.choice(['=', '!=', '<', '<=', '>', '>='])
        return f'({a[0]} {o} {b[0]})', f'({a[1]} {"==" if o == "=" else o} {b[1]})'

    def buffer(self, scope, used):
        """A buffer for a call: one with a name that the call does not have yet, or a new one."""
        free = [n for n in scope if n[0] == 'b' and n not in used]
        if free and self.r.random() < .93:
            n = self.r.choice(free)
            used.add(n)
            return n, self.of(n)
        k = self.r.randint(0, 3)
        if self.r.random() < .5:
            return f'push(byteBuf({k}), 5)', f'fresh([0] * {k}, 5)'
        return f'byteBuf({k})', f'fresh([0] * {k})'

    def arguments(self, f, scope, depth, first=None):
        out, used = [], {first}
        for p in f.params:
            if p[0] == 'b':
                out.append((first, self.of(first)) if first and p == f.params_b()[f.gives] else self.buffer(scope, used))
            else:
                out.append(self.number(scope, depth - 1))
        return out

    def params_b(self):
        return [p for p in self.params if p[0] == 'b']

    def call(self, scope, depth):
        """A call with a number as its result."""
        r = self.r
        made = [f for f in self.others if f.gives is None]
        if self.again and self.gives is None and r.random() < .5:
            self.again -= 1
            args = self.arguments(self, scope, 1)
            if self.end:                            # a jump, which must take the same buffers
                args = [(p, p) if p[0] == 'b' else a for p, a in zip(self.params, args)]
            name = self.name + (r.choice(['', 'z']) if self.pair else '')
            args = ', '.join(['q -% 1'] + [a[0] for a in args]), ', '.join(['q - 1'] + [a[1] for a in args])
            o = self.number(scope, 0)
            return f'(if q > 0 then {name}({args[0]}) else {o[0]})', f'({name}({args[1]}) if q > 0 else {o[1]})'
        if made and r.random() < .35:
            f = r.choice(made)
            args = self.arguments(f, scope, depth)
            q = r.randint(0, 2)
            return f'{f.name}({q}, {", ".join(a[0] for a in args)})', f'{f.name}({q}, {", ".join(a[1] for a in args)})'
        used, k = set(), r.random()
        b = self.buffer(scope, used)
        if k < .3:
            return f'pop({b[0]})', f'pop({b[1]})'
        if k < .45:
            c = self.buffer(scope, used)
            return f'pour({b[0]}, {c[0]})', f'pour({b[1]}, {c[1]})'
        a = self.number(scope, depth - 1)
        if k < .6:
            return f'mark({b[0]}, {a[0]} % 5)', f'mark({b[1]}, {a[1]} % 5)'
        return f'add({b[0]}, {a[0]})', f'add({b[1]}, {a[1]})'

    def line(self, depth, fire, py=None):
        self.lines.append((depth, fire, py))

    def leave(self, scope, depth):
        if self.gives is not None:
            b = self.params_b()[self.gives]
            self.line(depth, f'return {b};', f'return {b}')
        elif self.r.random() < .5:
            a = self.number(scope)
            self.line(depth, f'return ({a[0]} ^ 1);', f'return {a[1]} ^ 1')
        else:                                       # a call of itself here is a jump
            self.end = not any(p in self.py for p in self.params)
            a = self.number(scope, 1) if self.end else self.number(scope, 0)
            self.end = False
            self.line(depth, f'return {a[0]};', f'return {a[1]}')

    def giving(self, scope, depth):
        """A call of a function that returns one of its buffers, with or without a name in front."""
        r = self.r
        b = r.choice([n for n in scope if n[0] == 'b'])
        made = [f for f in self.others if f.gives is not None]
        if made and r.random() < .5:
            f = r.choice(made)
            args = self.arguments(f, scope, 2, b)
            q = r.randint(0, 2)
            fire, py = (f'{f.name}({q}, {", ".join(a[i] for a in args)})' for i in (0, 1))
        else:
            v = self.number(scope, 1)
            if r.random() < .5:
                fire, py = f'keep({v[0]}, {b})', f'keep({v[1]}, {self.of(b)})'
            else:
                a = self.buffer(scope, {b})
                fire, py = f'both({a[0]}, {b}, {v[0]})', f'both({a[1]}, {self.of(b)}, {v[1]})'
        self.line(depth, (f'{b} := ' if r.random() < .4 else '') + fire + ';', py)

    def block(self, scope, depth, loop, budget):
        old = dict(self.py)
        end = self.inside(list(scope), depth, loop, budget)
        self.py = old
        return end

    def inside(self, scope, depth, loop, budget):
        """True if the end of the block can be reached."""
        r, safe = self.r, self.params_b()[self.gives] if self.gives is not None else None
        self.line(depth, None, 'pass')
        for _ in range(r.randint(1, 3 if depth > 1 else 5)):
            k = r.random()
            b = r.choice([n for n in scope if n[0] == 'b'])
            y = self.of(b)
            if k < .1:
                a = self.number(scope)
                self.line(depth, f'push({b}, {a[0]});', f'add({y}, {a[1]})')
            elif k < .16:
                a, c = self.number(scope), self.number(scope)
                self.line(depth, f'setAt({b}, {a[0]} % 9, {c[0]});', f'set_at({y}, {a[1]} % 9, {c[1]})')
            elif k < .2:
                n = r.randint(0, 5)
                self.line(depth, f'{b} := byteBuf({n});', f'{y}[:] = [0] * {n}')
            elif k < .26:
                a, c = self.number(scope), self.number(scope, 1)
                self.line(depth, f'append({b}, f"{{{a[0]}}}-{{{c[0]}}}");', f'(lambda x: text({y}, x))(str({a[1]}) + "-" + str({c[1]}))')
            elif k < .36:
                a = self.call(scope, 2)
                self.line(depth, a[0] + ';', a[1])
            elif k < .46:
                self.giving(scope, depth)
            elif k < .56:
                n = r.choice([n for n in scope if n[0] == 'u'])
                a = self.number(scope)
                if r.random() < .5:
                    self.line(depth, f'{n} := {a[0]};', f'{self.of(n)} = {a[1]}')
                else:
                    self.line(depth, f'{n} += {a[0]};', f'{self.of(n)} = ({self.of(n)} + {a[1]}) & M')
            elif k < .66 and len(scope) < 9:
                if r.random() < .3:
                    old = [n for n in scope if n[0] == 'b' and n != safe]
                    n, i = r.choice(old) if old and depth > 1 and r.random() < .5 else self.new('b'), r.randint(0, 4)
                    if n in scope:                      # another buffer, which hides the one from outside
                        self.py[n] = self.new('b')
                    else:
                        scope.append(n)
                    self.line(depth, f'let {n} := byteBuf({i});', f'{self.of(n)} = [0] * {i}')
                    self.line(depth, f'add({n}, 1);', f'add({self.of(n)}, 1)')
                else:
                    a, n = self.number(scope), self.new('u')
                    if r.random() < .3:
                        c = self.number(scope, 0, False)
                        if self.gives is None:
                            self.line(depth, f'let {n} := try check({a[0]}) catch Aa then return {c[0]} catch Bb(e) then e;', None)
                            self.line(depth, None, f'{n} = caught(lambda: check({a[1]}), lambda: None, lambda e: e)')
                            self.line(depth, None, f'if {n} is None: return {c[1]}')
                            scope.append(n)
                            continue
                    self.line(depth, f'let {n} := {a[0]};', f'{n} = {a[1]}')
                    scope.append(n)
            elif k < .84 and depth < 5:
                ends, c = [], self.truth(scope)
                self.line(depth, f'if {c[0]} {{', f'if {c[1]}:')
                ends.append(self.block(scope, depth + 1, loop, budget - 1))
                if r.random() < .3:
                    c = self.truth(scope)
                    self.line(depth, f'}} else if {c[0]} {{', f'elif {c[1]}:')
                    ends.append(self.block(scope, depth + 1, loop, budget - 1))
                if r.random() < .6:
                    self.line(depth, '} else {', 'else:')
                    ends.append(self.block(scope, depth + 1, loop, budget - 1))
                else:
                    ends.append(True)
                self.line(depth, '}')
                if not any(ends):
                    return False
            elif depth < 3 and budget > 0:
                if r.random() < .6:
                    i, a, c, n = self.new('i'), self.number(scope, 1), self.number(scope, 1), r.randint(1, 4)
                    lo = r.choice([('0', '0'), (f'{a[0]} % 2', f'{a[1]} % 2')])
                    self.line(depth, f'for {i} in {lo[0]}..{c[0]} % {n} {{', f'for {i} in range({lo[1]}, {c[1]} % {n}):')
                    self.line(depth + 1, None, 'tick()')
                    self.block(scope + [i], depth + 1, True, budget - 2)
                else:
                    u, c = self.new('u'), self.truth(scope, 1)
                    self.line(depth, f'let {u} := 0;', f'{u} = 0')
                    n = r.randint(1, 4)
                    self.line(depth, f'while {u} < {n} && {c[0]} {{', f'while {u} < {n} and {c[1]}:')
                    self.line(depth + 1, f'{u} := {u} +% 1;', f'{u} += 1')
                    self.line(depth + 1, None, 'tick()')
                    self.block(scope, depth + 1, True, budget - 2)
                self.line(depth, '}')
            if depth > 1 and r.random() < .12:
                if loop and r.random() < .6:
                    w = r.choice(['break', 'continue'])
                    self.line(depth, w + ';', w)
                else:
                    self.leave(scope, depth)
                return False
        return True

    def fill(self):
        if self.block(self.params, 1, False, 5):
            self.leave(self.params, 1)
        return self.write()

    def smaller(self):
        """The statements without one of them, for each statement; the lines of a block go with it, or stay without it."""
        lines = self.lines
        for i, (d, f, p) in enumerate(lines):
            if f is None or f[0] == '}':
                continue
            j = i + 1
            if f[-1] == '{':
                arms = [i]
                while lines[j][0] > d or lines[j][1] != '}':
                    arms += [j] if lines[j][0] == d else []
                    j += 1
                j += 1
                for a, b in zip(arms, arms[1:] + [j - 1]):
                    if a != i:                                          # one arm less
                        yield lines[:a] + lines[b:]
                    if f[:2] == 'if':                                   # only what this arm does
                        yield lines[:i] + [(x[0] - 1, *x[1:]) for x in lines[a + 1:b]] + lines[j:]
            while f[:5] == 'let u' and j < len(lines) and lines[j][1] is None and lines[j][2] not in ('pass', 'tick()'):
                j += 1                                                  # Python needs three lines for a try
            yield lines[:i] + lines[j:]

    def write(self):
        kinds = {'b': 'ByteBuf', 'u': 'u64'}
        ps = ', '.join(['q: u64'] + [f'{p}: {kinds[p[0]]}' for p in self.params])
        out = 'ByteBuf' if self.gives is not None else 'u64'
        self.fire = [f'def {self.name}({ps}) : {out} {{'] + ['  ' * d + f for d, f, _ in self.lines if f is not None] + ['}']
        body = ['  ' * d + p if p is not None else '' for d, f, p in self.lines]
        self.python = [f'def {self.name}(q, {", ".join(self.params)}):', '  tick()'] + [x for x in body if x]
        if self.pair and self.gives is None:
            names = ', '.join(self.params)
            self.fire.append(f'def {self.name}z({ps}) : u64 {{ if q = 0 {{ return add({self.params_b()[0]}, 3); }} return {self.name}(q -% 1, {names}) +% 1; }}')
            self.python += [f'def {self.name}z(q, {names}):', '  tick()', f'  if q == 0: return add({self.params_b()[0]}, 3)',
                            f'  return {self.name}(q - 1, {names}) + 1 & M']
        n = self.name[1:]
        given = [f'b{i}' if p[0] == 'b' else f'(k *% {i + 3} +% {i})' for i, p in enumerate(self.params)]
        lets = ' '.join(f'let b{i} := byteBuf(k % {i + 3}); push(b{i}, k +% {i});' for i, p in enumerate(self.params) if p[0] == 'b')
        ends = ' +% '.join(f'code(b{i}) *% {2 * i + 3}' for i, p in enumerate(self.params) if p[0] == 'b')
        call = f'{self.name}(k % 3, {", ".join(given)})'
        if self.gives is not None:
            g = self.params_b()[self.gives]
            call = f'{g} := {call}; let r := 1'
        else:
            call = f'let r := {call}'
        self.fire.append(f'def t{n}(k: u64) : u64 {{ {lets} {call}; return r *% 1000003 +% {ends}; }}')
        given = [f'b{i}' if p[0] == 'b' else f'(k * {i + 3} + {i} & M)' for i, p in enumerate(self.params)]
        self.python += [f'def t{n}(k):'] + [f'  b{i} = [0] * (k % {i + 3}) + [k + {i} & 255]' for i, p in enumerate(self.params) if p[0] == 'b']
        self.python += [f'  r = {self.name}(k % 3, {", ".join(given)})'] + (['  r = 1'] if self.gives is not None else [])
        self.python += ['  return (r * 1000003 + ' + ' + '.join(f'code(b{i}) * {2 * i + 3}' for i, p in enumerate(self.params) if p[0] == 'b') + ') & M']
        return self


KS = (0, 1, 2, 5, 11)


def make(rng, count):
    """Functions that end soon, each with what it must give for the numbers KS."""
    done, out = [], []
    while len(done) < count:
        f = Function(rng, f'f{len(done)}', done[-6:])
        f.fill()
        try:
            out.append(expected(done + [f]))
        except (Stop, RecursionError):
            continue
        done.append(f)
    return done, out


def expected(done):
    """What the last of the functions gives, by Python."""
    want = []
    for k in KS:
        w = world()
        for g in done:
            exec(compile('\n'.join(g.python), g.name, 'exec'), w)
        want.append(w['t' + done[-1].name[1:]](k))
    return want


def build(source, args, work, arm):
    flags = ['--linux-arm64'] if arm else ['--reference'] if args.reference else []
    std = (ROOT / 'std/std.fire').read_text()
    r = subprocess.run([args.firec, *flags], input=(source + '\n#std\n' + std).encode(), capture_output=True)
    if r.returncode:
        return r.stderr.decode(errors='replace').split('\n')[0][:400] or f'status {r.returncode}', None
    (work / 'p.o').write_bytes(r.stdout)
    cc = ['aarch64-linux-gnu-gcc', '-static'] if arm else ['cc']
    subprocess.run([*cc, work / 'p.o', *RUNTIME, '-lm', '-pthread', '-o', work / 'p'], check=True)
    r = subprocess.run((['qemu-aarch64'] if arm else []) + [str(work / 'p')], capture_output=True, text=True, timeout=300)
    return r.returncode, r.stdout


def look(done, want, args, work, arm, all=None):
    """What is wrong with the batch, or None."""
    text = FIRE + '\n'.join('\n'.join(f.fire) for f in all or done) + '\n'
    text += ''.join(f'#eval t{f.name[1:]}({k})\n' for f in done for k in KS)
    status, out = build(text, args, work, arm)
    if out is None:
        return ('large' if 'bytes of stack' in status else f'refused: {status}'), text
    got = [int(x.rsplit(' = ', 1)[-1]) for x in out.splitlines()]
    flat = [(f, k, v) for f, w in zip(done, want) for k, v in zip(KS, w)]
    for (f, k, v), g in zip(flat, got):
        if v != g:
            return f't{f.name[1:]}({k}) is {g} instead of {v}', text
    if status or len(got) != len(flat):
        return f'exit status {status} after {len(got)} of {len(flat)} values', text
    return None, text


def shrink(done, f, args, work, arm):
    """The program with fewer functions and statements that still is wrong in the same way at the function F."""
    def fault(fs):
        for g in fs:
            g.write()
        try:
            want = [expected(fs)]
            return re.sub(r'\d+|firec: byte .*? |\(line.*', '', look(fs[-1:], want, args, work, arm, fs)[0] or '')
        except (Stop, RecursionError, NameError, SyntaxError, UnboundLocalError, TypeError):
            return ''
    fs = done[:done.index(f) + 1]
    kind, again = fault(fs), True
    while kind and again:
        again = False
        for g in fs[:-1]:
            if fault([h for h in fs if h is not g]) == kind:
                fs, again = [h for h in fs if h is not g], True
        for g in fs:
            old = g.lines
            for g.lines in g.smaller():
                if fault(fs) == kind:
                    again = True
                    break
            else:
                g.lines = old
    fault(fs)
    return fs


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--seed', type=int, default=1)
    p.add_argument('--batches', type=int, default=20)
    p.add_argument('--functions', type=int, default=20)
    p.add_argument('--arm64', action='store_true')
    p.add_argument('--reference', action='store_true')
    p.add_argument('--firec', default=str(ROOT / '.fire-build/firec'))
    p.add_argument('--keep')
    p.add_argument('--only', type=int)
    p.add_argument('--shrink', action='store_true')
    args = p.parse_args()
    bad = total = large = 0
    with tempfile.TemporaryDirectory(prefix='fire-giving-') as work:
        for batch in range(args.batches) if args.only is None else [args.only]:
            done, want = make(random.Random(args.seed * 1000003 + batch), args.functions)
            says, text = look(done, want, args, Path(work), args.arm64)
            if says == 'large':
                large += 1
                continue
            total += len(done) * len(KS)
            if says:
                bad += 1
                print(f'seed {args.seed} batch {batch}: {says}', flush=True)
                if args.shrink:
                    for f, w in zip(done, want):
                        if look([f], [w], args, Path(work), args.arm64, done[:done.index(f) + 1])[0]:
                            fs = shrink(done, f, args, Path(work), args.arm64)
                            print(look(fs[-1:], [expected(fs)], args, Path(work), args.arm64, fs)[0])
                            print('\n'.join('\n'.join(g.fire) for g in fs), flush=True)
                            break
                if args.keep:
                    Path(args.keep).mkdir(parents=True, exist_ok=True)
                    Path(args.keep, f'b{args.seed}-{batch}.fire').write_text(text)
                    Path(args.keep, f'b{args.seed}-{batch}.py').write_text('\n'.join('\n'.join(f.python) for f in done))
    way = 'ARM64' if args.arm64 else 'reference' if args.reference else 'x86-64'
    print(f'{way}: {total} calls in {args.batches if args.only is None else 1} programs, {large} too large, {bad} wrong')
    return bad != 0


if __name__ == '__main__':
    sys.exit(main())
