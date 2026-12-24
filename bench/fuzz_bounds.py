#!/usr/bin/env python3
"""Loops that index directly, with one to three tokens changed by chance.

The compiler finds facts about loops by itself (bootstrap/stmt.fire). A wrong fact would accept a program that reads
outside of a text or overflows. So each changed program runs in the small interpreter below, with many inputs. If one of
them leaves the bounds, overflows or divides by 0, the compiler has to refuse the program. If it accepts the program,
its results have to be those of the interpreter.

  python3 bench/fuzz_bounds.py --seed 1 --count 2000 [--arm64]
"""
import argparse
import random
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fuzz_statements import ROOT, run

M = 2**64 - 1
WRAP = '%'          # += and -= wrap; '': they stop
SEEDS = '''
def f(s: Bytes, p: u64, q: u64): u64 := { let i := 0; let t := 0; while i + 1 < len(s) { if s[i] > s[i + 1] { t += 1; } i += 1; } t }
def f(s: Bytes, p: u64, q: u64): u64 := { let t := 0; let i := len(s); while i > 0 { i -= 1; t = t *% 31 +% s[i]; } t }
def f(s: Bytes, p: u64, q: u64): u64 := { let n := len(s); for i in 0..n / 2 { if s[i] != s[n - 1 - i] { return i; } } n }
def f(s: Bytes, p: u64, q: u64): u64 := { let i := 0; let j := len(s); while i < j { j -= 1; if s[i] != s[j] { return 0; } i += 1; } i +% j }
def f(s: Bytes, p: u64, q: u64): u64 := { let i := 0; let j := len(s); while i < j && s[i] = p { i += 1; } while j > i && s[j - 1] = p { j -= 1; } i *% 100 +% j }
def f(s: Bytes, p: u64, q: u64): u64 := { let i := 0; let j := len(s); while i + 1 < j { let x := s[i] + s[j - 1]; if x = p { return i; } if x < p { i += 1; } else { j -= 1; } } j }
def f(s: Bytes, p: u64, q: u64): u64 := { let lo := 0; let hi := len(s); while lo < hi { let mid := (lo + hi) / 2; if s[mid] < p { lo = mid + 1; } else { hi = mid; } } lo }
def f(s: Bytes, p: u64, q: u64): u64 := { let lo := 0; let hi := len(s); while lo < hi { let mid := lo + (hi - lo) / 2; if s[mid] <= p { lo = mid + 1; } else { hi = mid; } } hi }
def f(s: Bytes, p: u64, q: u64): u64 := { let i := 0; let t := 0; while i < len(s) { let j := i; while j < len(s) && s[j] = s[i] { j += 1; } t = t *% 10 +% (j - i); i = j; } t }
def f(s: Bytes, p: u64, q: u64): u64 := { let n := len(s); let t := 0; for i in 0..n { for j in i + 1..n { if s[i] = s[j] { t += 1; } } } t }
def f(s: Bytes, p: u64, q: u64): u64 := { let n := len(s); let t := 0; if p > n { return 7; } for i in 0..n - p + 1 { for j in i..i + p { t = t *% 3 +% s[j]; } } t }
def f(s: Bytes, p: u64, q: u64): u64 := { let t := 0; let n := len(s); if p < n && p + 3 <= n { for j in p..p + 3 { t = t *% 1000 +% s[j]; } } t }
def f(s: Bytes, p: u64, q: u64): u64 := { let t := 0; if p > len(s) { return 0; } for i in 0..len(s) - p { if s[i] = s[i + p] { t += 1; } } t }
def f(s: Bytes, p: u64, q: u64): u64 := { let t := 0; if q > len(s) || p > q { return 0; } let m := q - p; for i in 0..m { t = t *% 7 +% s[q - 1 - i]; } t }
def f(s: Bytes, p: u64, q: u64): u64 := { let k := max(p, 1); let t := 0; for i in 0..q % 9 { t += i / k; } t }
def f(s: Bytes, p: u64, q: u64): u64 := { let k := if p = 0 { 1 } else { p }; let t := 0; for i in 0..q % 9 { t += i % k; } t }
def f(s: Bytes, p: u64, q: u64): u64 := { let a := 1; let b := 0; for x in bytes(s) { a = (a + x) % 65521; b = (b + a) % 65521; } b * 65536 + a }
def f(s: Bytes, p: u64, q: u64): u64 := { let d := "0123456789abcdef"; let t := 0; for i in 0..4 { t = t *% 7 +% d[(p / 16) % 16]; } t }
def f(s: Bytes, p: u64, q: u64): u64 := { let d := "abcde"; let t := 0; for x in bytes(s) { for i in 0..5 { if d[i] = x { t = i; } } } t }
def f(s: Bytes, p: u64, q: u64): u64 := { let n := min(len(s), p); let i := 0; while i < n && s[i] != q { i += 1; } i }
def f(s: Bytes, p: u64, q: u64): u64 := { let i := 0; let k := 0; let t := 0; while i < len(s) && k < 3 { if s[i] > p { k += 1; t += s[i]; } i += 1; } t +% k * 10 }
def f(s: Bytes, p: u64, q: u64): u64 := { let t := 0; let i := p; let n := len(s); while i < n { t = t ^ s[i]; i += 2; } t }
def f(s: Bytes, p: u64, q: u64): u64 := { let z := 7; let t := 0; for i in 0..3 { for x in bytes(s) { z = x % 5; } t = t *% 3 +% z; } z +% t }
def f(s: Bytes, p: u64, q: u64): u64 := { let t := 0; let i := len(s); let j := i; while i > 0 { i -= 1; if s[i] = p { j = i; } } for k in j..len(s) { t += 1; } t }
def f(s: Bytes, p: u64, q: u64): u64 := { let t := 0; for i in 0..len(s) { let j := i; while j > 0 { j -= 1; if s[j] > s[i] { t += 1; } } } t }
def f(s: Bytes, p: u64, q: u64): u64 requires p <= len(s) := { let t := 0; while p > 0 { p -= 1; t = t *% 31 +% s[p]; } t }
def f(s: Bytes, p: u64, q: u64): u64 requires p <= q && q <= len(s) := { let t := 0; while p < q { t = t *% 31 +% s[p]; p += 1; } t }
def f(s: Bytes, p: u64, q: u64): u64 := { let t := 0; if p <= len(s) { while p > 0 { p -= 1; t = t *% 31 +% s[p]; } } t +% p }
def f(s: Bytes, p: u64, q: u64): u64 := { let lo := 0; let hi := len(s); while lo < hi { let mid := (lo + hi) / 2; if s[mid] < p { lo = mid + 1; } else { hi = mid; } } len(s) - lo }
def f(s: Bytes, p: u64, q: u64): u64 := { let i := 0; while i < len(s) && s[i] != p { i += 1; } len(s) - i }
def f(s: Bytes, p: u64, q: u64): u64 := { let n := p % 50; let b := byteBufFill(n, 1); let t := 0; for i in 2..n { if b[i] = 1 { t += 1; let j := i + i; while j < n { set(b, j, 0); j += i; } } } t }
def f(s: Bytes, p: u64, q: u64): u64 := { let b := byteBuf(q); for i in 0..q { set(b, i, i % 5); } let t := 0; for i in 0..q { t = t *% 3 +% b[i]; } t }
def f(s: Bytes, p: u64, q: u64): u64 := { let n := len(s); let b := byteBuf(n); for k in 0..n { set(b, k, s[k]); } let i := 0; let j := len(b); while i < j { j -= 1; let x := b[i]; set(b, i, b[j]); set(b, j, x); i += 1; } let t := 0; for k in 0..n { t = t *% 31 +% b[k]; } t }
def f(s: Bytes, p: u64, q: u64): u64 := { let n := len(s); let b := byteBuf(n); for k in 0..n { set(b, k, s[k]); } for i in 0..n { for j in i + 1..n { if b[j] < b[i] { let x := b[i]; set(b, i, b[j]); set(b, j, x); } } } let t := 0; for k in 0..n { t = t *% 31 +% b[k]; } t }
def f(s: Bytes, p: u64, q: u64): u64 := { let n := q % 20 + 1; let b := byteBuf(n); set(b, 0, 1); for i in 0..len(s) { for j in 1..n { set(b, j, (b[j - 1] + b[j]) % 7); } } b[n - 1] }
def f(s: Bytes, p: u64, q: u64): u64 := { let b := byteBuf(256); for x in bytes(s) { set(b, x, b[x] + 1); } let t := 0; for i in 97..100 { t = t *% 10 +% b[i]; } t }
def f(s: Bytes, p: u64, q: u64): u64 := { let n := p % 7 + 2; let b := byteBuf(n * 2); for i in 0..n { set(b, i, i); set(b, i + n, i + 1); } let t := 0; let j := len(b); while j > n { j -= 1; t = t *% 5 +% b[j]; } t }
def f(s: Bytes, p: u64, q: u64): u64 := { let b := byteBuf(p); if q < p { set(b, q, 9); return b[q] + b[p - 1]; } len(b) }
def f(s: Bytes, p: u64, q: u64): u64 := { let b := byteBuf(8); let n := 0; for i in 0..3 { for x in bytes(s) { set(b, x % 8, i); n += 1; } } n % 100 +% b[p % 8] }
def f(s: Bytes, p: u64, q: u64): u64 := { let b := byteBuf(4); let d := byteBuf(0); for i in 0..p % 5 { for j in 0..q % 5 { set(b, j % 4, i); push(d, b[i % 4]); } } let t := 0; for k in 0..len(d) { t = t *% 3 +% d[k]; } t }
def f(s: Bytes, p: u64, q: u64): u64 := { let b := byteBuf(16); let n := 0; for i in 0..3 { for j in 0..q % 7 { want(byteBufMutBytes(b), 16); n = n +% j; } } n }
def f(s: Bytes, p: u64, q: u64): u64 := { let b := byteBuf(16); let d := byteBuf(0); for i in 0..3 { for j in 0..q % 7 { want(byteBufMutBytes(b), 16); push(d, 1); } want(byteBufMutBytes(b), 9); } len(d) }
def f(s: Bytes, p: u64, q: u64): u64 := { let b := byteBuf(9); let i := 0; let n := len(s); while i < n { let k := 0; while i < n && s[i] != 98 { k = k *% 31 +% s[i]; set(b, k % 9, 1); i += 1; } set(b, k % 9, 2); i += 1; } b[0] *% 9 +% b[p % 9] }
def f(s: Bytes, p: u64, q: u64): u64 := { let n := 0; for i in 0..4 { let b := byteBuf(5); for x in bytes(s) { set(b, x % 5, i); n += 1; if x = p { break; } } n = n *% 2 +% len(b) % 1; } n }
def f(s: Bytes, p: u64, q: u64): u64 := { let n := len(s); let b := byteBuf(n + 1); let t := 0; for i in 0..n { let k := i; let m := i; for j in 0..n { let x := b[j]; k = min(k, x) +% 1; if s[j] = s[i] { k = m; } set(b, j, k); m = x; } t = t *% 7 +% b[n]; } t }
def f(s: Bytes, p: u64, q: u64): u64 := { let n := p % 6 + 1; let b := byteBuf(n); let i := 0; let k := 0; let t := 0; while i < 4 { let j := 0; while j < n { t = t +% b[j]; set(b, j, i); k += 1; j += 1; } i += 1; } t *% 10 +% k }
def f(s: Bytes, p: u64, q: u64): u64 := { let b := byteBuf(6); let d := byteBuf(3); let t := 0; for i in 0..3 { for j in 0..q % 9 { if j % 3 = 1 { continue; } set(b, j % 6, i); set(d, j % 3, b[i]); t += 1; } t = t *% 5 +% d[i]; } t }
def f(s: Bytes, p: u64, q: u64): u64 := { let b := byteBuf(2); let n := 0; for i in 0..3 { for x in bytes(s) { push(b, x); n += 1; } if n < len(b) { set(b, n, 7); } } if len(b) > n { n = b[n]; } len(b) *% 10 +% n }
def f(s: Bytes, p: u64, q: u64): u64 := { let d := byteBuf(0); let t := 0; let i := 0; while i < len(s) { let j := i; while j < len(s) && s[j] = s[i] { push(d, j); j += 1; t += 1; } i = j; } if len(d) > p { t = t +% d[p]; } t }
def f(s: Bytes, p: u64, q: u64): u64 := { let b := byteBuf(7); let n := 0; for i in 0..3 { for j in 0..q % 5 { set(b, j, n % 9); n += 1; } for k in 0..p % 5 { set(b, k + 2, i); n = n *% 3 +% b[k]; } } n }
def f(s: Bytes, p: u64, q: u64): u64 := { let b := byteBuf(7); let d := byteBuf(7); let t := 0; for i in 0..3 { for j in 0..7 { set(b, j, i + j); t = t +% d[j]; } for x in bytes(s) { set(d, x % 7, b[x % 7]); t = t *% 3 +% x; } for k in 0..7 { set(b, k, d[6 - k]); t = t *% 5 +% b[k]; } } t }
def f(s: Bytes, p: u64, q: u64): u64 := { let n := 0; for i in 0..3 { let k := p; let b := byteBuf(9); if k < len(b) { for j in 0..q % 5 { set(b, k, 1); k = k / 2; n += j; } set(b, p, 1); n = n *% 3 +% b[4]; } } n }
def f(s: Bytes, p: u64, q: u64): u64 := { let b := byteBuf(8); let n := 0; for i in 0..3 { for j in 0..q % 5 { set(b, 5, 1); n = n *% 3 +% j; if j = 1 { continue; } n += b[j]; } if len(b) > 5 { set(b, 5, 1); } b = byteBuf(8); } n }
def f(s: Bytes, p: u64, q: u64): u64 := { let b := byteBuf(5); let t := 0; for x in bytes(s) { t = t *% 3 +% mark(b, x % 5); } t +% b[p % 5] }
def f(s: Bytes, p: u64, q: u64): u64 := { let b := byteBuf(q % 9); let t := add(b, p); let n := len(b); for i in 0..n { t = t *% 3 +% b[i]; mark(b, i); } t }
def f(s: Bytes, p: u64, q: u64): u64 := { let b := byteBuf(4); let d := byteBuf(4); let t := twice(b, d); mark(b, 3); b[3] +% t *% 7 +% len(d) }
def f(s: Bytes, p: u64, q: u64): u64 := { let b := byteBuf(6); let t := 0; if p > 3 { mark(b, q); } else { t = deep(b, p); } b[5] +% t }
def f(s: Bytes, p: u64, q: u64): u64 := { let b := byteBuf(3); let t := add(b, p); if q < len(b) { t = mark(b, q); set(b, q, t); } less(b); if len(b) > 2 { t = t *% 9 +% b[2]; } t }
def f(s: Bytes, p: u64, q: u64): u64 := { let b := byteBuf(8); let i := len(b); let t := 0; while i > 0 { i -= 1; mark(b, i); t = t *% 3 +% b[i]; } t }
def f(s: Bytes, p: u64, q: u64): u64 := { let b := byteBuf(4); let t := 0; for i in 0..3 { for j in 0..4 { t = t +% mark(b, j); set(b, j, t); } } t }
def f(s: Bytes, p: u64, q: u64): u64 := { let b := byteBuf(4); let t := if p > 2 { mark(b, 1) } else { deep(b, 2) }; t *% 5 +% b[3] }
def f(s: Bytes, p: u64, q: u64): u64 := { let b := byteBuf(9); let d := byteBuf(2); let t := one(d, q); for i in 0..9 { mark(b, i); t = t *% 3 +% b[8 - i]; add(d, i); } t +% len(d) }
'''.strip().split('\n')


# A function that needs something of a buffer that it changes in place, and some that hand a changed buffer back. The
# compiler finds out which of them keep its length: `mark`, `deep` and the first buffer of `twice`.
WANT = '''def want(a: MutBytes, n: u64): u64 requires n <= len(a) := len(a)
def mark(b: ByteBuf, i: u64): u64 := { if i < len(b) { set(b, i, b[i] +% 1); return b[i]; } 1 }
def add(b: ByteBuf, x: u64): u64 := { push(b, x); len(b) }
def less(b: ByteBuf): u64 := { if len(b) = 0 { return 7; } b := byteBufTrunc(b, len(b) - 1); len(b) }
def some(b: ByteBuf, x: u64): u64 := { if x > 2 { less(b); } else { mark(b, x); } x }
def twice(b: ByteBuf, d: ByteBuf): u64 := { mark(b, 1); add(d, len(b)); len(d) }
def deep(b: ByteBuf, n: u64): u64 := { if n % 4 = 0 { return 0; } mark(b, n % 4); let r := deep(b, n - 1); r +% 1 }
def one(b: ByteBuf, n: u64): u64 := { if n % 4 = 0 { return 1; } mark(b, n % 4); other(b, n - 1) }
def other(b: ByteBuf, n: u64): u64 := { if n % 4 = 0 { return 2; } less(b); one(b, n - 1) }
'''


def mark(b, i):
    if i < len(b):
        b[i] = b[i] + 1 & 255
        return b[i]
    return 1


def add(b, x):
    b.append(x & 255)
    return len(b)


def less(b):
    if not b:
        return 7
    b.pop()
    return len(b)


def some(b, x):
    less(b) if x > 2 else mark(b, x)
    return x


def twice(b, d):
    mark(b, 1)
    return add(d, len(b))


def deep(b, n):
    for i in range(n % 4, 0, -1):
        mark(b, i)
    return n % 4


def one(b, n):
    for i in range(n % 4, 0, -1):
        less(b) if (n % 4 - i) % 2 else mark(b, i)
    return 1 + n % 4 % 2


def other(b, n):
    for i in range(n % 4, 0, -1):
        mark(b, i) if (n % 4 - i) % 2 else less(b)
    return 2 - n % 4 % 2


GIVING = {f.__name__: f for f in (mark, add, less, some, twice, deep, one, other)}


class Bad(Exception):
    """The program leaves the bounds, overflows or divides by 0."""


class Long(Exception):
    """The program runs too long to be judged."""


class Stop(Exception):
    """byteBuf(n) stops the program, or needs too much memory for a test."""


class Return(Exception):
    """`return` with its value."""


class Break(Exception):
    """`break` out of a loop."""


class Continue(Exception):
    """`continue` with the next round."""


TOKEN = re.compile(r'\s*("[^"]*"|\d+|\w+|:=|\+=|-=|\+%|-%|\*%|\.\.|&&|\|\||!=|<=|>=|.)')
LEVELS = [('||',), ('&&',), ('=', '!=', '<', '<=', '>', '>='), ('^',), ('+', '-', '+%', '-%'), ('*', '/', '%', '*%')]


class Parser:
    """The part of Fire that SEEDS uses, as nested tuples."""
    def __init__(self, tokens):
        self.t, self.i = tokens, 0

    def eat(self, x=None):
        y = self.t[self.i]
        if x is not None and y != x:
            raise SyntaxError(y)
        self.i += 1
        return y

    def block(self):
        out = []
        self.eat('{')
        while self.t[self.i] != '}':
            out.append(self.statement())
        self.eat('}')
        return out

    def statement(self):
        a, b = self.t[self.i], self.t[self.i + 1]
        if a in ('break', 'continue'):
            self.eat()
            self.eat(';')
            return (a,)
        if a in ('while', 'if'):
            self.eat()
            c, body, other = self.value(), self.block(), []
            if a == 'if' and self.t[self.i] == 'else':
                self.eat()
                other = self.block()
            return a, c, body, other
        if a == 'for':
            self.eat()
            x = self.eat()
            self.eat('in')
            if self.t[self.i] == 'bytes':
                e = self.value()
                return 'each', x, e, self.block()
            low = self.value()
            self.eat('..')
            high = self.value()
            return 'for', x, low, high, self.block()
        if a == 'let':
            self.eat()
            x = self.eat()
            self.eat(':=')
            s = 'let', x, self.value()
        elif a == 'return':
            self.eat()
            s = 'return', self.value()
        elif b in ('=', '+=', '-=') and re.match(r'[a-z]', a):
            self.eat()
            self.eat()
            e = self.value()
            s = 'set', a, e if b == '=' else (b[0] + WRAP, ('name', a), e)
        else:
            s = 'value', self.value()
            if self.t[self.i] != ';':
                return s
        self.eat(';')
        return s

    def value(self, level=0):
        if level == len(LEVELS):
            return self.atom()
        x = self.value(level + 1)
        while self.t[self.i] in LEVELS[level]:
            op = self.eat()
            x = op, x, self.value(level + 1)
            if level == 2:                          # comparisons do not chain
                break
        return x

    def atom(self):
        a = self.eat()
        if a == '(':
            x = self.value()
            self.eat(')')
        elif a.isdigit():
            x = 'number', int(a)
        elif a[0] == '"':
            x = 'text', a[1:-1].encode()
        elif a == 'if':
            c = self.value()
            y, z = self.block(), (self.eat('else'), self.block())[1]
            x = 'choose', c, y, z
        elif self.t[self.i] == '(':
            self.eat()
            args = [self.value()]
            while self.t[self.i] == ',':
                self.eat()
                args.append(self.value())
            self.eat(')')
            x = 'call', a, args
        elif re.match(r'[a-z]\w*$', a):
            x = 'name', a
        else:
            raise SyntaxError(a)
        while self.t[self.i] == '[':
            self.eat()
            x = 'index', x, self.value()
            self.eat(']')
        return x


class Machine:
    """Runs what Parser returns. Every operation that Fire has to prove is tested."""
    def __init__(self, **names):
        self.scopes, self.steps = [names], 0

    def find(self, x):
        for d in reversed(self.scopes):
            if x in d:
                return d
        raise SyntaxError(x)

    def block(self, body):
        self.scopes.append({})
        v = 0
        for s in body:
            v = self.do(s)
        self.scopes.pop()
        return v

    def round(self, body, names):
        """One round of a loop with its own names. Returns them, or None after `break`."""
        depth = len(self.scopes)
        self.scopes.append(names)
        try:
            self.block(body)
        except Continue:
            pass
        except Break:
            names = None
        del self.scopes[depth:]
        self.do(('value', ('number', 0)))
        return names

    def do(self, s):
        self.steps += 1
        if self.steps > 4000:
            raise Long
        k = s[0]
        if k == 'let':
            v = self.value(s[2])
            self.scopes[-1][s[1]] = v
        elif k == 'set':
            v = self.value(s[2])
            self.find(s[1])[s[1]] = v
        elif k == 'return':
            raise Return(self.value(s[1]))
        elif k == 'if':
            self.block(s[2] if self.value(s[1]) else s[3])
        elif k == 'break':
            raise Break
        elif k == 'continue':
            raise Continue
        elif k == 'while':
            while self.value(s[1]) and self.round(s[2], {}) is not None:
                pass
        elif k == 'for':
            i, high = self.value(s[2]), self.value(s[3])
            while i < high:
                names = self.round(s[4], {s[1]: i})
                if names is None:
                    break
                i = names[s[1]] + 1 & M              # a body may set the name to 2^64 - 1
        elif k == 'each':
            for x in self.value(s[2][2][0]):
                if self.round(s[3], {s[1]: x}) is None:
                    break
        else:
            return self.value(s[1])
        return 0

    def value(self, e):
        k = e[0]
        if k in ('number', 'text'):
            return e[1]
        if k == 'name':
            return self.find(e[1])[e[1]]
        if k == 'choose':
            return self.block(e[2] if self.value(e[1]) else e[3])
        if k == '&&':
            return self.value(e[1]) and self.value(e[2])
        if k == '||':
            return self.value(e[1]) or self.value(e[2])
        if k == 'call':
            args = [self.value(a) for a in e[2]]
            if e[1] == 'len':
                return len(args[0])
            if e[1] in ('byteBuf', 'byteBufFill'):
                if args[0] > 100000:
                    raise Stop
                return bytearray([*args, 0][1:2] * args[0])
            if e[1] == 'byteBufMutBytes':
                return args[0]
            if e[1] == 'want':
                if args[1] > len(args[0]):
                    raise Bad
                return len(args[0])
            if e[1] in GIVING:
                return GIVING[e[1]](*args)
            if e[1] == 'push':
                args[0].append(args[1] & 255)
                return args[0]
            if e[1] == 'set':
                b, i, v = args
                if i >= len(b):
                    raise Bad
                b[i] = v & 255
                return b
            return {'min': min, 'max': max}[e[1]](*args)
        a, b = self.value(e[1]), self.value(e[2])
        if k == 'index':
            if b >= len(a):
                raise Bad
            return a[b]
        if k in ('/', '%') and b == 0:
            raise Bad
        v = {'+': lambda: a + b, '-': lambda: a - b, '*': lambda: a * b, '/': lambda: a // b, '%': lambda: a % b,
             '+%': lambda: a + b & M, '-%': lambda: a - b & M, '*%': lambda: a * b & M, '^': lambda: a ^ b,
             '=': lambda: a == b, '!=': lambda: a != b, '<': lambda: a < b, '<=': lambda: a <= b,
             '>': lambda: a > b, '>=': lambda: a >= b}[k]()
        if not 0 <= v <= M:
            raise Bad
        return v


# Statements that may spoil what is known about a buffer or an index.
EXTRA = ['b = byteBuf(2);', 'b = byteBuf(n);', 'push(b, 1);', 'break;', 'if t > 2 { break; }', 'if n > 2 { break; }', 'if i = 1 { continue; }',
         'n = 0;', 'n += 1;', 'i += 1;', 'j += 1;', 'k = p;', 'let x := b; b = d; d = x;', 'b = d; d = byteBuf(1);', 'set(b, 1, 1);', 'set(b, i, 1);',
         'want(byteBufMutBytes(b), 5);', 'if len(b) > 3 { set(b, 3, 1); }', 'if j = 1 { b = byteBuf(3); break; }', 'if i = 1 { b = byteBuf(3); break; }', 'k = 0; b = byteBuf(1);', 'if q = 3 { b = byteBuf(3); }', 'return n;',
         'less(b);', 'add(b, 1);', 'mark(b, 2);', 'some(b, q);', 'one(b, p);', 'twice(b, d);', 'twice(d, b);', 't = less(b);', 'if q > 3 { less(b); }']
SWAPS = [('<', '<=', '!=', '>', '>=', '='), ('+', '-'), ('+=', '-='), ('*', '/', '%'), ('min', 'max'), ('&&', '||'), ('mark', 'add', 'some', 'deep', 'one', 'other')]


def change(rng, tokens):
    """One token less, more or different, behind the head of the function."""
    t = list(tokens)
    start = t.index('{')
    for _ in range(rng.choice((1, 1, 1, 2, 3))):
        i = rng.randrange(start, len(t))
        if rng.random() < .35:
            places = [k + 1 for k in range(start, len(t)) if t[k] in (';', '}', '{')][:-1]
            k = rng.choice(places)
            t[k:k] = TOKEN.findall(rng.choice(EXTRA))
            continue
        names = sorted({x for x in t[start:] if re.match(r'[a-z]\w*$', x)} & {'i', 'j', 'k', 'n', 'p', 'q', 'lo', 'hi', 'mid', 'm', 't'})
        x = t[i]
        for group in SWAPS:
            if x in group:
                t[i] = rng.choice(group)
        if x.isdigit():
            t[i] = str(max(0, int(x) + rng.choice((-1, 1, 1, 2))))
        elif x in names and t[i - 1] != 'let' and t[i - 1] != 'for':
            t[i] = rng.choice(names + ['0', '1', '(' + x + '+1)'])
        elif x in (')', ']', ';') and rng.random() < .3:
            t[i] = rng.choice(('+1', '-1', '*2', '/2')) + x
    return TOKEN.findall(' '.join(t))


def judge(rng, program):
    """Expected results by input, or 'bad' if an input breaks the program. None: not a program."""
    try:
        body = Parser(program[program.index('{'):] + ['']).block()
        needs = Parser(program[program.index('requires') + 1:program.index(':=')] + ['']).value() if 'requires' in program else None
        results = {}
        for n in range(90):
            s = bytes(rng.choice(b'abc') for _ in range(rng.choice((0, 1, 2, 3, 4, 5, 6, 9))))
            if n % 3 == 0:
                s = bytes(sorted(s))
            p, q = (rng.choice((0, 1, 2, 3, 4, 5, len(s), len(s) + 1, 97, 98, 196, M - 1, M)) for _ in 'pq')
            m = Machine(s=s, p=p, q=q)
            if needs and not m.value(needs):
                continue
            try:
                v = m.block(body)
            except Return as r:
                v = r.args[0]
            except (Long, Stop):
                continue
            if isinstance(v, (bool, bytes, bytearray)):
                return None
            results[s, p, q] = v
        return results
    except Bad:
        return 'bad'
    except (SyntaxError, IndexError, TypeError, ValueError, KeyError, AttributeError, Break, Continue):
        return None


def main():
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    p.add_argument('--seed', type=int, default=1)
    p.add_argument('--count', type=int, default=1000)
    p.add_argument('--arm64', action='store_true')
    p.add_argument('--firec', default=str(ROOT / '.fire-build/firec'))
    a = p.parse_args()
    std = '\n#std\n' + (ROOT / 'std/std.fire').read_text()

    def one(k):
        rng = random.Random(f'{a.seed}/{k}')
        seed = TOKEN.findall(SEEDS[k % len(SEEDS)])
        tokens = seed if k < len(SEEDS) else change(rng, seed)
        want = judge(rng, tokens)
        if want is None:
            return None
        text = ' '.join(tokens).replace('def f ', f'def f{k} ').replace('. .', '..')
        r = subprocess.run([a.firec, '--check'], input=(WANT + text + std).encode(), capture_output=True)
        return k, text, want, r.returncode, r.stderr.decode(errors='replace')

    failures = refused = 0
    broken = good = 0
    accepted = []
    with ThreadPoolExecutor() as pool:
        for x in pool.map(one, range(a.count)):
            if x is None:
                continue
            k, text, want, code, error = x
            if want == 'bad':
                broken += 1
                if not code:
                    failures += 1
                    print(f'program {k} breaks, but the compiler accepts it:\n{text}')
                continue
            good += 1
            if code and k < len(SEEDS):
                failures += 1
                print(f'program {k} is right, but the compiler refuses it: {error[:200]}')
            elif code:
                refused += 1
                if not re.match(r'firec: byte \d+: (cannot prove|proof solver|expected|unknown|type|.*(u64|bool|Bytes|name|value))', error):
                    failures += 1
                    print(f'program {k}: {error[:300]}\n{text}')
            elif want:
                accepted.append((k, text, dict(list(want.items())[:6])))
    with tempfile.TemporaryDirectory() as t:
        for n in range(0, len(accepted), 25):
            part = accepted[n:n + 25]
            calls = [(f'f{k}("{s.decode()}", {p}, {q})', v) for k, _, w in part for (s, p, q), v in w.items()]
            source = WANT + '\n'.join(x for _, x, _ in part) + '\n' + '\n'.join('#eval ' + c for c, _ in calls) + std
            for target in ['', '--reference'] + (['--linux-arm64'] if a.arm64 else []):
                code, out = run(a.firec, source, target, Path(t))
                got = [int(x) for x in re.findall(r'= (\d+)$', out, re.M)]
                if code or got != [v for _, v in calls]:
                    failures += 1
                    wrong = [(c, v, g) for (c, v), g in zip(calls, got) if v != g]
                    print(f'{target or "default"}: {str(wrong or out)[:600]}')
    print(f'{"FAIL" if failures else "OK"}: {broken} broken programs refused, {len(accepted)} of {good} others accepted, '
          f'{failures} failures')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
