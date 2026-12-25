#!/usr/bin/env python3
"""Random self-calling loops against a Python model, on x86-64, ARM64 (under qemu) and Windows x64 (under wine).

fuzz_regloop.py writes loops with fixed limits and one name per value. This one writes what it
leaves out: limits and strides that change, several cursors in one guard, names bound in front of
it, a second self-call behind a compound test, `let w := p`, values picked by `if`, also from what it compares, parameters that
are only passed on or swapped, tests of those in front of the others, resets, more live values than registers, 8, 32 and 64-bit accesses,
a base added to the counter, a ByteBuf that the loop hands on, words shared through Atomics in a parallel
worker or read through a View, `bool` parameters and names, ways out that bind names, branch, store and call, names bound inside a
test, functions without a loop, and unused functions in front, which move the syntax tree. The model evaluates the same tree, so it does not depend on --reference.

usage: fuzz_loops.py [--seed N] [--batches N] [--loops N] [--arm64] [--windows] [--firec PATH] [--only BATCH] [--keep DIR]
"""
import argparse
import copy
import platform
import random
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIREC = ROOT / '.fire-build/firec'
M = (1 << 64) - 1
SIZE = 64
STEPS = 4000
WORDS = SIZE + 8                                    # of a shared buffer; its last words hold the arguments
PRE = '''partial def fill(b: MutBytes, i: u64, s: u64) : u64 :=
  if i >= byteLen(b) then 0 else
  let s2 := Bit.add(Bit.mul(s, 6364136223846793005), 1442695040888963407);
  let w := byteSet(b, i, Bit.shr(s2, 33));
  fill(b, i + 1, s2)
partial def hash(b: Bytes, i: u64, h: u64) : u64 :=
  if i >= byteLen(b) then h else
  hash(b, i + 1, Bit.mul(Bit.xor(h, byteGet(b, i)), 1099511628211))
def mix(x: u64, y: u64) : u64 := let a := Bit.xor(x, Bit.shr(x, 7)); Bit.mul(a, Bit.add(a, y))
def gap(x: u64, y: u64) : u64 := if x < y then Bit.sub(y, x) else (let d := Bit.sub(x, y); Bit.xor(d, Bit.shl(d, 3)))
def twice(x: u64, y: u64) : u64 := Bit.add(Bit.mul(x, 3), Bit.mul(x, y))
partial def spin(x: u64, y: u64) : u64 := if y % 16 = 0 then x else spin(Bit.xor(Bit.mul(x, 31), y), Bit.shr(y, 1))
partial def deep(x: u64, y: u64) : u64 := let k := y % 4; if k = 0 then Bit.xor(x, 1) else Bit.add(Bit.mul(deep(x, k - 1), 5), y)
def wild(x: u64, y: u64) : bool := let d := gap(x, y); d > 9 && x != y
def look(m: MutBytes, i: u64) : u64 := if i < byteLen(m) then byteGet(m, i) else 0
def look64(m: MutBytes, i: u64) : u64 := if i < byteLen(m) / 8 then byteGet64(m, i * 8) else 0
def lookw(m: Atomics, i: u64) : u64 uses [Atomic] := if i < len(m) then atomicLoad(m, i) else 0
def lookv(m: View, i: u64) : u64 := if i < len(m) then get(m, i) else 0
def poke(m: MutBytes, i: u64, x: u64) : u64 := if i < byteLen(m) then byteSet(m, i, x) else x
def poke32(m: MutBytes, i: u64, x: u64) : u64 := if i < byteLen(m) / 4 then (let z := byteSet32(m, i * 4, x); Bit.xor(z, Bit.shl(x, 1))) else x
def poke64(m: MutBytes, i: u64, x: u64) : u64 :=
  if i < byteLen(m) / 8 then (let z := byteSet64(m, i * 8, x); Bit.add(byteGet64(m, i * 8), x)) else 0
def pokew(m: Atomics, i: u64, x: u64) : u64 uses [Atomic] := if i < len(m) then atomicAdd(m, i, x) else x
def word(k: u64, m: Atomics) : u64 uses [Atomic]
  requires k < len(m)
:= let x := Bit.mul(Bit.add(k, 77), 6364136223846793005);
  atomicStore(m, k, if k % 2 = 0 then x else Bit.shr(x, 56))
partial def hashWords(v: View, i: u64, h: u64) : u64 :=
  if i >= len(v) then h else
  hashWords(v, i + 1, Bit.mul(Bit.xor(h, get(v, i)), 1099511628211))
'''
OPS = {'add': lambda a, b: a + b & M, 'sub': lambda a, b: a - b & M, 'mul': lambda a, b: a * b & M,
       'xor': lambda a, b: a ^ b, 'and': lambda a, b: a & b, 'or': lambda a, b: a | b,
       'shl': lambda a, b: a << b & M, 'shr': lambda a, b: a >> b}
def spin(x, y):
    while y % 16:
        x, y = (x * 31 & M) ^ y, y >> 1
    return x


def deep(x, y):
    k = y % 4
    return x ^ 1 if k == 0 else deep(x, k - 1) * 5 + y & M


HELPERS = {'spin': spin, 'deep': deep, 'mix': lambda x, y: (x ^ x >> 7) * ((x ^ x >> 7) + y) & M,
           'gap': lambda x, y: y - x if x < y else (x - y) ^ (x - y) << 3 & M,
           'twice': lambda x, y: x * 3 + x * y & M, 'wild': lambda x, y: HELPERS['gap'](x, y) > 9 and x != y}
WIDTH = {'': 1, '32': 4, '64': 8, 'w': 8}           # 'w': a word of a shared buffer, by its number
CMP = {'>': lambda a, b: a > b, '<': lambda a, b: a < b, '=': lambda a, b: a == b, '>=': lambda a, b: a >= b,
       '<=': lambda a, b: a <= b, '!=': lambda a, b: a != b}


class Stray(Exception):
    """The model itself would leave the buffer: the generator broke its own guard."""


def text(e):
    k = e[0]
    if k == 'v' or k == 'c':
        return str(e[1])
    if k == 'flag':
        return 'true' if e[1] else 'false'
    if k == 'not':
        return f'!{text(e[1])}' if e[1][0] == 'v' else f'!({text(e[1])})'
    if k == 'plus':
        return f'{e[1]} {e[2]} 1'
    if k == 'div':
        return f'{text(e[1])} / {e[2]}'
    if k == 'mod':
        return f'({text(e[1])} % {e[2]})'
    if k == 'sum':                                  # the checker has to see that it fits
        return f'({text(e[1])} + {text(e[2])})'
    if k == 'arm':
        return f'({text(e[1])})'
    if k == 'if':
        return f'if {text(e[2])} {e[1]} {text(e[3])} then {text(e[4])} else {text(e[5])}'
    if k == 'when':
        return f'(if {text(e[1])} then {text(e[2])} else {text(e[3])})'
    if k == 'bind':
        return f'(let {e[1]} := {text(e[2])}; {text(e[3])})'
    if k == 'get':
        return f'atomicLoad(m, {text(e[2])})' if e[1] == 'w' else f'byteGet{e[1]}(m, {text(e[2])})'
    if k == 'look':
        return f'look{e[1]}(m, {text(e[2])})'
    if k == 'poke':
        return f'poke{e[1]}(m, {text(e[2])}, {text(e[3])})'
    if k == 'rmw':
        return f'atomic{e[1]}(m, {text(e[2])}, {text(e[3])})'
    if k == 'word':
        return f'byteBufGet{e[1]}(m, {text(e[2])})'
    if k == 'call':
        return f'{e[1]}({text(e[2])}, {text(e[3])})'
    if k == 'cmp':
        return f'{text(e[2])} {e[1]} {text(e[3])}'
    if k == '&&' or k == '||':
        return f'({text(e[1])} {k} {text(e[2])})'
    return f'Bit.{k}({text(e[1])}, {text(e[2])})'


def value(e, env, m):
    k = e[0]
    if k == 'v':
        return env[e[1]]
    if k == 'c':
        return e[1]
    if k == 'flag':
        return e[1]
    if k == 'not':
        return not value(e[1], env, m)
    if k == 'plus':
        return env[e[1]] + (1 if e[2] == '+' else -1)
    if k == 'div':
        return value(e[1], env, m) // e[2]
    if k == 'mod':
        return value(e[1], env, m) % e[2]
    if k == 'sum':
        return value(e[1], env, m) + value(e[2], env, m)
    if k == 'arm':
        return value(e[1], env, m)
    if k == 'if':
        return value(e[4] if CMP[e[1]](value(e[2], env, m), value(e[3], env, m)) else e[5], env, m)
    if k == 'when':
        return value(e[2] if value(e[1], env, m) else e[3], env, m)
    if k == 'bind':
        return value(e[3], env | {e[1]: value(e[2], env, m)}, m)
    if k == 'get' or k == 'word':
        w = WIDTH[e[1]]
        i = value(e[2], env, m) * (w if k == 'word' or e[1] == 'w' else 1)
        if i + w > len(m):
            raise Stray(text(e))
        return int.from_bytes(m[i:i + w], 'little')
    if k == 'look' or k == 'poke':                  # helpers that test the index themselves
        w = WIDTH[e[1]]
        i = value(e[2], env, m) * w
        v = value(e[3], env, m) if k == 'poke' else 0
        old = int.from_bytes(m[i:i + w], 'little') if i + w <= len(m) else None
        if k == 'look':
            return old or 0
        if old is None:
            return 0 if e[1] == '64' else v
        m[i:i + w] = (old + v & M if e[1] == 'w' else v & (1 << 8 * w) - 1).to_bytes(w, 'little')
        return {'': v & 255, '32': v & 0xffffffff ^ v << 1 & M, '64': 2 * v & M, 'w': old}[e[1]]
    if k == 'rmw':
        i, v = value(e[2], env, m) * 8, value(e[3], env, m)
        if i + 8 > len(m):
            raise Stray(text(e))
        old = int.from_bytes(m[i:i + 8], 'little')
        m[i:i + 8] = (old + v & M if e[1] == 'Add' else old - v & M if e[1] == 'Sub' else v).to_bytes(8, 'little')
        return old
    if k == 'call':
        return HELPERS[e[1]](value(e[2], env, m), value(e[3], env, m))
    if k == 'cmp':
        return CMP[e[1]](value(e[2], env, m), value(e[3], env, m))
    if k == '&&':
        return value(e[1], env, m) and value(e[2], env, m)
    if k == '||':
        return value(e[1], env, m) or value(e[2], env, m)
    return OPS[k](value(e[1], env, m), value(e[2], env, m))


class Loop:
    def __init__(s, r, n):
        s.r, s.n, s.names, s.gate = r, n, 0, None
        s.products = r.random() < .25               # many products by constants, which compilers cache
        s.calls = r.random() < .2                   # real calls between names that stay in use
        s.buf = r.random() < .3                     # takes and returns a ByteBuf, else writes a MutBytes
        s.bool = not s.buf and r.random() < .15     # answers true or false
        s.outs = [r.choice([None, None, 0, 0, 1, 7]) for _ in range(12)]    # what a way out inside the body answers
        s.styles = [r.choice([0, 0, 0, 1, 2]) for _ in range(12)]   # how each way out is written
        s.heap = not s.buf and r.random() < .3      # words that workers share, or a View if it only reads
        s.down = r.random() < .4                    # counts i to 0, else i up to a limit
        s.vs = ['i', 'n'] + ['j', 'q', 'p', 't'][:r.choice([1, 2, 2, 3, 4])]
        s.flags = ['b0', 'b1'][:r.choice([0, 0, 0, 1, 1, 2])]       # `bool` parameters
        s.start = [r.random() < .5 for _ in s.flags]
        s.marks = [('v', f) for f in s.flags]       # what is known to be a `bool` at this point
        plain = not s.buf and not s.bool
        if plain and r.random() < .2:
            return s.crowd()
        s.last = s.way([('v', v) for v in s.vs + ['s']]) if plain and r.random() < .4 else None     # after the last round
        s.marks, marks = [], s.marks
        s.leaf = s.way([('v', v) for v in s.vs + ['s']], 4) if plain and r.random() < .6 else None  # a function without a loop
        s.marks = marks
        s.tests = []                                # each: ('>=', a, b) that leaves the loop
        s.body = []                                 # ('let', name, e), ('set', width, at, e), ('leave', test, answer)
                                                    # or ('fork', test, body, arguments): a second self-call
        env = [('v', v) for v in s.vs]
        s.head = []                                 # ('let', name, e) in front of the tests, which may use the name
        for q in range(r.choice([0, 0, 0, 1, 1, 2])):
            s.head.append(('let', f'd{q}', s.index() if r.random() < .7 else s.expr(env)))
            env.append(('v', f'd{q}'))
        s.late = r.random() < .5
        first = list(env)
        reads = []
        for _ in range(r.choice([0, 1, 1, 2])):
            at = s.index()
            wide = not s.heap and r.random() < .35
            s.tests.append((at, wide))
            reads.append((at, 'w' if s.heap else '64' if wide and s.buf else r.choice(['64', '32']) if wide else ''))
        acc = ('add', ('mul', ('v', 's'), ('c', 31)), r.choice(env) if r.random() < .7 else ('arm', s.pick(env)))
        for q in range(r.choice([0, 1, 1, 2, 3])):
            x = r.random()
            e = r.choice(env) if x < .3 else s.pick(env) if x < .75 else s.expr(env)
            s.body.append(('let', f'w{q}', e))
            env.append(('v', f'w{q}'))
            if r.random() < (.4 if s.flags else .1):
                s.body.append(('let', f'g{q}_', s.flag(env)))
                s.marks = s.marks + [('v', f'g{q}_')]
            if r.random() < .15:                    # `let w := a + b; if w < a then ...`, as after an overflow
                a, b = r.choice(env[:-1]), r.choice(env[:-1])
                s.body = [b0 if b0[1] != f'w{q}' else ('let', f'w{q}', ('add', a, b)) for b0 in s.body]
                s.body.append(('leave', ('cmp', '<', ('v', f'w{q}'), r.choice([a, b])), s.way(env) if plain and r.random() < .3 else None))
        if s.calls:                                 # names from before a call in an arm that are used after it
            s.body.append(('fork', s.test(env, reads), [], s.arguments(env, r.choice(env))))
            s.calls = 2
            for q in range(r.choice([2, 3, 4, 5])):
                e = s.expr(env) if q % 2 else ('call', r.choice(['spin', 'deep']), ('call', 'mix', s.expr(env), r.choice(env)), r.choice(env))
                s.body.append(('let', f'p{q}', e))
                env.append(('v', f'p{q}'))
                acc = ('xor', ('mul', acc, ('c', 5)), env[-1]) if r.random() < .8 else acc
        if r.random() < .15:
            s.body.append(('leave', s.test(env, reads), s.way(env) if plain and r.random() < .6 else None))
        if not s.buf and r.random() < .15:
            s.body.append(('let', 'k0', s.look(env, r.choice(env))))
            env.append(('v', 'k0'))
        if r.random() < .3:
            more, body = list(env), []
            for q in range(r.choice([0, 1, 2])):
                body.append(('let', f'f{q}', s.pick(more) if r.random() < .5 else s.expr(more)))
                more.append(('v', f'f{q}'))
            sum = ('add', ('mul', ('v', 's'), ('c', 29)), r.choice(more))
            for at, w in [] if s.buf else reads:
                if r.random() < .5:
                    body.append(('set', w, at, r.choice(more + [('c', 66)])))
                else:
                    sum = ('add', sum, ('get', w, at))
            s.body.append(('fork', s.test(env, reads), body, s.arguments(more, sum)))
        writes = []
        keep = r.random() < .2                      # hands the buffer on unchanged and reads it in the same call
        for at, w in reads if s.buf else []:
            here = ('word', w, at)
            if keep:
                acc = ('add', ('mul', acc, ('c', 3)), here)
                continue
            if not writes and r.random() < .5:      # the innermost write may read the buffer that it takes
                writes.append(('set', w, at, r.choice([here, ('add', here, r.choice(env)), ('xor', r.choice(env), here)])))
                continue
            q = f'r{len(writes)}'
            s.body.append(('let', q, ('word', w, at)))
            env.append(('v', q))
            writes.append(('set', w, at, r.choice(env + [('c', 65)])))
        s.writes = writes
        for at, w in [] if s.buf else reads:
            if r.random() < (.25 if s.heap else .5):
                s.body.append(('set', w, at, r.choice(env + [('c', 65)])))
            elif s.heap and r.random() < .3:
                q = f'a{len(s.body)}'
                s.body.append(('let', q, ('rmw', r.choice(['Add', 'Add', 'Swap', 'Swap', 'Sub']), at, r.choice(env + [('c', 65)]))))
                env.append(('v', q))
            else:
                acc = ('add', acc, ('get', w, at))
        s.copies = not s.buf and r.random() < .15   # loads many values, then stores them: more than fit in registers
        if s.copies:
            w = 'w' if s.heap else r.choice(['', '32', '64'])
            k = r.randrange(3, 1 + SIZE // max(4, WIDTH[w]) + 5 * s.heap)
            step = lambda: ('c', r.randrange(WORDS) if s.heap else WIDTH[w] * r.randrange(SIZE // WIDTH[w]))
            s.body += [('let', f'g{q}', ('get', w, step())) for q in range(k)]
            held = [('v', f'g{q}') for q in range(k)]
            env += held
            for q in range(r.choice([0, 0, 2, 4, 9])):   # work on them while all of them are alive
                a, b = r.choice(held), r.choice(held + env)
                c = ('sum', r.choice(held), r.choice(held)) if w != '64' and not s.heap else ('add', a, b)
                e = r.choice([('mod', c, 1 << 32), ('mod', a, 1 << 32), ('mod', c, r.choice([7, 10, 16, 1 << 40])), c, ('add', a, b),
                              ('arm', ('if', '>', a, ('c', 0), ('sub', a, ('c', 1)), ('c', 0))), ('arm', ('if', r.choice(CMP_SOME), a, b, b, a)),
                              ('arm', ('if', r.choice(CMP_SOME), a, b, r.choice(env), r.choice(env))), ('mul', a, ('c', r.choice([3, 5, 24]))), s.expr(held + env)])
                s.body.append(('let', f'h{q}', e))
                env.append(('v', f'h{q}'))
                acc = ('xor', ('mul', acc, ('c', 3)), env[-1])
            while r.random() < .5:                       # a test and a way out that work while they are all alive
                s.body.append(('leave', s.test(env, reads), s.way(env) if plain and r.random() < .8 else None))
            s.body += [('set', 'w', step(), ('v', f'g{q}')) if s.heap else
                       ('set', r.choice([w, w, w, '', '32', '64']), ('c', 8 * r.randrange(SIZE // 8)), ('v', f'g{q}')) for q in range(k)]
        s.tail = s.arguments(env, acc)
        s.split = r.random() < .4
        s.at = r.choice([0, 0, len(s.vs) + 1, r.randrange(len(s.vs) + 2)])  # the place of the buffer among the parameters
        s.extra = (r.choice(CMP_SOME), r.choice(first), ('c', r.choice([7, 40, 999]))) if r.random() < .2 else None
        r = random.Random(str(s.tail))              # of its own, so that the seeds of the other loops keep their meaning
        if r.random() < .2:                         # a test in front whose answer stays the same: compilers ask it once
            v = r.choice(s.vs[1:])
            for tail in [s.tail] + [b[3] for b in s.body if b[0] == 'fork']:
                tail[s.vs.index(v)] = ('v', v)
            s.gate = (('cmp', r.choice(CMP_SOME), ('v', v), ('c', r.choice([1, 5, 30]))), r.choice([None, 0, 1, 7]) if plain else None)

    def arguments(s, env, acc):
        r, tail = s.r, []
        for v in s.vs:
            x = r.random()
            if v == 'i':
                e = ('plus', 'i', '-') if s.down else ('plus', 'i', '+') if x < .85 else ('add', ('v', 'i'), ('c', 1))
            elif x < (.5 if v == 'n' else .25):
                e = ('v', v)
            elif s.products and x < .8:
                e = s.expr(env)
            elif x < .7:
                e = r.choice(env)
            elif x < .8:
                e = ('c', r.choice([0, 1, 5, 30]))
            elif x < .92:
                e = ('add', r.choice(env), ('c', r.choice([1, 1, 2, 3, 8])))
            else:
                e = s.expr(env)
            tail.append(e)
        tail.append(acc)
        return tail + [s.flag(env) for _ in s.flags]

    def flag(s, env):
        """A value of type `bool`: one that is there, its opposite, a constant, a comparison or a choice of two of them."""
        r = s.r
        one = lambda: r.choice(s.marks + [('not', f) for f in s.marks] + [('flag', r.random() < .5)] + 2 * [s.test(env, [])])
        return one() if r.random() < .6 else ('when', s.test(env, []), one(), one())

    def way(s, env, deep=3):
        """An answer that takes some work: names, stores, branches and calls."""
        r, x = s.r, s.r.random()
        if deep and x < .45:
            z = f'z{s.names}'
            s.names += 1
            e = r.choice([lambda: s.look(env, r.choice(env)), lambda: s.look(env, s.expr(env)), lambda: s.look(env), lambda: s.expr(env),
                          lambda: ('call', r.choice(['spin', 'deep', 'gap', 'mix']), s.expr(env), r.choice(env))])()
            return ('bind', z, e, s.way(env if r.random() < .3 else env + 2 * [('v', z)], deep - 1))
        if deep and x < .75:
            return ('when', s.test(env, []), s.way(env, deep - 1), s.way(env, deep - 1))
        return r.choice([lambda: r.choice(env), lambda: ('c', r.choice([0, 1, 9])), lambda: s.expr(env), lambda: s.look(env, r.choice(env)),
                         lambda: ('call', r.choice(['spin', 'deep', 'gap', 'mix']), s.expr(env), r.choice(env))])()

    def crowd(s):
        """About as many names as there are registers: some stay alive, a test and a way out need more."""
        r = s.r
        s.vs = s.vs[:r.choice([2, 2, 3, 4])]
        s.tests, s.head, s.writes, s.body, s.last, s.extra, s.copies, s.late = [], [], [], [], None, None, False, False
        s.split, s.at = True, r.choice([0, 0, len(s.vs) + 1])
        env = [('v', v) for v in s.vs + ['s']]
        op = lambda a, b: (r.choice(['add', 'xor', 'sub', 'mul', 'or']), a, b)
        def all_of(names):
            e = r.choice(env)
            for v in names:
                e = (r.choice(['add', 'xor', 'sub']), ('mul', e, ('c', r.choice([3, 5, 24]))) if r.random() < .3 else e, v)
            return e
        def chain(count, last):
            """Names that are all alive when `last` is computed from their sum."""
            zs = [('v', f'z{s.names + q}') for q in range(count)]
            s.names += count
            es = [op(r.choice(env + zs[:q]), r.choice(env + [('c', r.choice([1, 7, 56]))])) for q in range(count)]
            e = last(all_of(r.sample(zs, count)))
            for z, x in reversed(list(zip(zs, es))):
                e = ('bind', z[1], x, e)
            return e
        some = lambda: ('cmp', r.choice(CMP_SOME), r.choice(env), r.choice(env + [('c', 5)]))
        rare = lambda e: ('cmp', r.choice(['=', '=', '<', '>']), ('and', e, ('c', 15)), ('c', r.choice([1, 3, 14])))
        end = lambda e: r.choice([e, ('when', some(), e, chain(r.randrange(5), lambda x: x)), ('call', r.choice(['spin', 'gap']), e, r.choice(env))])
        s.leaf = chain(r.randrange(12), end) if r.random() < .5 else None
        for q in range(r.randrange(10)):
            s.body.append(('let', f'k{q}', op(r.choice(env), r.choice(env + [('c', r.choice([3, 31, 1000]))]))))
            env.append(('v', f'k{q}'))
        for _ in range(r.choice([1, 1, 2])):
            t = chain(r.randrange(6), rare)
            t = t if r.random() < .3 else (r.choice(['&&', '||']), *r.sample([some(), t], 2)) if r.random() < .8 else ('&&', some(), ('||', t, rare(all_of([]))))
            s.body.append(('leave', t, chain(r.randrange(9), end)))
        s.tail = s.arguments(env, all_of(r.sample(env, len(env))))

    def writing(s):
        return any(w in str((s.body, s.last)) for w in ("'set'", "'rmw'", "'poke'"))

    def test(s, env, reads):
        r = s.r
        side = lambda: ('get' if not s.buf else 'word', *reversed(r.choice(reads))) if reads and r.random() < .3 else r.choice(env) if r.random() < .8 else s.expr(env)
        mark = lambda: r.choice(s.marks + [('not', f) for f in s.marks])
        one = lambda: mark() if s.marks and r.random() < .3 else ('call', 'wild', side(), side()) if r.random() < .1 else ('cmp', r.choice(CMP_SOME), side(), ('c', r.choice([0, 1, 7, 50])) if r.random() < .5 else side())
        if r.random() < .12:                        # a name that only the test knows
            z = ('v', f'z{s.names}')
            s.names += 1
            t = ('bind', z[1], side(), (r.choice(['&&', '||']), ('cmp', r.choice(CMP_SOME), z, side()), ('cmp', r.choice(CMP_SOME), side(), z)))
        else:
            t = one()
        for _ in range(r.choice([0, 1, 1, 2])):
            t = (r.choice(['&&', '||']), *r.sample([t, one()], 2))
        return t

    def index(s):
        r = s.r
        v = ('v', r.choice([v for v in s.vs if v != 'n'] + ['i'] + 3 * [b[1] for b in s.head]))
        c = r.choice([1, 2, 3, 7, 8, 12, 24])
        base = ('v', r.choice(s.vs))
        return r.choice([v, v, v, ('add', v, base), ('add', base, v), ('add', ('c', c), v), ('add', base, ('mul', v, ('c', c))),
                         ('mul', v, ('c', c)), ('add', v, ('c', c)), ('shl', v, ('c', r.choice([1, 3]))),
                         ('add', ('mul', v, ('c', c)), ('c', r.choice([1, 8]))), ('div', v, r.choice([2, 3]))])

    def expr(s, env, deep=2):
        r = s.r
        if s.products and r.random() < .6:
            return ('mul', r.choice(env), ('c', r.choice([3, 5, 7, 24, 56])))
        if s.calls == 2 and deep and r.random() < .4:
            inner = r.choice([r.choice(env), s.expr(env, deep - 1), ('call', 'mix', s.expr(env, 0), r.choice(env))])
            return ('call', r.choice(['spin', 'deep', 'deep']), inner, r.choice(env))
        if not s.buf and r.random() < .1:
            return s.look(env)
        if deep and r.random() < .15:               # a helper that the compiler inlines, or a real call
            arm = lambda: s.expr(env, deep - 1) if r.random() < .5 else r.choice(env)
            return ('call', r.choice(['mix', 'gap', 'twice'] + ['spin', 'deep'] * (s.calls != 1)), arm(), arm())
        if deep and r.random() < .25:               # a name inside an expression, whose register is free afterwards
            z = f'z{s.names}'
            s.names += 1
            k = ('c', r.choice([8, 24, 56]))
            of = ('add', ('mul', ('v', z), k), ('mul', ('v', z), k)) if r.random() < .5 else ('mul', ('v', z), k)
            return ('bind', z, s.expr(env, deep - 1), r.choice([of, s.expr(env + [('v', z)], deep - 1)]))
        if deep and r.random() < .2:                # a choice as a part of a sum
            return (r.choice(['add', 'xor', 'sub', 'mul']), *r.sample([r.choice(env), ('arm', s.pick(env))], 2))
        o = r.choice(['add', 'add', 'xor', 'mul', 'sub', 'and', 'or', 'shr'])
        if o == 'shr':
            return (r.choice(['shr', 'shr', 'shl']), r.choice(env), r.choice([('c', r.choice([1, 3, 13])), ('and', r.choice(env), ('c', 63))]))
        return (o, r.choice(env), r.choice([r.choice(env), ('c', r.choice([1, 2, 3, 10, 24])), ('c', r.choice([0x0101010101010101, 1 << 31, M]))]))

    def look(s, env, *more):
        r = s.r
        w = 'w' if s.heap else r.choice(['', '64', '32'] if more else ['', '64'])
        at = r.choice(env) if r.random() < .4 else ('and', r.choice(env), ('c', r.choice([3, 7, 63])))
        return ('poke' if more else 'look', w, at, *more)

    def pick(s, env):
        r = s.r
        a, x = r.choice(env), r.random()
        if x < .1:                                  # x - 1, but not below 0
            down = ('sub', a, ('c', 1))
            return r.choice([('if', '=', a, ('c', 0), ('c', 0), down), ('if', '!=', a, ('c', 0), down, ('c', 0)), ('if', '>', a, ('c', 0), down, ('c', 0))])
        if x < .5:                                  # the arms use what is compared: min, max, distance
            b = r.choice(env + 3 * [('c', r.choice([0, 0, 1, 2, 5]))])
            near = lambda: r.choice([a, b, a, b, ('c', 0), ('c', 1), ('sub', a, ('c', 1)), ('add', a, ('c', 1)), ('sub', b, ('c', 1)),
                                     ('sub', a, b), ('sub', b, a), ('add', a, b), ('xor', a, ('c', 1)), r.choice(env)])
            return ('if', r.choice(CMP_SOME), a, b, near(), near())
        arm = lambda: r.choice([r.choice(env), r.choice(env), ('c', r.choice([0, 1, 9])), s.expr(env)])
        if s.marks and x < .75:
            return ('when', r.choice(s.marks + [('not', f) for f in s.marks]), arm(), arm())
        return ('if', r.choice(CMP_SOME), r.choice(env), ('c', r.choice([1, 3, 7])), arm(), arm())

    def source(s):
        n = s.n
        listed = lambda m, xs: ', '.join(xs[:s.at] + [m] + xs[s.at:])
        writes = s.heap and s.writing()
        ways, ends = iter(s.styles * 9), []
        def gives(q, way):
            if way:
                return text(way)
            v = s.outs[q % 12]
            return '' if v is None else ('true' if v else 'false') if s.bool else str(v)
        def out_if(t, const, line='  '):
            """Leaves the loop when t holds, in one of several notations."""
            v = 'm' if s.buf else const if const else 's' if not s.bool else 's > 1000'
            way = next(ways)
            if way == 1 or way == 2 and v not in ('true', 'false'):
                ends.append(f') else {v}')
                return f'{line}if !({t}) then (\n'
            if way == 2:
                ends.append(')')
                return f'{line}{t} || (\n' if v == 'true' else f'{line}!({t}) && (\n'
            return f'{line}if {t} then {v} else\n'
        kind = 'ByteBuf' if s.buf else 'Atomics' if writes else 'View' if s.heap else 'MutBytes'
        size = 'byteBufLen(m)' if s.buf else 'len(m)' if s.heap else 'byteLen(m)'
        out = f'partial def L{n}({listed(f"m: {kind}", [v + ": u64" for v in s.vs + ["s"]] + [f + ": bool" for f in s.flags])}) : {"ByteBuf" if s.buf else "bool" if s.bool else "u64"}{" uses [Atomic]" if writes else ""}\n'
        out += ':=\n' if s.buf else f'  requires len(m) = {WORDS}\n:=\n' if s.heap else f'  requires byteLen(m) >= {SIZE if s.copies else 8}\n:=\n'
        t = ['i = 0' if s.down else 'i >= n']
        for at, wide in s.tests:
            if wide and s.buf:
                t += [f'{text(at)} > 2199023255551', f'Bit.add(Bit.mul({text(at)}, 8), 8) > {size}']
            else:
                t.append(f'{text(at)} > {size} - 8' if wide else f'{text(at)} >= {size}')
        if s.extra:
            t.append(f'{text(s.extra[1])} {s.extra[0]} {text(s.extra[2])}')
        head = ''.join(f'  let {q} := {text(e)};\n' for _, q, e in s.head)
        if s.gate:
            out += out_if(text(s.gate[0]), '' if s.gate[1] is None else str(s.gate[1]))
        for k, c in enumerate(t if s.split else [' || '.join(t)]):
            out += head if k == (s.late and len(t) > 1 and s.split) else ''
            out += out_if(c, text(s.last) if s.last else '')
        def lines(body, tag='_'):
            for q, b in enumerate(body):
                if b[0] == 'leave':
                    yield out_if(text(b[1]), gives(q, b[2]))
                elif b[0] == 'fork':
                    yield f'  if {text(b[1])} then\n'
                    outer = ends[:]
                    ends.clear()
                    yield '    (\n'
                    yield from ('  ' + x for x in lines(b[2], '_f'))
                    yield f'    L{n}({listed("m", [*map(text, b[3])])})' + ''.join(reversed(ends)) + ')\n  else\n'
                    ends[:] = outer
                elif b[0] == 'let':
                    yield f'  let {b[1]} := {text(b[2])};\n'
                elif b[1] == 'w':
                    yield f'  let {tag}{q} := atomicStore(m, {text(b[2])}, {text(b[3])});\n'
                else:
                    yield f'  let {tag}{q} := byteSet{b[1]}(m, {text(b[2])}, {text(b[3])});\n'
        out += ''.join(lines(s.body))
        m = 'm'
        for _, w, at, e in s.writes:
            m = f'byteBufSet{w}({m}, {text(at)}, {text(e)})'
        out += f'  L{n}({listed(m, [*map(text, s.tail)])})' + ''.join(reversed(ends)) + '\n'
        start = ['true' if f else 'false' for f in s.start]
        call = lambda m, *a: f'if L{n}({listed(m, [*a])}) then 1 else 0' if s.bool else f'L{n}({listed(m, [*a])})'
        ps = ', '.join(v + ': u64' for v in s.vs)
        then = lambda *a: f'F{n}({", ".join(a)}, r0)' if s.leaf else 'r0'
        if s.leaf and (writes or not s.heap):
            out += f'partial def F{n}(m: {kind}, {ps}, s: u64) : u64{" uses [Atomic]" if writes else ""} :=\n  {text(s.leaf)}\n'
        if s.buf:
            return out + f'''partial def W{n}({ps}) : u64 :=
  let b := byteBuf({SIZE});
  let f := fill(byteBufMutBytes(b), 0, 77);
  let c := {call("b", *s.vs, "1", *start)};
  let h := hash(byteBufBytes(c), 0, 1);
  let d := byteBufDrop(c);
  h
'''
        if s.heap:
            b = f'parFor(buffer({WORDS}), {WORDS}, word)'
            for q, v in enumerate(s.vs):
                b = f'set({b}, {SIZE + q}, {v})'
            if not writes:
                return out.replace('atomicLoad(', 'get(').replace('lookw(', 'lookv(') + f'''partial def W{n}({ps}) : u64 uses [Atomic] :=
  let b := {b};
  let r := {call("borrow(b)", *s.vs, "1", *start)};
  hashWords(borrow(b), 0, r)
'''
            return out + f'''partial def K{n}(k: u64, m: Atomics) : u64 uses [Atomic]
  requires len(m) = {WORDS}
:= let r0 := {call("m", *(f"atomicLoad(m, {SIZE + q})" for q in range(len(s.vs))), "1", *start)};
  let r := {then("m", *(f"atomicLoad(m, {SIZE + q})" for q in range(len(s.vs))))};
  let o := atomicStore(m, {WORDS - 1}, Bit.xor(atomicLoad(m, {WORDS - 1}), r));
  0
partial def W{n}({ps}) : u64 uses [Atomic] :=
  let b := parFor({b}, 1, K{n});
  hashWords(borrow(b), 0, 1)
'''
        return out + f'''partial def W{n}({ps}) : u64 :=
  let b := byteBuf({SIZE});
  let f := fill(byteBufMutBytes(b), 0, 77);
  let r0 := {call("byteBufMutBytes(b)", *s.vs, "1", *start)};
  let r := {then("byteBufMutBytes(b)", *s.vs)};
  let h := hash(byteBufBytes(b), 0, r);
  let d := byteBufDrop(b);
  h
'''

    def model(s, args):
        m, x = bytearray(8 * WORDS if s.heap else SIZE), 77
        for i in range(0 if s.heap else SIZE):
            x = x * 6364136223846793005 + 1442695040888963407 & M
            m[i] = x >> 33 & 255
        for i in range(WORDS if s.heap else 0):
            x = (i + 77) * 6364136223846793005 & M
            x = args[i - SIZE] if SIZE <= i < SIZE + len(args) else x >> 56 if i % 2 else x
            m[8 * i:8 * i + 8] = x.to_bytes(8, 'little')
        env, answer = dict(zip(s.vs, args)) | {'s': 1} | dict(zip(s.flags, s.start)), None
        for _ in range(STEPS):
            left = False
            if s.gate and value(s.gate[0], env, m):
                left, answer = True, s.gate[1]
                break
            if env['i'] == 0 if s.down else env['i'] >= env['n']:
                break
            for _, q, e in s.head:
                env[q] = value(e, env, m)
            if any((value(at, env, m) >= SIZE // 8 if s.buf else value(at, env, m) > SIZE - 8) if wide else value(at, env, m) >= (WORDS if s.heap else SIZE)
                   for at, wide in s.tests):
                break
            if s.extra and CMP[s.extra[0]](value(s.extra[1], env, m), s.extra[2][1]):
                break
            body, tail, writes = list(enumerate(s.body)), s.tail, s.writes
            while body and not left:
                q, b = body.pop(0)
                if b[0] == 'leave':
                    left = value(b[1], env, m)
                    answer = value(b[2], env, m) if left and b[2] else s.outs[q % 12]
                elif b[0] == 'fork':
                    if value(b[1], env, m):
                        body, tail, writes = list(enumerate(b[2])), b[3], []
                elif b[0] == 'let':
                    env[b[1]] = value(b[2], env, m)
                else:
                    i, w, v = value(b[2], env, m) * (8 if s.heap else 1), WIDTH[b[1]], value(b[3], env, m)
                    m[i:i + w] = (v & (1 << 8 * w) - 1).to_bytes(w, 'little')
            if left:
                break
            answer = None
            at = [(value(i, env, m) * WIDTH[w], WIDTH[w], value(v, env, m)) for _, w, i, v in writes]
            for i, w, v in at:                      # every value was read before the first write
                m[i:i + w] = (v & (1 << 8 * w) - 1).to_bytes(w, 'little')
            new = [value(e, env, m) for e in tail]
            env = dict(zip(s.vs + ['s'] + s.flags, new))
        else:
            return None                             # too long: use other arguments
        if s.last and not left:
            answer = value(s.last, env, m)
        if s.bool:
            env['s'] = int(env['s'] > 1000 if answer is None else answer > 0)
        elif answer is not None:
            env['s'] = answer
        shared = s.heap and s.writing()
        if s.leaf and (shared or not s.heap):       # called with the answer and the first arguments, or what is in their words now
            now = [int.from_bytes(m[8 * k:8 * k + 8], 'little') for k in range(SIZE, SIZE + len(args))] if s.heap else args
            env['s'] = value(s.leaf, dict(zip(s.vs, now)) | {'s': env['s']}, m)
        h = 1 if s.buf else env['s']
        if shared:
            h = 1
            m[-8:] = (int.from_bytes(m[-8:], 'little') ^ env['s']).to_bytes(8, 'little')
        for b in [int.from_bytes(m[i:i + 8], 'little') for i in range(0, len(m), 8)] if s.heap else m:
            h = (h ^ b) * 1099511628211 & M
        return h


def swap(x, old, new):
    """x with every subtree equal to `old` replaced, so that an index and its bounds test stay alike."""
    if x == old:
        return new
    return type(x)(swap(y, old, new) for y in x) if isinstance(x, (tuple, list)) else x


def trees(x):
    if isinstance(x, (tuple, list)):
        if x and x[0] in ('v', 'c', 'flag', 'not', 'plus', 'div', 'if', 'when', 'bind', 'call', 'get', 'look', 'poke', 'rmw', 'word', 'cmp', '&&', '||', *OPS):
            yield x
        for y in x:
            yield from trees(y)


def smaller(l):
    """Simpler variants of a loop: without a part, or with an expression replaced by a part of itself."""
    def variant(**parts):
        n = copy.copy(l)
        n.__dict__.update(parts)
        return n
    for part in ('extra', 'last', 'leaf'):
        if getattr(l, part):
            yield variant(**{part: None})
    if not l.split:
        yield variant(split=True)
    for k, (at, wide) in enumerate(l.tests):
        body = [b for b in l.body if not (b[0] == 'set' and b[2] == at)]
        tail = l.tail
        for w in WIDTH:
            body, tail = [swap(swap(x, ('get', w, at), ('c', 5)), ('word', w, at), ('c', 5)) for x in (body, tail)]
        yield variant(tests=l.tests[:k] + l.tests[k + 1:], body=body, tail=tail, writes=[w for w in l.writes if w[2] != at])
    for k, b in enumerate(l.body):
        if b[0] == 'fork':
            yield variant(body=l.body[:k] + b[2], tail=b[3])
            for q in range(len(b[2])):
                yield variant(body=l.body[:k] + [('fork', b[1], b[2][:q] + b[2][q + 1:], b[3])] + l.body[k + 1:])
        if b[0] != 'let':
            yield variant(body=l.body[:k] + l.body[k + 1:])
        else:
            for new in [b[2], ('c', 1)]:
                rest = [swap(x, ('v', b[1]), new) for x in (l.body[k + 1:], l.tail, l.writes)]
                yield variant(body=l.body[:k] + rest[0], tail=rest[1], writes=rest[2])
    for k in range(len(l.writes)):
        yield variant(writes=l.writes[:k] + l.writes[k + 1:])
    for k, b in enumerate(l.head):
        for new in [b[2], ('v', 'i')]:
            rest = {q: swap(getattr(l, q), ('v', b[1]), new) for q in ('tests', 'body', 'writes', 'tail', 'extra')}
            yield variant(head=l.head[:k] + swap(l.head[k + 1:], ('v', b[1]), new), **rest)
    parts = {'last': l.last, 'leaf': l.leaf, 'head': l.head, 'tests': l.tests, 'body': l.body, 'writes': l.writes, 'tail': l.tail}
    for old in sorted(set(trees(list(parts.values()))), key=lambda x: -len(str(x))):
        parts_of = [x for x in old if isinstance(x, tuple)]
        new = parts_of if old[0] in ('&&', '||') else [] if old[0] in ('cmp', 'flag') else parts_of + [('c', 1), ('v', 'i')] if old[0] not in 'vc' else [('v', 'i')] if old[0] == 'v' else []
        for x in new:
            if x != old:
                yield variant(**{k: swap(v, old, x) for k, v in parts.items()})


def shrink(loop, args, wrong):
    """The smallest loop, by greedy steps, that is still compiled wrongly for these arguments."""
    size = lambda l: len(l.source())
    progress = True
    while progress:
        progress = False
        for l in smaller(loop):
            try:
                want = l.model(args) if size(l) < size(loop) or l.split != loop.split else None
            except (Stray, KeyError, OverflowError):
                continue
            if want is not None and wrong(l, want):
                loop, progress = l, True
                break
    return loop, loop.model(args)


CMP_SOME = ['>', '<', '=', '>=', '!=']


def program(loops, unused):
    src = ''.join(f'partial def u{i}(a: u64, b: u64) : u64 := if a = 0 then b else u{i}(Bit.sub(a, 1), Bit.add(b, {i}))\n'
                  for i in range(unused)) + PRE
    want = []
    for l, calls in loops:
        src += l.source()
        for args, h in calls:
            src += f'#eval W{l.n}({", ".join(map(str, args))})\n'
            want.append(str(h))
    return src, want


# target: (compiler flag, C compiler and flags, libraries, how to run the program, C files)
SHIMS = ('os', 'heap', 'float')
WINE = ['env', '-i', 'HOME=/tmp', 'PATH=/usr/bin:/bin', 'LANG=C.UTF-8', 'WINEDEBUG=-all']
TARGETS = {platform.machine(): ([], ['cc'], ['-lm', '-pthread'], [], SHIMS),
           'linux-arm64': (['--linux-arm64'], ['aarch64-linux-gnu-gcc', '-static'], ['-lm', '-pthread'], ['qemu-aarch64'], SHIMS),
           'windows': (['--windows-x64'], ['x86_64-w64-mingw32-gcc'], [], WINE, ('os_win', 'heap', 'float'))}


def requested_targets(args):
    # platform.machine() is 'arm64' on Apple Silicon. Keep it distinct from the Linux cross build.
    return [platform.machine()] + ['linux-arm64'] * args.arm64 + ['windows'] * args.windows


def prepare(target, tmp):
    for n in TARGETS[target][4]:
        subprocess.run([TARGETS[target][1][0], '-O1', '-c', ROOT / 'runtime' / f'{n}.c', '-o', tmp / f'{n}-{target}.o'], check=True)


def build_and_run(firec, src, target, tmp, limit=20):
    """The printed values, or a string that says what went wrong."""
    flags, cc, libs, runner, shims = TARGETS[target]
    if runner is WINE:
        runner = [*WINE, f'WINEPREFIX={tmp}/wine', 'wine']
    p = subprocess.run([firec, *flags], input=src.encode(), capture_output=True)
    if p.returncode or not p.stdout:
        return 'rejected: ' + (p.stderr or p.stdout).decode(errors='replace')[:160]
    (tmp / 'a.o').write_bytes(p.stdout)
    subprocess.run([*cc, tmp / 'a.o', *(tmp / f'{n}-{target}.o' for n in shims), *libs, '-o', tmp / 'a.exe'], check=True, capture_output=True)
    try:
        q = subprocess.run([*runner, tmp / 'a.exe'], capture_output=True, text=True, errors='replace', timeout=limit)
    except subprocess.TimeoutExpired:
        return 'does not end'
    if q.returncode:
        return f'exit status {q.returncode}'
    return [x.rsplit(' = ', 1)[-1] for x in q.stdout.splitlines()]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--seed', type=int, default=1)
    ap.add_argument('--batches', type=int, default=8)
    ap.add_argument('--loops', type=int, default=12)
    ap.add_argument('--arm64', action='store_true', help='also run the Linux ARM64 code under qemu-aarch64')
    ap.add_argument('--windows', action='store_true', help='also run the Windows x64 code under wine (needs mingw-w64)')
    ap.add_argument('--firec', type=Path, default=FIREC, help='compiler to test')
    ap.add_argument('--only', type=int, help='run this batch alone')
    ap.add_argument('--first', action='store_true', help='stop at the first batch that is wrong, for a compiler broken on purpose')
    ap.add_argument('--keep', type=Path, help='write each failing program here, cut down')
    a = ap.parse_args()
    targets = requested_targets(a)
    r = random.Random(a.seed)
    done, bad, rejected = 0, [], 0
    with tempfile.TemporaryDirectory(prefix='fire-loops-') as d:
        tmp = Path(d)
        for target in targets:
            prepare(target, tmp)
        for b in range(a.batches):
            loops = []
            for k in range(a.loops):
                l, calls = Loop(r, k), []
                for _ in range(12):
                    args = [r.choice([0, 1, 2, 5, 9, 33]) if v == 'i' else r.choice([0, 1, 4, 9, 40, 100, M]) if v == 'n' else r.choice([0, 1, 3, 8, 50, M, M - 2]) for v in l.vs]
                    h = l.model(args)
                    if h is not None and len(calls) < 5:
                        calls.append((args, h))
                loops.append((l, calls))
            unused = r.randrange(4)
            for target in targets if a.only in (None, b) else []:
                src, want = program(loops, unused)
                if (got := build_and_run(a.firec, src, target, tmp, 5 if a.first else 20)) == want:
                    done += len(loops)
                    continue
                if a.first and not (isinstance(got, str) and got.startswith('rejected')):
                    print(f'seed {a.seed}: batch {b + 1} is wrong')
                    sys.exit(1)
                for one in loops:                   # something in the batch differs: find out which
                    src, want = program([one], unused)
                    got = build_and_run(a.firec, src, target, tmp)
                    done += 1
                    if isinstance(got, str) and got.startswith('rejected'):
                        rejected += 1
                        if 'prove' not in got and 'inconclusive' not in got:
                            print(got, src, sep='\n')
                    elif got != want:
                        name = f'{target}_{a.seed}_{b}_{one[0].n}'
                        bad.append(name)
                        print(f'{name}: got {got}, want {want}')
                        if a.keep:
                            def wrong(l, h, args=None):
                                src, want = program([(l, [(args or first, h)])], unused)
                                got = build_and_run(a.firec, src, target, tmp)
                                return got != want and not (isinstance(got, str) and got.startswith('rejected'))
                            first = next((x for x, h in one[1] if wrong(one[0], h, x)), None)
                            if first:
                                l, h = shrink(one[0], first, wrong)
                                src, want = program([(l, [(first, h)])], unused)
                            a.keep.mkdir(parents=True, exist_ok=True)
                            (a.keep / f'{name}.fire').write_text(f'-- expect: {" ".join(want)}\n{src}')
    print(f'seed {a.seed}: {done} loops, {len(bad)} wrong, {rejected} rejected by the checker')
    sys.exit(bool(bad))


if __name__ == '__main__':
    main()
