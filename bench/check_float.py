#!/usr/bin/env python3
"""Compiled Float code gives the results of its source, bit for bit.

`fire check` treats a Float operation as a function of its operands. So each
operation has to round its own result: a fused multiply-add rounds once instead
of twice, and makes a proved equality false. And a loop has to compute every
next value from the values of this round. This check
  1. runs fixed programs: contracts that are proved, and past miscompiles,
  2. runs random Float code, in loops and outside, from registers and from
     memory, and compares every bit with a model that rounds after each operation,
  3. looks for fused instructions in the objects for all six native targets.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import math
import os
from pathlib import Path
import random
import re
import struct
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FIREC = ROOT / '.fire-build/firec'
TARGETS = ['macos-arm64', 'linux-arm64', 'windows-arm64', 'linux-x64', 'macos-x64', 'windows-x64']


def bits(x):
    return struct.unpack('<Q', struct.pack('<d', x))[0]


# With e = 2^-52: (1 + e) * (1 + e) - (1 + 2e) is 0 when the product is rounded
# first, and e * e when it is not.
E1, E2 = bits(1 + 2.0 ** -52), bits(-(1 + 2.0 ** -51))

FIXED = '''def one(a: u64, b: u64, c: u64) : u64 := Float.add(Float.mul(a, b), c)
def two(a: u64, b: u64, c: u64) : u64 := let m := Float.mul(a, b); Float.add(m, c)
def less(a: u64, b: u64, c: u64) : u64 := Float.sub(c, Float.mul(a, b))
def less2(a: u64, b: u64, c: u64) : u64 := let m := Float.mul(a, b); Float.sub(c, m)
def more(a: u64, b: u64, c: u64) : u64 := Float.sub(Float.mul(a, b), c)
def more2(a: u64, b: u64, c: u64) : u64 := let m := Float.mul(a, b); Float.sub(m, c)
theorem same(a: u64, b: u64, c: u64) : one(a, b, c) = two(a, b, c) := by decide
def seven(a: u64, b: u64, c: u64, d: u64) : u64
  ensures result = 7
:= if one(a, b, c) = two(a, b, c) && less(a, b, d) = less2(a, b, d) && more(a, b, d) = more2(a, b, d) then 7 else 8
partial def loop(i: u64, a: u64, b: u64, s: u64, t: u64) : u64 :=
  if i = 0 then Bit.xor(s, t) else
  let m := Float.mul(s, a);
  loop(i - 1, a, b, Float.add(Float.mul(s, a), b), Float.add(m, b))
-- 100 + 5 * (1 + 2), nested to the right: more operands than scratch registers.
partial def deep(i: u64, a: u64, b: u64, s: u64) : u64 :=
  if i = 0 then s else deep(i - 1, a, b, Float.add(Float.add(b, s), Float.add(Float.add(b, s), Float.add(
    Float.add(b, s), Float.add(Float.add(b, s), Float.add(Float.add(b, s), a))))))
partial def fib(i: u64, a: u64, b: u64) : u64 := if i = 0 then Float.add(a, 0) else fib(i - 1, b, Float.add(a, b))
partial def swap(i: u64, a: u64, b: u64) : u64 := if i = 0 then Float.sub(a, b) else swap(i - 1, b, a)
partial def keep(i: u64, a: u64, b: u64) : u64 :=
  if i = 0 then Float.sub(a, b) else let v := Float.add(a, b); keep(i - 1, v, a)
partial def select(i: u64, a: u64, b: u64) : u64 :=
  if i = 0 then Float.add(a, b) else select(i - 1, b, (if Float.cmp(b, a) = 0 then b else a))
partial def alias(i: u64, n: u64, a: u64, b: u64, s: u64, t: u64) : u64 :=
  if i >= n then a else let v := Float.mul(t, a); let w := v; alias(i + 1, n, v, Float.add(b, s), s, t)
partial def alias2(i: u64, n: u64, a: u64, b: u64, s: u64, t: u64) : u64 :=
  if i >= n then Float.add(a, b) else let v := Float.mul(t, a); let w := v; let x := Float.add(w, b);
  let y := Float.add(s, t); alias2(i + 1, n, Float.add(v, y), Float.mul(x, y), s, t)
#eval seven(%d, %d, %d, %d)
#eval loop(1, %d, %d, %d, 0)
#eval deep(1, %d, %d, %d)
#eval fib(10, 0, %d)
#eval swap(1, %d, %d)
#eval keep(1, %d, %d)
#eval select(1, %d, %d)
#eval alias(0, 2, %d, %d, %d, %d)
#eval alias2(0, 2, %d, %d, %d, %d)
''' % (E1, E1, E2, E2 ^ 1 << 63, E1, E2, E1, *map(bits, (100.0, 1.0, 2.0, 1.0, 5.0, 1.0, 5.0, 1.0, 3.0, 5.0, *(3.0, 5.0, 7.0, 2.0) * 2)))
FIXED_RESULTS = ['7', '0', *(str(bits(x)) for x in (115.0, 55.0, -4.0, 1.0, 8.0, 12.0, 1200.0))]

# The inner loop of a matrix product, which has a vector form.
ROW = '''partial def row(c: MutBytes, b: MutBytes, coff: u64, boff: u64, j: u64, x: u64) : u64
  requires byteLen(c) >= 512 && byteLen(b) >= 512
:=
  if j >= 64 then 0 else
  if coff > 504 || boff > 504 then 0 else
  let w := byteSet64(c, coff, Float.add(byteGet64(c, coff), Float.mul(x, byteGet64(b, boff))));
  row(c, b, Bit.add(coff, 8), Bit.add(boff, 8), Bit.add(j, 1), x)
partial def fill(b: MutBytes, off: u64, v: u64) : u64 :=
  if byteLen(b) < 8 then 0 else if off > byteLen(b) - 8 then 0 else let w := byteSet64(b, off, v); fill(b, Bit.add(off, 8), v)
partial def join(b: MutBytes, off: u64, s: u64) : u64 :=
  if byteLen(b) < 8 then s else if off > byteLen(b) - 8 then s else join(b, Bit.add(off, 8), Bit.or(s, byteGet64(b, off)))
partial def rows(n: u64) : u64 :=
  let c := byteBuf(512); let b := byteBuf(512);
  let p := fill(byteBufMutBytes(c), 0, %d); let q := fill(byteBufMutBytes(b), 0, %d);
  let w := row(byteBufMutBytes(c), byteBufMutBytes(b), 0, 0, 0, %d);
  let r := join(byteBufMutBytes(c), 0, n); let d := byteBufDrop(b); let e := byteBufDrop(c); r
#eval rows(0)
''' % (E2, E1, E1)


class Skip(Exception):
    """The model leaves the finite numbers, whose bits are the same everywhere."""


def finite(x):
    if not math.isfinite(x):
        raise Skip
    return x


M = 2 ** 64 - 1
HELPERS = '''def low(c: u64) : u64 := if c >= 65 && c <= 90 then c + 32 else c
def digit(c: u64) : bool := c >= 48 && c <= 57
def pick(x: u64, y: u64, i: u64) : u64 := if i = 3 then y else x
def twice(x: u64) : u64 := Float.add(x, x)
def times(x: u64, y: u64) : u64 := Float.mul(x, y)
partial def start(m: MutBytes, k: u64, a: u64) : u64 :=
  if k >= 8 || byteLen(m) < 64 then 0 else let o := Bit.shl(k, 3); if o > byteLen(m) - 8 then 0 else
  let w := byteSet64(m, o, Float.add(a, Float.fromU64(k))); start(m, k + 1, a)
partial def total(m: MutBytes, k: u64, x: u64) : u64 :=
  if k >= 8 || byteLen(m) < 64 then x else let o := Bit.shl(k, 3); if o > byteLen(m) - 8 then x else
  total(m, k + 1, Bit.add(Bit.mul(x, 31), byteGet64(m, o)))
'''


def low(c):
    return c + 32 if 65 <= c <= 90 else c


class Code:
    """Random expressions, each a text and a function of the variables."""

    def __init__(self, r):
        self.r, self.names, self.memory, self.scope = r, 0, False, list('abst')

    def leaf(self):
        r = self.r
        k = r.randrange(12)
        if self.memory and k < 7:
            if k == 0:
                return 'byteGet64(m, o)', lambda e: e['m'][e['i'] & 7]
            at = r.randrange(8)
            return f'byteGet64(m, {at * 8})', lambda e: e['m'][at]
        if k == 11:
            c = r.choice([0.5, 1.0, -0.25, 0.1, 1 / 3])
            return str(bits(c)), lambda e: c
        v = r.choice(self.scope)
        return v, lambda e: e[v]

    def integer(self, d):
        r, k = self.r, self.r.randrange(7 if d else 2)
        if k < 2:
            v = 'in'[k]
            return v, lambda e: e[v]
        if k < 4:
            t, f = self.integer(d - 1)
            return f'low(Bit.and({t}, 127))', lambda e: low(f(e) & 127)
        if k < 6:
            (t, f), c = self.integer(d - 1), r.randrange(9)
            return f'Bit.add({t}, {c})', lambda e: (f(e) + c) & M
        (ct, c), (xt, x), (yt, y) = self.test(), self.integer(d - 1), self.integer(d - 1)
        return f'(if {ct} then {xt} else {yt})', lambda e: x(e) if c(e) else y(e)

    def test(self):
        r = self.r
        v, a = r.choice('in'), r.randrange(1, 60)
        b, k = a + r.randrange(40), r.randrange(6)
        if k == 0:
            return f'({v} >= {a} && {v} <= {b})', lambda e: a <= e[v] <= b
        if k == 1:
            return f'({v} < {a} || {v} > {b})', lambda e: not a <= e[v] <= b
        if k == 2:
            return f'digit(Bit.and({v}, 127))', lambda e: 48 <= e[v] & 127 <= 57
        if k == 3:
            return f'{v} < {b}', lambda e: e[v] < b
        if k == 4:
            (x, f), (y, g) = self.leaf(), self.leaf()
            return f'Float.cmp({x}, {y}) = 0', lambda e: f(e) < g(e)
        return f'{v} = {a}', lambda e: e[v] == a

    def step(self, name, d):
        """The rest of a round: names, branches and the next a, b, s and t in any order."""
        r = self.r
        if d and len(self.scope) > 4 and r.random() < .2:
            # A second name for a value copies nothing.
            self.names += 1
            v, old = f'v{self.names}', r.choice(self.scope[4:])
            self.scope.append(v)
            text, rest = self.step(name, d - 1)
            self.scope.pop()
            return f'let {v} := {old};\n  {text}', lambda e: rest({**e, v: e[old]})
        if d and r.random() < .55:
            self.names += 1
            v, (x, f) = f'v{self.names}', self.number(r.randrange(1, 3))
            self.scope.append(v)
            text, rest = self.step(name, d - 1)
            self.scope.pop()
            return f'let {v} := {x};\n  {text}', lambda e: rest({**e, v: f(e)})
        if d and r.random() < .5:
            (ct, c), (xt, x), (yt, y) = self.test(), self.step(name, d - 1), self.step(name, d - 1)
            return f'if {ct} then {xt} else\n  {yt}', lambda e: x(e) if c(e) else y(e)
        args = [self.leaf() if r.random() < .6 else self.number(r.randrange(1, 3)) for _ in range(4)]
        return f'{name}(i + 1, n, {", ".join(t for t, _ in args)})', lambda e: [f(e) for _, f in args]

    def deep(self, d):
        """A tree that leans to one side, for the register allocation."""
        r, op = self.r, self.r.choice(['add', 'sub', 'mul'])
        x, f = self.number(1)
        y, g = self.deep(d - 1) if d else self.number(1)
        if r.random() < .3:
            x, f, y, g = y, g, x, f
        do = {'add': lambda a, b: a + b, 'sub': lambda a, b: a - b, 'mul': lambda a, b: a * b}[op]
        return f'Float.{op}({x}, {y})', lambda e: finite(do(f(e), g(e)))

    def number(self, d):
        r, k = self.r, self.r.randrange(20 if d else 4)
        if k < 4:
            return self.leaf()
        x, f = self.number(d - 1)
        if k < 15:
            y, g = self.number(d - 1)
            if k < 8:
                return f'Float.add({x}, {y})', lambda e: finite(f(e) + g(e))
            if k < 12:
                return f'Float.mul({x}, {y})', lambda e: finite(f(e) * g(e))
            if k < 14:
                return f'Float.sub({x}, {y})', lambda e: finite(f(e) - g(e))
            return f'times({x}, {y})', lambda e: finite(f(e) * g(e))
        if k == 15:
            self.names += 1
            v, (y, g) = f'q{self.names}', self.number(d - 1)
            return f'(let {v} := {x}; Float.mul({v}, {y}))', lambda e: finite(f(e) * g(e))
        if k == 16:
            (ct, c), (y, g) = self.test(), self.number(d - 1)
            return f'(if {ct} then {x} else {y})', lambda e: f(e) if c(e) else g(e)
        if k == 17:
            (y, g), (it, i) = self.number(d - 1), self.integer(1)
            return f'pick({x}, {y}, {it})', lambda e: g(e) if i(e) == 3 else f(e)
        if k == 18:
            return r.choice([(f'Float.neg({x})', lambda e: -f(e)), (f'twice({x})', lambda e: finite(f(e) + f(e)))])
        it, i = self.integer(2)
        return f'Float.fromU64({it})', lambda e: float(i(e))


def memory_loop(r, code, j):
    """A loop that updates eight numbers in a buffer, and its model."""
    code.memory = True
    steps, body = [], ''
    for k in range(r.randrange(1, 5)):
        at, (text, f) = r.randrange(8), code.deep(r.randrange(1, 5)) if r.random() < .3 else code.number(2)
        steps.append((at, f))
        body += f'  let w{k} := byteSet64(m, {at * 8}, {text});\n'
    (st, s), (tt, t) = code.number(2), code.number(1)
    code.memory = False
    end, last = r.choice([('Bit.xor(s, t)', lambda x, y: bits(x) ^ bits(y)), ('Float.add(s, t)', lambda x, y: bits(finite(x + y)))])
    source = (f'partial def g{j}(m: MutBytes, i: u64, n: u64, a: u64, b: u64, s: u64, t: u64) : u64 :=\n'
              f'  if i >= n || byteLen(m) < 64 then {end} else\n  let o := Bit.shl(Bit.and(i, 7), 3);\n'
              f'  if o > byteLen(m) - 8 then 0 else\n{body}  g{j}(m, i + 1, n, a, b, {st}, {tt})\n'
              f'partial def f{j}(i: u64, n: u64, a: u64, b: u64, s: u64, t: u64) : u64 :=\n'
              f'  let v := byteBuf(64); let p := start(byteBufMutBytes(v), 0, a);\n'
              f'  let r := g{j}(byteBufMutBytes(v), i, n, a, b, s, t);\n'
              f'  let q := total(byteBufMutBytes(v), 0, r); let d := byteBufDrop(v); q\n')

    def model(e):
        e['m'] = [finite(e['a'] + k) for k in range(8)]
        while e['i'] < e['n']:
            for at, f in steps:
                e['m'][at] = f(e)
            e['s'], e['t'] = s(e), t(e)
            e['i'] += 1
        x = last(e['s'], e['t'])
        for v in e['m']:
            x = (x * 31 + bits(v)) & M
        return x
    return source, model


def state_loop(code, j):
    """A loop in which every number may change, and its model."""
    r, name = code.r, f'f{j}'
    (text, step), (et, end), (x, f), (y, g) = code.step(name, r.randrange(3, 7)), code.number(2), code.leaf(), code.leaf()
    leave, leaves = r.choice([('', lambda e: False), (f' || Float.cmp({x}, {y}) = 2', lambda e: f(e) > g(e))])
    source = (f'partial def {name}(i: u64, n: u64, a: u64, b: u64, s: u64, t: u64) : u64 :=\n'
              f'  if i >= n{leave} then {et} else\n  {text}\n')

    def model(e):
        while e['i'] < e['n'] and not leaves(e):
            e = {'i': e['i'] + 1, 'n': e['n'], **dict(zip('abst', step(e)))}
        return bits(end(e))
    return source, model


def program(seed, loops):
    """Source, and per result the model's bits."""
    r = random.Random(seed)
    code, source, evals, want = Code(r), HELPERS, [], []
    for j in range(loops):
        kind = r.randrange(6)
        # A state that is only used as a number stays in a floating-point register.
        end, last = r.choice([('Bit.xor(s, t)', lambda x, y: bits(x) ^ bits(y)),
                              ('Float.add(s, t)', lambda x, y: bits(finite(x + y))),
                              ('Float.sub(s, Float.mul(t, a))', None)])
        (st, s), (tt, t) = code.deep(r.randrange(2, 8)) if j % 4 == 3 else code.number(3), code.number(r.randrange(3))
        if kind >= 3:
            text, model = memory_loop(r, code, j) if kind == 3 else state_loop(code, j)
            source += text
        elif kind == 0:
            # Not a loop: the code generator with a frame.
            source += f'def f{j}(i: u64, n: u64, a: u64, b: u64, s: u64, t: u64) : u64 := Bit.xor({st}, {tt})\n'
        else:
            named, value = '', None
            if kind == 2:
                (vt, value), (wt, w) = code.number(2), code.number(1)
                if j % 2:
                    # The next s is a product and a sum, which may take over the register of s.
                    (x, f), (y, g), (z, h) = code.leaf(), code.leaf(), r.choice([code.leaf(), ('s', lambda e: e['s'])])
                    op, sign, turn = *r.choice([('add', 1), ('sub', -1)]), r.random() < .5
                    vt = f'Float.{op}({z}, Float.mul({x}, {y}))' if turn else f'Float.{op}(Float.mul({x}, {y}), {z})'
                    value = lambda e, f=f, g=g, h=h, sign=sign, turn=turn: finite(
                        h(e) + sign * finite(f(e) * g(e)) if turn else finite(f(e) * g(e)) + sign * h(e))
                    named, st, s = f'let v := {vt}; ', 'v', lambda e: e['v']
                else:
                    named, st = f'let v := {vt}; ', f'Float.add(Float.mul(v, a), {wt})'
                    s = lambda e, w=w: finite(finite(e['v'] * e['a']) + w(e))
            source += (f'partial def f{j}(i: u64, n: u64, a: u64, b: u64, s: u64, t: u64) : u64 :=\n'
                       f'  if i >= n then {end} else {named}f{j}(i + 1, n, a, b, {st}, {tt})\n')
        for _ in range(4):
            i, n = r.randrange(5), r.randrange(5, 90 if kind < 4 else 25)
            e = {'i': i, 'n': n, **{v: r.uniform(-1.2, 1.2) for v in 'abst'}}
            call = f'#eval f{j}({i}, {n}, ' + ', '.join(str(bits(e[v])) for v in 'abst') + ')'
            try:
                if kind >= 3:
                    result = model(e)
                elif kind == 0:
                    result = bits(s(e)) ^ bits(t(e))
                else:
                    while e['i'] < e['n']:
                        if value:
                            e['v'] = value(e)
                        e['s'], e['t'] = s(e), t(e)
                        e['i'] += 1
                    result = last(e['s'], e['t']) if last else bits(finite(e['s'] - finite(e['t'] * e['a'])))
            except Skip:
                continue
            evals.append(call)
            want.append(str(result))
    return source + '\n'.join(evals) + '\n', want


def build_and_run(compiler, source, base, rosetta=False):
    target = ['--macos-x64'] if rosetta else []
    r = subprocess.run([str(compiler), *target], input=source.encode(), capture_output=True, timeout=120)
    if r.returncode:
        return None, r.stderr.decode().strip()
    obj = base.with_suffix('.o')
    obj.write_bytes(r.stdout)
    link = ['sh', str(ROOT / 'bootstrap/link.sh'), 'program', str(obj), str(base)]
    if rosetta:
        shims = [str(base.parent / f'{name}.x64.o') for name in SHIMS]
        link = ['clang', '-arch', 'x86_64', str(obj), *shims, '-o', str(base)]
    subprocess.run(link, check=True, capture_output=True)
    out = subprocess.run([str(base)], capture_output=True, text=True, timeout=30)
    obj.unlink()
    base.unlink()
    return [line.split()[-1] for line in out.stdout.splitlines() if line.strip()], f'exit {out.returncode}'


SHIMS = ['os', 'heap', 'float']


def run(job):
    compiler, work, seed, loops, rosetta = job
    source, want = program(seed, loops)
    got, note = build_and_run(compiler, source, work / f'p{seed}', rosetta)
    if got is None:
        return seed, len(want), f'does not compile: {note}\n{source}'
    if got != want:
        i = next((i for i, w in enumerate(want) if i >= len(got) or got[i] != w), len(want))
        call = [line for line in source.splitlines() if line.startswith('#eval')][i]
        return seed, len(want), f'{call} is {got[i] if i < len(got) else "missing"}, want {want[i]} ({note})'
    return seed, len(want), None


def text(target, obj):
    """The code section of an object file."""
    if target.startswith('windows'):
        size, start = struct.unpack_from('<II', obj, 20 + 16)
    elif target.startswith('macos'):
        size, start = struct.unpack_from('<QI', obj, 32 + 72 + 40)
    else:
        table, (step, count) = struct.unpack_from('<Q', obj, 40)[0], struct.unpack_from('<HH', obj, 58)
        for at in range(table, table + step * count, step):
            _, kind, flags, _, start, size = struct.unpack_from('<IIQQQQ', obj, at)
            if kind == 1 and flags & 4:
                break
    if not 0 < start < start + size <= len(obj):
        raise SystemExit(f'{target}: no code section')
    return obj[start:start + size]


def fused(target, obj):
    """Fused multiply-add instructions in an object's code."""
    code = text(target, obj)
    if target.endswith('arm64'):
        words = [w for (w,) in struct.iter_unpack('<I', code)]
        # FMADD and its variants, then FMLA/FMLS by vector and by element.
        return sum(w >> 24 == 0x1F or w & 0xBF20FC00 == 0x0E20CC00 or w & 0xBF80B400 == 0x0F801000 for w in words)
    # VEX, map 0F38, a 66 prefix: opcodes 96..9F, A6..AF and B6..BF.
    return sum(m[1][0] & 31 == 2 and m[2][0] & 3 == 1 for m in re.finditer(rb'\xc4(?=(.)(.)[\x96-\x9f\xa6-\xaf\xb6-\xbf])', code, re.S))


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('compiler', nargs='?', type=Path, default=FIREC)
    parser.add_argument('--count', type=int, default=120, help='random programs')
    parser.add_argument('--loops', type=int, default=8, help='functions per program')
    parser.add_argument('--seed', type=int, default=0)
    parser.add_argument('--jobs', type=int, default=min(4, os.cpu_count() or 1))
    parser.add_argument('--rosetta', action='store_true', help='on a Mac with Apple silicon, run the x86-64 code')
    args = parser.parse_args()
    failures = []
    kernels = [(p.stem, p.read_text()) for p in sorted((ROOT / 'bench/hbench').glob('*.fire'))]
    sources = [('fixed', FIXED), ('row', ROW), *kernels] + [(f'random {s}', program(s, args.loops)[0]) for s in range(12)]
    for name, source in sources:
        for target in TARGETS:
            r = subprocess.run([str(args.compiler), f'--{target}'], input=source.encode(), capture_output=True, timeout=120)
            if r.returncode:
                raise SystemExit(f'{name}, {target}: {r.stderr.decode().strip()}')
            if n := fused(target, r.stdout):
                failures.append(f'{name}, {target}: {n} fused instructions')
    print(f'{len(sources)} programs for {len(TARGETS)} targets: {len(failures)} objects with fused instructions', flush=True)
    with tempfile.TemporaryDirectory(prefix='fire-rounding-') as work:
        work = Path(work)
        for name in SHIMS if args.rosetta else []:
            subprocess.run(['clang', '-arch', 'x86_64', '-O2', '-w', '-I', str(ROOT / 'runtime'), '-c',
                            str(ROOT / f'runtime/{name}.c'), '-o', str(work / f'{name}.x64.o')], check=True)
        checked = subprocess.run([str(args.compiler), '--check'], input=FIXED.encode(), capture_output=True, timeout=120)
        if checked.returncode:
            raise SystemExit(f'the contracts are not proved: {checked.stderr.decode().strip()}')
        for name, source, want in (('fixed', FIXED, FIXED_RESULTS), ('row', ROW, ['0'])):
            got, note = build_and_run(args.compiler, source, work / name, args.rosetta)
            if got != want:
                failures.append(f'{name}: the program returns {got}, want {want} ({note})')
        jobs = [(args.compiler, work, args.seed + i, args.loops, args.rosetta) for i in range(args.count)]
        with ThreadPoolExecutor(args.jobs) as pool:
            ran = list(pool.map(run, jobs))
    wrong = [f'seed {seed}: {message}' for seed, _, message in ran if message]
    print(f'{len(ran)} random programs, {sum(n for _, n, _ in ran)} results, {len(wrong)} programs differ from the model', flush=True)
    failures += wrong
    if failures:
        print('\n'.join(failures[:12]), file=sys.stderr)
        raise SystemExit(f'FAIL: {len(failures)} problems')
    print('PASS: Float code agrees with the model')


if __name__ == '__main__':
    main()
