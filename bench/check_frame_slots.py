#!/usr/bin/env python3
"""Shared frame words (`cP` in bootstrap/frame.fire) against an oracle.

Exclusive arms of an `if` take turns on one range of frame words and saved
registers, and a let gives back the words that computed its value. What
outlives an arm has a place of its own: every nat, and in a self-tail loop the
header of every literal, slice and Stat. This check generates programs in which a
wrong plan shows: deep nested ifs, results used after them, lets that hold owners,
slices, Stats, nats and floats, calls in both arms, eight parameters and self-tail
loops. Python evaluates each program too.

Each program is built by the default and the `--reference` compiler, and word
programs also by `--system` and `--system-scalar`, for the host and, with an
aarch64 cross compiler and qemu, for linux-arm64. The arithmetic of `nat` comes
from a small C stand-in for GMP that rejects a number that is not initialized,
cleared twice, overwritten or never cleared.

    python3 -B bench/check_frame_slots.py             # what CI runs
    python3 -B bench/check_frame_slots.py --programs 60 --seed 1000
    python3 -B bench/check_frame_slots.py --mutants   # break the planner on purpose
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import math
import os
from pathlib import Path
import platform
import random
import re
import shutil
import struct
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from proof_replay import Replay  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FIREC = ROOT / '.fire-build/firec'
WORD = 1 << 64
ROUNDS = 7
STDIN = b'x' * 77  # its size is what Io.fstat reports
TARGETS = ('macos-arm64', 'macos-x64', 'linux-arm64', 'linux-x64', 'windows-x64', 'windows-arm64')

GMP = r'''
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef __int128 Big;
typedef struct { uint64_t tag; Big *value; } Nat;  /* as large as mpz_t */
#define TAG 0x6e61742d6c697665ull
static long live;
static void stop(const char *why) { fflush(stdout); fprintf(stderr, "nat: %s\n", why); _Exit(98); }
static Big *at(Nat *n) { if (n->tag != TAG) stop("not initialized or overwritten"); return n->value; }
static void finish(void) { if (live) stop("not cleared"); }
void __gmpz_init(Nat *n) {
    static int first = 1;
    if (first) { first = 0; atexit(finish); }
    if (n->tag == TAG) stop("initialized twice");
    n->tag = TAG; n->value = calloc(1, sizeof(Big)); ++live;
}
void __gmpz_clear(Nat *n) { free(at(n)); memset(n, 0, sizeof *n); --live; }
void __gmpz_set(Nat *a, Nat *b) { *at(a) = *at(b); }
void __gmpz_set_ui(Nat *a, unsigned long b) { *at(a) = b; }
int __gmpz_set_str(Nat *a, const char *s, int base) {
    Big v = 0;
    if (base != 10) stop("base");
    for (; *s; ++s) v = v * 10 + (*s - '0');
    *at(a) = v; return 0;
}
static Big quotient(Big a, Big b) { if (!b) stop("division by zero"); return a / b; }
static Big rest(Big a, Big b) { if (!b) stop("division by zero"); return a % b; }
void __gmpz_add(Nat *r, Nat *a, Nat *b) { *at(r) = *at(a) + *at(b); }
void __gmpz_sub(Nat *r, Nat *a, Nat *b) { *at(r) = *at(a) - *at(b); }
void __gmpz_mul(Nat *r, Nat *a, Nat *b) { *at(r) = *at(a) * *at(b); }
void __gmpz_fdiv_q(Nat *r, Nat *a, Nat *b) { *at(r) = quotient(*at(a), *at(b)); }
void __gmpz_mod(Nat *r, Nat *a, Nat *b) { *at(r) = rest(*at(a), *at(b)); }
void __gmpz_add_ui(Nat *r, Nat *a, unsigned long b) { *at(r) = *at(a) + b; }
void __gmpz_sub_ui(Nat *r, Nat *a, unsigned long b) { *at(r) = *at(a) - b; }
void __gmpz_mul_ui(Nat *r, Nat *a, unsigned long b) { *at(r) = *at(a) * b; }
unsigned long __gmpz_fdiv_q_ui(Nat *r, Nat *a, unsigned long b) { *at(r) = quotient(*at(a), b); return 0; }
unsigned long __gmpz_fdiv_r_ui(Nat *r, Nat *a, unsigned long b) { *at(r) = rest(*at(a), b); return 0; }
int __gmpz_cmp(Nat *a, Nat *b) { Big x = *at(a), y = *at(b); return x < y ? -1 : x > y; }
int __gmpz_cmp_ui(Nat *a, unsigned long b) { Big x = *at(a), y = b; return x < y ? -1 : x > y; }
int __gmp_printf(const char *format, ...) {
    va_list args;
    if (strcmp(format, "%s = %Zd")) stop(format);
    va_start(args, format);
    printf("%s = ", va_arg(args, char *));
    Big v = *at(va_arg(args, Nat *));
    va_end(args);
    char digits[64], *p = digits + 63;
    *p = 0;
    do *--p = (char)('0' + (int)(v % 10)); while (v /= 10);
    return printf("%s", p);
}
'''

# Known before the generated ones. `put` moves an owner, `at` and `sum` borrow.
# Calls are opaque to the solver, so the multiplications hide in one. For the
# same reason checked programs divide by powers of two.
CALLS = {False: '''partial def gap(a: u64, b: u64) : u64 := if a >= b then a - b else b - a
partial def mix(a: u64, b: u64) : u64 := Bit.add(Bit.mul(a, 7), b)
''', True: '''partial def gap(a: u64, b: u64) : u64 := if a >= b then a - b else b - a
partial def mix(a: u64, b: u64) : u64 := a * 7 + b
'''}
CHECKED_PRELUDE = CALLS[False] + '''partial def put(b: ByteBuf, x: u64) : ByteBuf :=
  if byteBufLen(b) < 17592186044416 then byteBufPush(b, x % 256) else b
partial def at(s: Bytes, i: u64) : u64 := if i < byteLen(s) then byteGet(s, i) else 300
partial def sum(s: Bytes, i: u64, a: u64) : u64 :=
  if i >= byteLen(s) then a else sum(s, i + 1, Bit.add(Bit.mul(a, 31), byteGet(s, i)))
'''


# A literal alone would be a u64.
NATS = [0, 1, 9, 1000, 10**9 + 7, WORD - 1]
NAT_PRELUDE = CALLS[False] + ''.join(f'partial def n{i}() : nat := {k}\n' for i, k in enumerate(NATS))
NAT_PRELUDE += 'partial def times(a: nat, b: nat) : nat := (a % 1000000000000) * (b % 1000000000000)\n'
# Name in the checked dialect, sign in the trusted one, meaning.
OPS = [('add', '+', lambda x, y: (x + y) % WORD), ('sub', '-', lambda x, y: (x - y) % WORD)]


def fbits(x):
    return struct.unpack('<Q', struct.pack('<d', x))[0]


def monus(a, b):
    return a - b if a > b else 0


def hashed(data):
    a = 0
    for x in data:
        a = (a * 31 + x) % WORD
    return a


class Done(Exception):
    """A self-tail call: the new arguments, instead of a nested Python call."""
    def __init__(self, args):
        self.args_ = args


class Program:
    """Random functions as (source text, Python evaluator) pairs.

    Kinds of values: u u64, b bool, n nat, o owned ByteBuf, s Bytes, t Stat.
    An environment lists (name, kind); `held` names owners that must stay put.
    Arithmetic wraps, so that few proofs are needed: `Bit.add(a, b)` where the
    text is checked and `(a + b)` in the trusted dialect, with one evaluator.
    """
    def __init__(self, seed, family, trusted=False):
        self.r = random.Random(f'{family}:{seed}')
        self.family = family
        self.names = 0
        self.funcs = []  # name, parameter kinds, result kind, evaluator, most calls it makes
        self.calls = 0  # most calls one round of the current function makes
        self.trusted = trusted
        self.source = [NAT_PRELUDE if family == 'nat' else CALLS[True] if trusted else CHECKED_PRELUDE]
        self.uses = ' uses [Io]' if family == 'checked' else ''
        self.loop, self.loops = None, set()
        self.inside = 0  # depth of `value`; the prover knows no Stat that is bound in there
        for i in range(7):
            self.function(i)
        self.evals()

    def name(self, kind):
        self.names += 1
        return f'{kind}{self.names}'

    def pick(self, env, kind):
        found = [n for n, k in env if k == kind]
        return self.r.choice(found) if found else None

    # Expressions: each returns (text, evaluator). `d` bounds the nesting.
    def atom(self, env):
        v = self.pick(env, 'u')
        if v and self.r.random() < 0.75:
            return v, lambda m, v=v: m[v]
        k = self.r.choice([0, 1, 2, 7, 8, 255, 4096, 70000, 1 << 40, WORD - 1, self.r.randrange(1000)])
        return str(k), lambda m: k

    def word(self, env, d):
        r = self.r
        if d <= 0:
            return self.atom(env)
        roll = r.random()
        if roll < 0.2:
            return self.value(env, d, 'u')
        if roll < 0.42:
            got = self.call(env, d, 'u')
            if got:
                return got
        if self.family == 'checked' and roll < 0.75:
            return self.checked_word(env, d)
        a, f = self.word(env, d - 1)
        shape = r.randrange(5)
        if shape < 2:
            m = r.choice([3, 8, 97, 1021, 65521] if self.trusted else [2, 8, 64, 1024, 65536])
            if shape == 0:
                return f'({a} / {m})', lambda e: f(e) // m
            return f'({a} % {m})', lambda e: f(e) % m
        b, g = self.word(env, d - 1)
        if shape == 2:
            return f'gap({a}, {b})', lambda e: abs(f(e) - g(e))
        if shape == 3:
            return self.mix(a, f, b, g)
        op, sign, h = r.choice(OPS)
        return f'({a} {sign} {b})' if self.trusted else f'Bit.{op}({a}, {b})', lambda e: h(f(e), g(e))

    def mix(self, a, f, b, g):
        return f'mix({a}, {b})', lambda e: (f(e) * 7 + g(e)) % WORD

    def checked_word(self, env, d):
        r = self.r
        shape = r.randrange(9)
        buffers, slices, stat = self.pick(env, 'o'), self.pick(env, 's'), self.pick(env, 't')
        if shape == 0 and slices:
            i, f = self.word(env, d - 1)
            return f'at({slices}, {i} % 8)', lambda e: (lambda s, k: s[k] if k < len(s) else 300)(e[slices], f(e) % 8)
        if shape == 1 and slices:
            return f'sum({slices}, 0, 0)', lambda e: hashed(e[slices])
        if shape == 2 and buffers:
            return f'sum(byteBufBytes({buffers}), 0, 0)', lambda e: hashed(e[buffers])
        if shape == 3 and stat:
            return f'statSize({stat})', lambda e: e[stat]
        a, f = self.word(env, d - 1)
        b, g = self.word(env, d - 1)
        if shape == 4:
            return f'Float.toI64(Float.floor(Float.sqrt(Float.fromU64({a} % 65536))))', \
                lambda e: math.isqrt(f(e) % 65536)
        if shape == 5:
            text = f'Float.add(Float.fromU64({a} % 1024), Float.mul(Float.fromU64({b} % 512), Float.fromU64(3)))'
            return text, lambda e: fbits(float(f(e) % 1024) + float(g(e) % 512) * 3.0)
        op, h = r.choice([('xor', lambda x, y: x ^ y), ('or', lambda x, y: x | y), ('and', lambda x, y: x & y)])
        return f'Bit.{op}({a}, {b})', lambda e: h(f(e), g(e))

    def nat(self, env, d):
        r = self.r
        v = self.pick(env, 'n')
        if d <= 0 or r.random() < 0.1:
            if v and r.random() < 0.7:
                return v, lambda m, v=v: m[v]
            i = r.randrange(len(NATS))
            return f'n{i}()', lambda m: NATS[i]
        roll = r.random()
        if roll < 0.25:
            return self.value(env, d, 'n')
        if roll < 0.4:
            got = self.call(env, d, 'n')
            if got:
                return got
        # Every operand is below 10^12, so the stand-in's 128 bits suffice.
        a, f = self.nat(env, d - 1)
        b, g = self.nat(env, d - 1)
        m, n = r.choice([13, 10**6 + 3, 10**12]), r.choice([17, 10**9 + 9, 10**12])
        if r.random() < 0.3:
            return f'times({a}, {b})', lambda e: f(e) % 10**12 * (g(e) % 10**12)
        op, h = r.choice([('+', lambda x, y: x + y), ('-', monus)])
        return f'({a} % {m} {op} {b} % {n})', lambda e: h(f(e) % m, g(e) % n)

    def cond(self, env, d):
        r = self.r
        if d > 1 and r.random() < 0.25:
            a, f = self.cond(env, d - 1)
            b, g = self.cond(env, d - 1)
            if r.random() < 0.5:
                return f'({a} && {b})', lambda e: f(e) and g(e)
            return f'({a} || {b})', lambda e: f(e) or g(e)
        if d > 0 and r.random() < 0.15:
            a, f = self.cond(env, d - 1)
            v = self.name('b')
            return f'(let {v} := {a}; !{v})', lambda e: not f(e)
        kind = self.nat if self.family == 'nat' and r.random() < 0.6 else self.word
        a, f = kind(env, d - 1)
        b, g = kind(env, d - 1)
        op, h = r.choice([('=', lambda x, y: x == y), ('!=', lambda x, y: x != y), ('<', lambda x, y: x < y),
                          ('<=', lambda x, y: x <= y), ('>', lambda x, y: x > y), ('>=', lambda x, y: x >= y)])
        if r.random() < 0.6 and kind == self.word:  # both sides small, so either arm can run
            return f'{a} % 4 {op} {b} % 8', lambda e: h(f(e) % 4, g(e) % 8)
        return f'{a} {op} {b}', lambda e: h(f(e), g(e))

    def scalar(self, env, d, kind):
        return (self.nat if kind == 'n' else self.word)(env, d)

    def value(self, env, d, kind):
        """An `if` or a `let` in the middle of an expression."""
        self.inside += 1
        if self.r.random() < 0.6:
            c, f = self.cond(env, d - 1)
            a, g = self.block(env, d - 1, kind)
            b, h = self.block(env, d - 1, kind)
            got = f'(if {c} then {a} else {b})', lambda e: g(e) if f(e) else h(e)
        else:
            a, f = self.block(env, d - 1, kind)
            got = f'({a})', f
        self.inside -= 1
        return got

    def call(self, env, d, kind):
        usable = [f for f in self.funcs if f[2] == kind and self.calls + f[4] <= (60 if self.loop else 400)]
        if not usable:
            return None
        name, kinds, _, run, calls = self.r.choice(usable)
        self.calls += calls
        args = []
        for k in kinds:
            if not args and name in self.loops:  # the number of rounds
                a, f = self.atom(env)
                args.append((f'{a} % {ROUNDS + 1}', lambda e, f=f: f(e) % (ROUNDS + 1)))
            elif k in 'un':
                args.append(self.scalar(env, min(d - 1, 1 if len(kinds) > 3 else 9), k))
            elif k == 's':
                args.append(self.slice(env, d - 1))
            else:
                args.append(self.owner(None, env, d - 1))
        return f"{name}({', '.join(a for a, _ in args)})", lambda e: run(*[f(e) for _, f in args])

    def slice(self, env, d):
        v, b = self.pick(env, 's'), self.pick(env, 'o')
        if d > 0 and self.r.random() < 0.35:
            c, f = self.cond(env, d - 1)
            a, g = self.slice(env, d - 1)
            z, h = self.slice(env, d - 1)
            return f'(if {c} then {a} else {z})', lambda e: g(e) if f(e) else h(e)
        roll = self.r.random()
        if v and roll < 0.3:
            return v, lambda e: e[v]
        if b and roll < 0.5:
            return f'byteBufBytes({b})', lambda e: e[b]
        if b and roll < 0.7:
            return f'byteBufSlice({b}, 0, byteBufLen({b}))', lambda e: e[b]
        text = ''.join(self.r.choice('abcxyz') for _ in range(self.r.randrange(1, 9)))
        return f'lit("{text}")', lambda e: text.encode()

    def owner(self, name, env, d):
        """A new owner made from the one called `name`, or from an empty buffer."""
        start = (name, lambda e: e[name]) if name else ('byteBuf(0)', lambda e: b'')
        env = [x for x in env if x[0] != name]
        if d > 0 and self.r.random() < 0.4:
            c, f = self.cond(env, d - 1)
            a, g = self.owner(name, env, d - 1)
            b, h = self.owner(name, env, d - 1)
            return f'(if {c} then {a} else {b})', lambda e: g(e) if f(e) else h(e)
        x, f = self.word(env, d - 1)
        return f'put({start[0]}, {x})', lambda e: start[1](e) + bytes([f(e) % 256])

    def leaf(self, env, kind):
        """Mix every variable in scope: a word that was overwritten shows here."""
        if kind == 'n':
            acc, terms = ('n1()', lambda e: 1), [v for v, k in env if k == 'n'][-6:]
            for i, v in enumerate(terms):
                acc = (lambda a, f: (f'({a} * 7 + {v} % 1000003)', lambda e, v=v: f(e) * 7 + e[v] % 1000003))(*acc)
            return acc
        acc = ('1', lambda e: 1)
        for v, k in env[-14:]:
            if k == 'u':
                x, g = v, lambda e, v=v: e[v]
            elif k == 's':
                x, g = f'sum({v}, 0, 0)', lambda e, v=v: hashed(e[v])
            elif k == 'o':
                x, g = f'sum(byteBufBytes({v}), 0, 0)', lambda e, v=v: hashed(e[v])
            elif k == 't':
                x, g = f'statSize({v})', lambda e, v=v: e[v]
            else:
                continue
            acc = self.mix(*acc, x, g)
        return acc

    def bind(self, env, d, held):
        """One `let`: text, evaluator of its value, name, kind, and the owner it moves."""
        r, roll = self.r, self.r.random()
        if self.family == 'checked' and roll < 0.5:
            if roll < 0.2:
                free = [n for n, k in env if k == 'o' and n not in held]
                old = r.choice(free) if free and r.random() < 0.7 else None
                a, f = self.owner(old, env, d - 1)
                return a, f, self.name('o'), 'o', old
            if roll < 0.38:
                a, f = self.slice(env, d - 1)
                return a, f, self.name('s'), 's', None
        if self.family == 'nat' and roll < 0.5:
            a, f = self.nat(env, d - 1)
            return a, f, self.name('n'), 'n', None
        a, f = self.word(env, d - 1)
        return a, f, self.name('v'), 'u', None

    def block(self, env, d, kind, tail=False, held=None):
        """lets, then an `if`, a self-tail call or a value of the given kind."""
        env = list(env)
        # A nested block may only borrow the owners around it.
        held = {n for n, k in env if k == 'o'} if held is None else set(held)
        steps, text = [], ''
        for _ in range(self.r.randrange(0, 3) if d > 0 else 0):
            if self.family == 'checked' and not self.inside and self.r.random() < 0.2:
                name, err = self.name('t'), self.name('v')
                create = self.r.choice(['statNew()', '(if 1 < 2 then statNew() else statNew())'])
                text += (f'let {name} := {create}; let {err} := try Io.fstat(0, mutStat({name})) '
                         'catch Io.Invalid then 1 catch Io.Failure then 2; ')
                steps += [(name, lambda e: len(STDIN)), (err, lambda e: 0)]
                env += [(name, 't'), (err, 'u')]
                continue
            a, f, name, k, moved = self.bind(env, d, held)
            text += f'let {name} := {a}; '
            steps.append((name, f))
            if moved:
                env = [x for x in env if x[0] != moved]
            if k == 's':  # the slice may borrow any of them until the block ends
                held |= {n for n, q in env if q == 'o'}
            env.append((name, k))
        if tail and (d <= 0 or self.r.random() < 0.35) and self.r.random() < 0.85:
            a, f = self.again(env, d, held)
        elif d > 0 and self.r.random() < 0.6:
            c, p = self.cond(env, d - 1)
            # An owner moves in a tail arm only if every arm ends the function.
            a, g = self.block(env, d - 1, kind, tail)
            b, h = self.block(env, d - 1, kind, tail)
            a, f = f'if {c} then {a} else {b}', lambda e: g(e) if p(e) else h(e)
        elif d > 0 and self.r.random() < 0.3:
            a, f = self.scalar(env, d - 1, kind)
        else:
            a, f = self.leaf(env, kind)

        def run(e):
            e = dict(e)
            for name, step in steps:
                e[name] = step(e)
            return f(e)
        return text + a, run

    def again(self, env, d, held):
        """Jump back with one round less."""
        name, kinds, params = self.loop
        args = []
        for i, (p, k) in enumerate(zip(params, kinds)):
            if i == 0:
                args.append((f'{p} - 1', lambda e, p=p: e[p] - 1))
            elif k in 'un':
                args.append(self.scalar(env, d if i < 3 else 0, k))
            else:  # a literal, a variable bound to one, or the parameter itself
                known = [n for n, q in env if q == 's' and n in self.literals]
                pickd = self.r.random()
                if known and pickd < 0.4:
                    args.append((known[-1], lambda e, v=known[-1]: e[v]))
                elif pickd < 0.8:
                    args.append(self.literal())
                else:
                    args.append((p, lambda e, p=p: e[p]))

        def jump(e):
            raise Done([f(e) for _, f in args])
        return f"{name}({', '.join(a for a, _ in args)})", jump

    def literal(self):
        text = ''.join(self.r.choice('pqrstu') for _ in range(self.r.randrange(1, 9)))
        return f'lit("{text}")', lambda e: text.encode()

    def function(self, i):
        r = self.r
        kind = 'n' if self.family == 'nat' and r.random() < 0.5 else 'u'
        loop = i % 3 == 2
        count = r.choice([1, 2, 3, 5, 7, 8])
        kinds = ''.join('n' if self.family == 'nat' and r.random() < 0.5 else 'u' for _ in range(count))
        if self.family == 'checked' and r.random() < 0.6:
            kinds = kinds[:6] + 's'
        if loop:
            kinds = 'u' + kinds[:7]
        params = [f'p{i}_{j}' for j in range(len(kinds))]
        env = list(zip(params, kinds))
        name = f'f{i}'
        types = {'u': 'u64', 'n': 'nat', 's': 'Bytes', 'o': 'ByteBuf'}
        head = f"partial def {name}({', '.join(f'{p}: {types[k]}' for p, k in env)}) : {types[kind]}{self.uses} :=\n  "
        depth = r.choice([3, 4, 4, 5]) if self.family != 'nat' else r.choice([2, 2, 3])  # nats never share words
        self.literals, self.calls = set(), 1
        if loop:
            self.loop = name, kinds, params
            done, f = self.leaf(env, kind)
            lead, extra = '', []
            if 's' in kinds and r.random() < 0.5:
                v = self.name('s')
                a, g = self.literal()
                lead, extra = f'let {v} := {a}; ', [(v, g)]
                self.literals.add(v)
                env.append((v, 's'))
            a, h = self.block(env, depth, kind, tail=True)
            body = f'if {params[0]} = 0 then {done} else {lead}{a}'
            self.loop = None

            def step(e):
                if e[params[0]] == 0:
                    return f(e)
                for v, g in extra:
                    e[v] = g(e)
                return h(e)

            def run(*args):
                while True:
                    try:
                        return step(dict(zip(params, args)))
                    except Done as again:
                        args = again.args_
            self.calls *= ROUNDS
            self.loops.add(name)
        else:
            body, h = self.block(env, depth, kind)

            def run(*args):
                return h(dict(zip(params, args)))
        self.source.append(f'{head}{body}\n')
        self.funcs.append((name, kinds, kind, run, self.calls))

    def evals(self):
        r = self.r
        self.cases, self.expected = [], []
        for i, (name, kinds, _, run, _) in enumerate(self.funcs):
            for _ in range(4):
                args, values = [], []
                for j, k in enumerate(kinds):
                    if k == 's':
                        a, f = self.literal()
                        values.append(f({}))
                    else:
                        v = r.choice([0, 1, 3, 7, 100, 65535, 1 << 33, WORD - 1, r.randrange(10**6)])
                        if j == 0 and i % 3 == 2:
                            v = r.randrange(ROUNDS)
                        a = str(v)
                        values.append(v)
                    args.append(a)
                self.cases.append(f"{name}({', '.join(args)})")
                self.expected.append(run(*values))

    def checked(self):
        return ''.join(self.source) + ''.join(f'#eval {c}\n' for c in self.cases)

    def system(self):
        """The trusted dialect has no #eval: main stores each word and writes them all."""
        text = ''.join(self.source) + 'partial def main(argc: u64, argv: u64) : u64 :=\n'
        text += f'  let p := sys_malloc({8 * len(self.cases)});\n'
        for i, c in enumerate(self.cases):
            text += f'  let r{i} := rtStore(p + {8 * i}, {c});\n'
        return text + f'  let w := sys_write(1, p, {8 * len(self.cases)});\n  0\n'


class Known:
    """A written program with its results."""
    def __init__(self, text, expected):
        self.cases, self.expected = re.findall(r'^#eval (.*)$', text, re.M), expected


# Shapes that random programs hit rarely, with the results they must print.
FIXED = CHECKED_PRELUDE + '''
-- The index has an effect, so it must run once even if used through its let.
partial def tick(c: MutBytes) : u64 :=
  if byteLen(c) = 0 then 0 else
  let v := byteGet(c, 0);
  let _s := byteSet(c, 0, (v + 1) % 256);
  v
partial def once(s: Bytes, c: MutBytes) : u64 :=
  if byteLen(s) < 64 || byteLen(c) = 0 then 0 else
  let off := (tick(c) % 4) * 8;
  let w := byteGet64(s, off);
  let u := byteGet64(s, off);
  Bit.and(w, 255) * 1000000 + Bit.and(u, 255) * 1000 + byteGet(c, 0)
partial def fill(b: ByteBuf, i: u64) : ByteBuf := if i >= 64 then b else fill(put(b, i), i + 1)
partial def effect() : u64 :=
  let b := fill(byteBuf(0), 0);
  let c := byteBuf(1);
  once(byteBufBytes(b), byteBufMutBytes(c))
#eval effect()
-- A literal's header outlives the round that made it.
partial def carry(n: u64, s: Bytes, a: u64) : u64 :=
  if n = 0 then Bit.add(a, sum(s, 0, 0)) else
  if n % 3 = 0 then carry(n - 1, lit("abc"), Bit.add(a, at(s, 0))) else
  if n % 3 = 1 then
    let t := lit("wxyz");
    let v := Bit.add(at(s, 1), Bit.mul(at(s, 2), Bit.add(at(s, 0), a)));
    carry(n - 1, t, Bit.add(v, at(s, at(s, 0) % 3)))
  else
    let x := Bit.add(at(lit("k"), 0), Bit.add(at(lit("mn"), 1), Bit.mul(a, at(lit("opq"), 2))));
    let y := Bit.add(Bit.mul(x, sum(lit("longer text"), 0, x)), sum(s, 0, a));
    carry(n - 1, s, Bit.xor(x, y))
#eval carry(1, lit("q"), 5)
#eval carry(11, lit("hello"), 5)
-- The left result of && and || is in its word before the right side runs.
partial def logic(a: u64, b: u64) : u64 :=
  let p := at(lit("ab"), a) > 97 && (let x := Bit.add(at(lit("cd"), b), Bit.mul(at(lit("ef"), a), 3)); x % 2 = 0);
  let q := at(lit("ab"), b) > 97 || (let x := Bit.add(at(lit("cd"), a), Bit.mul(at(lit("ef"), b), 3)); x % 2 = 0);
  (if p then 10 else 20) + (if q then 1 else 2)
#eval logic(0, 0)
#eval logic(1, 0)
#eval logic(0, 1)
#eval logic(1, 1)
-- Bounds of an array slice are read from their own words long after the let.
partial def window(a: u64, b: u64) : u64 :=
  let row := [a, b, at(lit("abc"), a % 3), 9];
  let w := slice(row, (if a > b then 1 else 0), (let x := at(lit("abc"), 0) % 2; x + 3));
  let z := if sum(lit("zzz"), 0, a) > b then at(lit("abc"), 1) else at(lit("abc"), 2);
  Bit.add(Bit.mul(len(w), 1000000), Bit.add(Bit.mul(get(w, 1), 1000), Bit.add(get(w, 0), z)))
#eval window(1, 2)
#eval window(5, 2)
'''


def fixed_expected():
    s = {'n': 11, 's': b'hello', 'a': 5}

    def at(b, i):
        return b[i] if i < len(b) else 300

    def fold(b, a=0):
        for x in b:
            a = (a * 31 + x) % WORD
        return a

    def carry(n, s, a):
        while n:
            if n % 3 == 0:
                n, s, a = n - 1, b'abc', (a + at(s, 0)) % WORD
            elif n % 3 == 1:
                v = (at(s, 1) + at(s, 2) * (at(s, 0) + a)) % WORD
                n, s, a = n - 1, b'wxyz', (v + at(s, at(s, 0) % 3)) % WORD
            else:
                x = (107 + 110 + a * 113) % WORD
                y = (x * fold(b'longer text', x) + fold(s, a)) % WORD
                n, a = n - 1, x ^ y
        return (a + fold(s)) % WORD

    def logic(a, b):
        p = b'ab'[a] > 97 and (b'cd'[b] + b'ef'[a] * 3) % 2 == 0
        q = b'ab'[b] > 97 or (b'cd'[a] + b'ef'[b] * 3) % 2 == 0
        return (10 if p else 20) + (1 if q else 2)

    def window(a, b):
        row = [a, b, b'abc'[a % 3], 9][1 if a > b else 0:97 % 2 + 3]
        z = 98 if fold(b'zzz', a) > b else 99
        return (len(row) * 1000000 + row[1] * 1000 + row[0] + z) % WORD
    return [1, carry(1, b'q', 5), carry(s['n'], s['s'], s['a']), logic(0, 0), logic(1, 0), logic(0, 1),
            logic(1, 1), window(1, 2), window(5, 2)]


def wide(arms):
    """A dispatcher whose arms need far more than one frame together, but little each."""
    text = 'partial def g(a: u64, b: u64) : u64 := if a > b then a - b else (b - a) / 3\n'
    text += 'partial def run(n: u64, op: u64, a: u64, b: u64) : u64 :=\n  if n = 0 then a % 1000003 + b % 65521 else\n'
    for i in range(arms):
        text += (f'  if op = {i} then (let x := g(g(a, {i}), g(b, {i + 1})); let y := g(x, g(a, b)); let z := g(y, g(x, b));\n'
                 f'    run(n - 1, (x % 1009 + y % 1013) % {arms}, z, g(x, y))) else\n')
    text += '  g(a, b)\n#eval run(50, 0, 123456, 7)\n#eval run(1000, 3, 1, 999999999999)\n'

    def g(a, b):
        return a - b if a > b else (b - a) // 3

    def run(n, op, a, b):
        while n:
            x = g(g(a, op), g(b, op + 1))
            y = g(x, g(a, b))
            n, op, a, b = n - 1, (x % 1009 + y % 1013) % arms, g(y, g(x, b)), g(x, y)
        return a % 1000003 + b % 65521
    return text, [run(50, 0, 123456, 7), run(1000, 3, 1, 999999999999)]


# Ways to break the planner. Each must make at least one program fail.
MUTANTS = {
    'forget the longer arm': ('put(200,xMx(t,ce(200)))+', 'put(200,ce(200))+'),
    'forget the registers of the longer arm': ('put(211,xMx(u,ce(211)))', 'put(211,ce(211))'),
    'share the words of a nat': ('else if e6(e)=3 then b6(e)else cgSl(1);put(e+9,m)', 'else cgSl(e6(e));put(e+9,m)'),
    'share a header that a jump carries': ('put(298,if e!=0&&cgRe(e,ce(202))then 1 else 0)', 'put(298,0)'),
    'put the result inside the arms': ('else cgSl(1);put(e+9,m)', 'else if a=8 then(let x:=cgSl(1);r)else cgSl(1);put(e+9,m)'),
    'give back the word of the let too': ('let i:=cgFree(s+8);put(d+9,s)', 'let i:=cgFree(s);put(d+9,s)'),
    'forget the largest frame': ('put(200,xMx(ce(287),ce(200)))', 'ce(200)'),
    'give back the bounds of an array slice': ('!arLo(d)&&(', 'ce(d)!=30&&('),
    'reserve a word too little for a header': ('let c:=put(200,b+a);b', 'let c:=put(200,b+a-8);b'),
}


class Checker:
    def __init__(self, scratch, compiler):
        self.scratch, self.compiler = Path(scratch), compiler
        self.replay = Replay(scratch)
        self.refused = set()  # random programs whose nats need more than one frame holds
        host = {('Linux', 'x86_64'): 'linux-x64', ('Linux', 'aarch64'): 'linux-arm64',
                ('Darwin', 'arm64'): 'macos-arm64', ('Darwin', 'x86_64'): 'macos-x64'}.get(
                    (platform.system(), platform.machine()))
        if not host:
            raise SystemExit('check_frame_slots.py needs Linux or macOS')
        self.runs = [(host, ['cc'], [])]
        cross, qemu = shutil.which('aarch64-linux-gnu-gcc'), shutil.which('qemu-aarch64-static') or shutil.which('qemu-aarch64')
        if host == 'linux-x64' and cross and qemu:
            self.runs.append(('linux-arm64', [cross, '-static'], [qemu]))
        (self.scratch / 'gmp.c').write_text(GMP)
        for target, cc, _ in self.runs:
            for source in (ROOT / 'runtime/os.c', ROOT / 'runtime/heap.c', ROOT / 'runtime/float.c', self.scratch / 'gmp.c'):
                subprocess.run([*cc, '-std=gnu11', '-O2', '-pthread', '-c', source, '-o',
                                self.scratch / f'{target}-{source.stem}.o'], check=True)

    def execute(self, target, cc, emulator, name, flags, text, key):
        """Returns what went wrong, or the printed values."""
        built = self.replay.compile(self.compiler, [f'--{target}', *flags], text.encode(), key)
        if built.returncode:
            return f'compiler: {built.stderr.decode()[:300]}'
        exe = self.scratch / name
        exe.with_suffix('.o').write_bytes(built.stdout)
        runtime = [self.scratch / f'{target}-{x}.o' for x in ('os', 'heap', 'float', 'gmp')]
        subprocess.run([*cc, exe.with_suffix('.o'), *runtime, '-pthread', '-lm', '-o', exe], check=True)
        with open(self.scratch / 'stdin') as stdin:
            try:
                ran = subprocess.run([*emulator, exe], stdin=stdin, capture_output=True, timeout=60)
            except subprocess.TimeoutExpired:
                return 'timeout'
        exe.unlink()
        if ran.returncode:
            return f'exit {ran.returncode}: {ran.stderr.decode()[:200]}'
        if '--system' in flags or '--system-scalar' in flags:
            return list(struct.unpack(f'<{len(ran.stdout) // 8}Q', ran.stdout))
        return [int(x) for x in re.findall(r' = (\d+)$', ran.stdout.decode(), re.M)]

    def compare(self, title, key, text, modes, program):
        """One program in several modes for every target; returns what went wrong."""
        failures, cases, expected = [], program.cases, program.expected
        for target, cc, emulator in self.runs:
            for mode in modes:
                name = f'{key}-{target}{mode}'.replace('--', '-')
                got = self.execute(target, cc, emulator, name, [mode] if mode else [], text, f'{key}{mode}')
                if got != expected:
                    where = f"{title} {target} {mode or 'default'}"
                    if isinstance(got, str) or len(got) != len(expected):
                        failures.append(f'{where}: {got}')
                    else:
                        i = next(i for i, (a, b) in enumerate(zip(got, expected)) if a != b)
                        failures.append(f'{where}: {cases[i]} = {got[i]}, expected {expected[i]}')
        return failures

    def generated(self, family, seed):
        p = Program(seed, family)
        failures = self.compare(f'{family} seed {seed}', f'{family}{seed}', p.checked(), ('', '--reference'), p)
        if family == 'word':
            p = Program(seed, family, trusted=True)
            failures += self.compare(f'{family} seed {seed}', f'{family}{seed}', p.system(), ('--system', '--system-scalar'), p)
        if family == 'nat':  # a nat takes many words and shares none, so such a program can be too large
            large = [f for f in failures if 'function frame exceeds' in f]
            self.refused.update([seed] * bool(large))
            failures = [f for f in failures if f not in large]
        return failures

    def all(self, first, count):
        self.refused.clear()
        (self.scratch / 'stdin').write_bytes(STDIN)
        text, expected = wide(60)
        checked = '', '--reference'
        jobs = [lambda: self.compare('fixed', 'fixed', FIXED, checked, Known(FIXED, fixed_expected())),
                lambda: self.compare('wide', 'wide', text, checked, Known(text, expected)),
                lambda: self.wide_everywhere(text)]
        for i in range(count):
            family = ('word', 'checked', 'nat')[i % 3]
            jobs.append(lambda family=family, seed=first + i: self.generated(family, seed))
        with ThreadPoolExecutor(max_workers=max(2, len(os.sched_getaffinity(0)) if hasattr(os, 'sched_getaffinity')
                                                else os.cpu_count() or 2)) as pool:
            return [f for failures in pool.map(lambda job: job(), jobs) for f in failures]

    def wide_everywhere(self, text):
        """No target may refuse the dispatcher for the size of its frame."""
        failures = []
        for target in TARGETS:
            built = self.replay.compile(self.compiler, [f'--{target}'], text.encode(), f'wide-{target}')
            if built.returncode:
                failures.append(f'wide {target}: {built.stderr.decode().strip()}')
        return failures


def mutant(scratch, old, new):
    """The current compiler builds one whose planner is wrong."""
    text, count = '', 0
    for source in sorted((ROOT / 'bootstrap').glob('*.fire')):
        part = source.read_text()
        count += part.count(old)
        text += ''.join(line for line in part.replace(old, new).splitlines(True) if not line.lstrip(' \t').startswith('--'))
    if count != 1:
        raise SystemExit(f'the planner no longer contains one {old!r}')
    obj, exe = Path(scratch) / 'compiler.o', Path(scratch) / 'compiler'
    obj.write_bytes(subprocess.run([FIREC, '--system'], input=text.encode(), stdout=subprocess.PIPE, check=True).stdout)
    subprocess.run(['/bin/sh', ROOT / 'bootstrap/link.sh', 'compiler', obj, exe], check=True)
    return exe


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('compiler', nargs='?', type=Path, default=FIREC)
    parser.add_argument('--seed', type=int, default=0)
    parser.add_argument('--programs', type=int, default=24)
    parser.add_argument('--mutants', action='store_true', help='also check that broken planners are noticed')
    parser.add_argument('--show', metavar='FAMILY', help='print the program of --seed and stop')
    args = parser.parse_args()
    if args.show:
        print(Program(args.seed, args.show).checked())
        return 0
    with tempfile.TemporaryDirectory(prefix='fire-frame-slots-') as scratch:
        checker = Checker(scratch, args.compiler.resolve())
        failures = checker.all(args.seed, args.programs)
        for f in failures:
            print(f'FAIL: {f}', file=sys.stderr)
        if failures:
            return 1
        names = ', '.join(t for t, _, _ in checker.runs)
        large = f' ({len(checker.refused)} too large for a frame on some target)' if checker.refused else ''
        print(f'PASS: {args.programs} generated programs{large} and 2 fixed ones agree with the oracle on {names}')
        for title, (old, new) in MUTANTS.items() if args.mutants else ():
            checker.compiler = mutant(scratch, old, new)
            failures = checker.all(args.seed, args.programs)
            if not failures:
                print(f'FAIL: nothing noticed this mutant: {title}', file=sys.stderr)
                return 1
            print(f'PASS: noticed {title!r} in {len(failures)} runs, first {failures[0][:140].strip()}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
