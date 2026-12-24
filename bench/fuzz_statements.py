#!/usr/bin/env python3
"""Random programs with assignments, `if` blocks, `while`, `for`, loops over lines, words, parts, bytes and lists,
f"..." texts, break, continue, return, throw, lent buffers and calls of the function itself against the same program in Python, on x86-64, with --reference and on ARM64 (under qemu).

The compiler turns statements into ordinary definitions (bootstrap/stmt.fire), so what can go wrong is the
meaning: which value a name has behind a block or a loop, what a loop carries, what leaves it, and which facts
the prover is told. A program is written twice from one tree, as Fire and as Python, which runs it directly.
A `let` in a block may use a name from outside again; Python gets another name for it, because it has no blocks.
A refusal is a failure too, except for a loop with more than 32 variables or a function with too many.

usage: fuzz_statements.py [--seed N] [--batches N] [--functions N] [--arm64] [--firec PATH] [--keep DIR] [--only BATCH] [--shrink]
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


LENT = 'one, two a\\nthree  b,a,,9 '


class Program:
    """One function in both languages. A name has a type: u (number), b (truth value), l (list of
    numbers), t (text, a ByteBuf) or s (a part of a text, which the loop over it has)."""

    def __init__(self, rng, name):
        self.r, self.name, self.fresh = rng, name, 0
        self.py = {}                                # the Python name of a Fire name that hides another one
        self.lines = []                             # (depth, Fire, Python or None)
        self.counters = []                          # of loops that may be over
        self.throws = rng.random() < .3
        self.result = rng.choice('uuullt')
        self.lent = rng.random() < .35              # a parameter s0: ByteBuf, which the function only reads
        self.again = 2 if rng.random() < .3 else 0  # places where it may still call itself, q0 times at most
        if self.throws:
            self.result = 'u'

    def new(self, kind):
        self.fresh += 1
        return f'{kind}{self.fresh}' if f'{kind}{self.fresh}' != 'u64' else self.new(kind)

    def of(self, name):
        return self.py.get(name, name)

    def hide(self, scope, kinds, chance):
        """A name from outside that a new one may hide, or a new name; and what Python calls it."""
        old = [n for n in scope if n[0] in kinds]
        new = self.new(kinds[0])
        return (self.r.choice(old), new) if old and self.r.random() < chance else (new, new)

    # expressions: (Fire, Python)
    def number(self, scope, depth=2):
        r = self.r
        names = [n for n in scope if n[0] in 'uip']
        lists = [n for n in scope if n[0] == 'l']
        texts = [n for n in scope if n[0] in 'ts']
        k = r.random()
        if depth and self.result == 'u' and self.mine() and r.random() < .08:
            a, b = self.itself(scope), self.number(scope, 0)
            return f'(if q0 > 0 then {a[0]} else {b[0]})', f'({a[1]} if q0 > 0 else {b[1]})'
        if texts and r.random() < .12:
            n = r.choice(texts)
            if depth and r.random() < .4:
                a = self.number(scope, depth - 1)
                return f'at({n}, {a[0]} % 9)', f'at({self.of(n)}, {a[1]} % 9)'
            return r.choice([(f'len({n})', f'len({self.of(n)})'), (f'sumText({n})', f'fold({self.of(n)})')])
        if depth == 0 or k < .3:
            if names and r.random() < .75:
                n = r.choice(names)
                return n, self.of(n)
            c = r.choice([0, 1, 2, 3, 7, 10, 255, 1000, r.getrandbits(64)])
            return str(c), str(c)
        if lists and k < .45:
            l = r.choice(lists)
            if r.random() < .4:
                return f'count({l})', f'len({self.of(l)})'
            a = self.number(scope, depth - 1)
            return f'item({l}, {a[0]})', f'at({self.of(l)}, {a[1]})'
        if k < .55:
            c, a, b = self.truth(scope, depth - 1), self.number(scope, depth - 1), self.number(scope, depth - 1)
            return f'(if {c[0]} then {a[0]} else {b[0]})', f'({a[1]} if {c[1]} else {b[1]})'
        if k < .62:
            a, (n, y), old = self.number(scope, depth - 1), self.hide(scope, 'ui', .3), dict(self.py)
            self.py[n] = y
            b = self.number(scope + [n], depth - 1)
            self.py = old
            return f'(let {n} := {a[0]}; {n} -% {n} +% {b[0]})', f'(lambda {y}: {b[1]})({a[1]})'
        if k < .65:
            a, b, n = self.number(scope, depth - 1), self.number(scope, depth - 1), self.new('u')
            c = self.number(scope + [n], depth - 1)
            return (f'(try check({a[0]}) catch Aa then {b[0]} catch Bb({n}) then {c[0]})',
                    f'caught(lambda: check({a[1]}), lambda: {b[1]}, lambda {n}: {c[1]})')
        if k < .7:
            c, a = r.choice([1, 2, 3, 5, 10, 4096]), self.number(scope, depth - 1)
            o = r.choice(['/', '%'])
            return f'({a[0]} {o} {c})', f'({a[1]} {"//" if o == "/" else o} {c})'
        a, b, o = self.number(scope, depth - 1), self.number(scope, depth - 1), r.choice(['+%', '-%', '*%', '&', '|', '^'])
        return f'({a[0]} {o} {b[0]})', f'(({a[1]} {o[0]} {b[1]}) & M)'

    def mine(self):
        """May it call itself here? Only with its own s0: with another text it would take s0, not borrow it."""
        return self.again > 0 and (not self.lent or self.of('s0') == 's0')

    def itself(self, scope):
        """A call of the function itself, or of its partner, which calls it."""
        self.again -= 1
        name = self.name + self.r.choice(['', 'b'])
        args = [('q0 -% 1', 'q0 - 1')] + [self.number(scope, 0) for _ in self.params[1:]]
        if self.lent:
            args.append(('s0', 's0'))
        fire, py = (f'{name}({", ".join(a[i] for a in args)})' for i in (0, 1))
        if self.throws:
            a, b, n = self.number(scope, 0), self.number(scope, 0), self.new('u')
            return (f'(try {fire} catch Aa then {a[0]} catch Bb({n}) then {n} ^ {b[0]})',
                    f'caught(lambda: {py}, lambda: {a[1]}, lambda {n}: {n} ^ {b[1]})')
        return fire, py

    def truth(self, scope, depth=2):
        r = self.r
        names = [n for n in scope if n[0] == 'b']
        k = r.random()
        if names and k < .2:
            n = r.choice(names)
            return n, self.of(n)
        if depth > 0 and k < .4:
            a, b, o = self.truth(scope, depth - 1), self.truth(scope, depth - 1), r.choice(['&&', '||'])
            return f'({a[0]} {o} {b[0]})', f'({a[1]} {"and" if o == "&&" else "or"} {b[1]})'
        if depth > 0 and k < .5:
            a = self.truth(scope, depth - 1)
            return f'!({a[0]})', f'(not {a[1]})'
        a, b, o = self.number(scope, 1), self.number(scope, 1), r.choice(['=', '!=', '<', '<=', '>', '>='])
        return f'({a[0]} {o} {b[0]})', f'({a[1]} {"==" if o == "=" else o} {b[1]})'

    def text_value(self, scope, reads=True):
        """An f"..." with some parts. A text gives at most 30 bytes, or a loop would double it each round."""
        r, fire, py = self.r, '', []
        for _ in range(r.randint(0, 4)):
            k = r.random()
            texts = [n for n in scope if n[0] == 's' or n[0] == 't' and reads]
            if k < .4:
                w = ''.join(r.choice('ab,  \n\t{}"\\-7') for _ in range(r.randint(1, 5)))
                fire += ''.join({'{': '{{', '}': '}}', '\n': '\\n', '\t': '\\t', '"': '\\"', '\\': '\\\\'}.get(c, c) for c in w)
                py.append(repr(w.encode()))
            elif k < .6 and texts:
                n, w = r.choice(texts), r.choice(['', '', 0, 3, 12])
                x = n if n[0] == 's' else r.choice([f'few({n})', f'{n}[0..if len({n}) < 30 then len({n}) else 30]'])
                fire += f'{{{x}' + (f':{w}' if w != '' else '') + '}'
                py.append(f'{self.of(n)}{"[:30]" if n[0] == "t" else ""}.ljust({w or 0})')
            elif k < .65:
                c = self.truth(scope, 0)
                fire += f'{{if {c[0]} then "yes" else "no,"}}'
                py.append(f'(b"yes" if {c[1]} else b"no,")')
            else:
                a, w = self.number(scope if reads else [n for n in scope if n[0] != 't'], 1), r.choice(['', '', '', '4', '03', '22', '022', '0'])
                fire += f'{{{a[0]}' + (f':{w}' if w else '') + '}'
                py.append(f'num({a[1]}, {int(w or 0)}, {w[:1] == "0"})')
        return f'f"{fire}"', 'b"".join([' + ', '.join(py) + '])'

    def bare(self, text):
        """A choice as the whole value of a name often stands without parentheses."""
        depth = 0
        for i, c in enumerate(text):
            depth += (c == '(') - (c == ')')
            if not depth:
                return text[1:-1] if text.startswith('(if ') and i == len(text) - 1 and self.r.random() < .6 else text
        return text

    def value(self, kind, scope, own=None):
        if kind == 't':
            return self.text_value(scope)
        if kind == 'b':
            return self.truth(scope)
        if kind == 'l':
            l = own or self.r.choice([n for n in scope if n[0] == 'l'])
            a, y = self.number(scope), self.of(l)
            if self.r.random() < .15:
                return f'pop({l})', f'{y}[:-1]'
            if self.r.random() < .2:
                b = self.number(scope)
                return f'setItem({l}, {a[0]}, {b[0]})', f'put({y}, {a[1]}, {b[1]})'
            return f'push64({l}, {a[0]})', f'{y} + [{a[1]}]'
        return self.number(scope)

    def line(self, depth, fire, py=None):
        self.lines.append((depth, fire, py))

    def leave(self, scope, depth):
        if self.throws and self.r.random() < .5:
            if self.r.random() < .5:
                self.line(depth, 'throw Aa; -- throws A', 'raise Aa()')
            else:
                a = self.number(scope)
                self.line(depth, f'throw Bb({a[0]}); -- throws B', f'raise Bb({a[1]})')
        else:
            a = self.final(scope)
            self.line(depth, f'return {a[0]};', f'return {a[1]}')

    def final(self, scope):
        if self.result == 't':
            if self.r.random() < .5:
                n = self.r.choice([n for n in scope if n[0] == 't'])
                return n, self.of(n)
            return self.text_value(scope)
        if self.result == 'l':
            l = self.r.choice([n for n in scope if n[0] == 'l'])
            if self.r.random() < .5:
                return l, self.of(l)
            return self.value('l', scope, l)
        return self.number(scope)

    def tried(self, scope):
        """A call that may throw and does not handle everything itself, at the start of a value."""
        a, b, n, k = self.number(scope), self.number(scope, 1), self.new('u'), self.r.random()
        names = [n for n in scope if n[0] in 'uip']
        x = self.r.choice(names) if names else '1'
        if k < .4:
            return f'{x} +% (try check({a[0]}))', f'(({self.of(x)} + check({a[1]})) & M)', ' -- throws AB'
        if k < .7:
            return (f'{x} +% (try check({a[0]}) catch Aa then {b[0]})',
                    f'(({self.of(x)} + caught(lambda: check({a[1]}), lambda: {b[1]})) & M)', ' -- throws B')
        return (f'(try check({a[0]}) catch Bb({n}) then {n} ^ 5) +% {x}',
                f'((caught(lambda: check({a[1]}), None, lambda {n}: {n} ^ 5) + {self.of(x)}) & M)', ' -- throws A')

    # statements. A name that begins in a block is in the scope of this block only.
    def block(self, scope, depth, loop, budget):
        old = dict(self.py)
        end = self.inside(scope, depth, loop, budget)
        self.py = old
        return end

    def inside(self, scope, depth, loop, budget):
        """True if the end of the block can be reached."""
        own = set(scope) if depth == 1 else set()   # a let of these names is no other than x := ...
        scope, r = list(scope), self.r
        for _ in range(r.randint(1, 3 if depth > 1 else 5)):
            k = r.random()
            changeable = [n for n in scope if n[0] in 'ubplt']
            if self.result != 'u' and self.mine() and r.random() < .15:
                n, a = self.new(self.result), self.itself(scope)
                none = 'b""' if self.result == 't' else '[]'
                self.line(depth, f'let {n} := if q0 > 0 then {a[0]} else byteBuf(0);', f'{n} = {a[1]} if q0 > 0 else {none}')
                scope.append(n)
                own.add(n)
            elif r.random() < .07:
                self.several(scope, depth, own)
            elif k < .2 and len([n for n in scope if n[0] != 'i']) < 6:
                kind = r.choice('uuubt')
                a, n, note = self.value(kind, scope), self.new(kind), ''
                if self.throws and kind == 'u' and r.random() < .4:
                    *a, note = self.tried(scope)
                self.line(depth, f'let {n} := {a[0]};{note}', f'{n} = {a[1]}')
                scope.append(n)
                own.add(n)
            elif k < .5 or budget <= 0:
                n = r.choice(changeable)
                if n[0] in 'up' and r.random() < .5:
                    a, o, note = self.number(scope), r.choice('+-*'), ''
                    wraps = r.choice(['', '%'])
                    if self.throws and r.random() < .4:
                        *a, note = self.tried(scope)
                    self.line(depth, f'{n} {o}{wraps}= {a[0]};{note}', f'{self.of(n)} = ({self.of(n)} {o} {a[1]}) & M')
                else:
                    a = self.value('u' if n[0] == 'p' else n[0], scope, n)
                    v = self.bare(a[0])
                    f = r.choice([f'let {n} := {v};', f'{n} := {v};', f'{n} = {v};', f'{n} = {v};'])
                    if n[0] == 'l' and r.random() < .5:             # push64(l, x); alone changes l
                        f = a[0] + ';'
                    if n[0] == 't' and r.random() < .85:            # append(t, f"..."); puts it behind t
                        f = f'append({n}, {a[0]});'
                        a = ('', f'{self.of(n)} + {a[1]}')
                    if f[:4] == 'let ' and n not in own:            # another name, which the block must use
                        if n[0] in 'lt':
                            f = f'let {n} := byteBuf(0);'
                            a = ('', '[]' if n[0] == 'l' else 'b""')
                        self.py[n] = self.new('v')
                        own.add(n)
                    self.line(depth, f, f'{self.of(n)} = {a[1]}')
                    if f[:4] == 'let ':
                        self.line(depth, f'{n} := {n};')
            elif k < .75:
                budget -= 1
                ends, c, note = [], self.truth(scope), ''
                if self.throws and r.random() < .2:
                    *c, note = self.tried(scope)
                    c = f'{c[0]} > 9', f'{c[1]} > 9'
                self.line(depth, f'if {c[0]} {{{note}', f'if {c[1]}:')
                ends.append(self.block(scope, depth + 1, loop, budget - 1))
                while r.random() < .25:
                    c = self.truth(scope)
                    self.line(depth, f'}} else if {c[0]} {{', f'elif {c[1]}:')
                    ends.append(self.block(scope, depth + 1, loop, budget - 1))
                if r.random() < .5:
                    self.line(depth, '} else {', 'else:')
                    ends.append(self.block(scope, depth + 1, loop, budget - 1))
                else:
                    ends.append(True)
                self.line(depth, '}')
                if not any(ends):
                    return False
            elif depth < 4:
                budget -= 2
                self.loop(scope, depth, budget)
            if depth > 1 and r.random() < .12:
                if loop and r.random() < .6:
                    w = r.choice(['break', 'continue'])
                    self.line(depth, w + ';', w)
                else:
                    self.leave(scope, depth)
                return False
        return True

    def loop(self, scope, depth, budget):
        r = self.r
        if r.random() < .4:
            return self.each(scope, depth, budget)
        if r.random() < .5:
            (i, y), a, b = self.hide(scope, 'i', .3), self.number(scope, 1), self.number(scope, 1)
            lo, n = r.choice([('0', '0'), ('1', '1'), (f'{a[0]} % 5', f'{a[1]} % 5')]), r.randint(1, 9)
            over = [c for c in self.counters if c not in scope]
            if over and r.random() < .5:            # the counter of an earlier loop again
                i, y = r.choice(over), self.new('i')
            self.counters.append(i)
            hi = f'{b[0]} % {n}', f'{b[1]} % {n}'
            if r.random() < .5:                     # a name as the bound, which other loops can have too
                h = self.new('i')
                self.line(depth, f'let {h} := {hi[0]};', f'{h} = {hi[1]}')
                scope.append(h)
                hi = h, h
            bounds = [x for x in scope if x[0] == 'i' and x != i]
            if bounds and r.random() < .4:
                h = r.choice(bounds)
                hi = h, self.of(h)
            self.line(depth, f'for {i} in {lo[0]}..{hi[0]} {{', f'for {y} in range({lo[1]}, {hi[1]}):')
            old = dict(self.py)
            self.py[i] = y
            self.block(scope + [i], depth + 1, True, budget)
            self.py = old
        else:
            f, c, n = self.new('i'), self.truth(scope, 1), r.randint(1, 9)
            both = r.random() < .6
            self.line(depth, f'let {f} := 0;', f'{f} = 0')
            self.line(depth, f'while {f} < {n}{" && " + c[0] if both else ""} {{',
                      f'while {f} < {n}{" and " + c[1] if both else ""}:')
            self.line(depth + 1, f'{f} += 1;', f'{f} += 1')
            self.block(scope + [f], depth + 1, True, budget)
        self.line(depth, '}')

    def several(self, scope, depth, own):
        """let a, b := words(s);"""
        r = self.r
        way = r.choice(['lines', 'words', 'split', 'split', 'bytes', 'items'])
        parts = [n for n in scope if n[0] == 's']
        fire, py = self.text_value(scope)
        if way == 'items':
            l = r.choice([n for n in scope if n[0] == 'l'])
            fire, py = l, self.of(l)
        elif parts and r.random() < .5:
            fire = r.choice(parts)
            py = self.of(fire)
        if way == 'split':
            c = r.choice([(',', 44), (' ', 32), ('a', 97)])
            fire += f", '{c[0]}'"
            py += f', {c[1]}'
        kind = 'u' if way in ('bytes', 'items') else 's'
        names, taken = [], []
        for _ in range(r.randint(2, 4)):
            old = [n for n in scope if n[0] == kind and n not in taken]
            n = r.choice(old) if old and r.random() < .3 else self.new(kind)
            taken.append(n)
            names.append((n, self.new('v')))
        self.line(depth, f'let {", ".join(n for n, _ in names)} := {way}({fire});',
                  f'{", ".join(y for _, y in names)} = first({way}({py}), {len(names)}, {"0" if kind == "u" else chr(98) + chr(34) * 2})')
        for n, y in names:
            hides = n in scope
            self.py[n] = y
            own.add(n)
            if hides:                               # the block must use its own one
                self.line(depth, f'p0 +%= {n if kind == "u" else f"len({n})"};',
                          f'{self.of("p0")} = ({self.of("p0")} + {y if kind == "u" else f"len({y})"}) & M')
            elif n not in scope:
                scope.append(n)

    def each(self, scope, depth, budget):
        """A loop over the parts of a text, which is a new one, or over a list, which the body can change."""
        r, old = self.r, dict(self.py)
        way = r.choice(['items', 'items', 'lines', 'words', 'split', 'bytes', 'numbers'])
        c = r.choice([(',', 44), (' ', 32), ('a', 97)])
        if way == 'items':
            l = r.choice([n for n in scope if n[0] == 'l'])
            fire = l
        else:
            fire, py = self.text_value(scope)
            if way == 'split':
                fire += f", '{c[0]}'"
                py += f', {c[1]}'
            if way == 'numbers':
                fire = f'numbers({fire})'
        (n, y) = self.hide(scope, 's' if way in ('lines', 'words', 'split') else 'u', .3)
        self.line(depth, f'for {n} in {"items" if way == "numbers" else way}({fire}) {{')
        if way == 'items':
            i, z = self.new('v'), self.of(l)
            self.line(depth, None, f'{i} = 0')
            self.line(depth, None, f'while {i} < len({z}):')
            self.line(depth + 1, None, f'{y} = {z}[{i}]; {i} += 1')
        else:
            self.line(depth, None, f'for {y} in {way}({py}):')
        self.py[n] = y
        if way == 'items':
            self.line(depth + 1, f'if count({l}) > 20 {{ break; }}', f'if len({z}) > 20: break')
        self.block(scope + [n], depth + 1, True, budget)
        self.py = old
        self.line(depth, '}')

    def write(self):
        r = self.r
        params = [f'p{i}' for i in range(r.choice([1, 2, 3, 3, 7, 11]))]
        self.params = ['q0'] * (self.again > 0) + params
        if self.again and self.throws:              # so that each call has to handle both errors
            for x, c in ('A', 'Aa'), ('B', 'Bb(p0)'):
                self.line(1, f'if p0 = {ord(x)}000 {{', f'if p0 == {ord(x)}000:')
                self.line(2, f'throw {c}; -- throws {x}', f'raise {c}' + '()' * (x == 'A'))
                self.line(1, '}')
        if self.again:
            self.line(1, None, 'tick()')
        self.line(1, 'let l0 := byteBuf(0);', 'l0 = []')
        self.line(1, 'let t0 := byteBuf(0);', 't0 = b""')
        scope = params + ['l0', 't0'] + ['s0'] * self.lent
        if self.inside(scope, 1, False, 5):         # nothing follows a block that always leaves
            a = self.final(scope)
            self.line(1, a[0], f'return {a[1]}')
        return self

    def text(self, lines=None):
        lines, params = self.lines if lines is None else lines, self.params
        thrown = {x for x in 'AB' for _, f, _ in lines if f and x in f.partition(' -- throws ')[2]}
        throws = ' throws [' + ', '.join({'A': 'Aa', 'B': 'Bb(u64)'}[x] for x in sorted(thrown)) + ']' if thrown else ''
        t = 'u64' if self.result == 'u' else 'ByteBuf'
        plain = ', '.join(f'{p}: u64' for p in params)
        head = plain + ', s0: ByteBuf' * self.lent
        body = '\n'.join('  ' * d + f for d, f, _ in lines if f is not None)
        partial = 'partial ' if f'{self.name}(' in body and len(body) % 2 else ''     # which says nothing new
        fire = f'{partial}def {self.name}({head}): {t}{throws} := {{\n{body}\n}}\n'
        call = f'{self.name}({", ".join(params + ["s0"] * self.lent)})'
        partner = f'{self.name}b(' in body
        if partner:
            fire += f'def {self.name}b({head.replace("ByteBuf", "Bytes")}): {t}{throws} := {{\n  let p0 := p0 ^ 5;\n' \
                f'  for i in 0..q0 % 3 {{ p0 +%= i; }}\n  {"try " * bool(throws)}{call}\n}}\n'
        if self.result == 'l':
            show = f'let x := {call}; foldAll(x, 0, 7)'
        elif self.result == 't':
            show = f'let x := {call}; sumText(x)'
        elif throws:
            show = f'try {call}' + (' catch Aa then 111' if 'A' in thrown else '') + \
                (' catch Bb(k) then k ^ 222' if 'B' in thrown else '')
        else:
            show = call
        if self.lent:                               # two calls with one buffer, which stays as it is
            show = show if 'try' in show else f'({show})'
            show = f'let s0 := append(byteBuf(0), "{LENT}"); let one := {show}; let two := {show}; ' \
                f'if one = two && equal(s0, "{LENT}") then one else one +% 1'
        fire += f'def {self.name}Show({plain}): u64 := {show}{";" if len(params) == 2 else ""}\n'
        py = [f'def {self.name}({", ".join(params + [f"s0=b{chr(34)}{LENT}{chr(34)}"] * self.lent)}):']
        code = [(d, p) for d, _, p in lines if p is not None]
        for i, (d, p) in enumerate(code):
            py.append('    ' * d + p)
            if p.endswith(':') and (i + 1 == len(code) or code[i + 1][0] <= d):
                py.append('    ' * d + '    pass')
        if partner:
            py += [f'def {self.name}b({", ".join(params + ["s0"] * self.lent)}):',
                   f'    p0 = ((p0 ^ 5) + sum(range(q0 % 3))) & M\n    return {call}']
        return fire, '\n'.join(py) + '\n'

    def smaller(self, lines):
        """The program without one statement, for each statement; a block goes with its lines or leaves them."""
        for i, (d, f, p) in enumerate(lines):
            if f is None:                           # goes with the line of the loop above it
                continue
            f = f.partition(' -- ')[0]
            if f.startswith('}') or f[:1] == 'i' and f[:2] != 'if':     # the counter of a while must stay
                continue
            j = i + 1
            if f.endswith('{'):
                while lines[j][0] > d or lines[j][1] != '}':
                    j += 1
                j += 1
                inner = lines[i + 1:j - 1]
                if f.startswith('if') and all(x[0] > d for x in inner):
                    yield lines[:i] + [(x[0] - 1, *x[1:]) for x in inner] + lines[j:]
                k = i + 1
                while k < j - 1:                    # one arm less
                    if lines[k][0] == d:
                        e = k + 1
                        while lines[e][0] > d:
                            e += 1
                        yield lines[:k] + lines[e:]
                    k += 1
            yield lines[:i] + lines[j:]


class Aa(Exception):
    pass


class Bb(Exception):
    pass


class Many(Exception):
    pass


def ticks(left=3000):
    def tick():
        nonlocal left
        left -= 1
        if left < 0:
            raise Many()
    return tick


def check(n):
    if n % 7 == 3:
        raise Aa()
    if n % 11 == 5:
        raise Bb(n)
    return n


def caught(f, a=None, b=None):
    try:
        return f()
    except Aa:
        if a:
            return a()
        raise
    except Bb as e:
        if b:
            return b(e.args[0])
        raise


PRE = 'def check(n: u64): u64 throws [Aa, Bb(u64)] := ' \
      'if n % 7 = 3 then throw Aa else if n % 11 = 5 then throw Bb(n) else n\n' \
      'partial def foldAll(l: Bytes, i: u64, h: u64): u64 := if i >= count(l) then h else ' \
      'foldAll(l, i + 1, (h ^ item(l, i)) *% 1099511628211)\n' \
      'partial def foldText(s: Bytes, i: u64, h: u64): u64 := if i >= len(s) then h else ' \
      'foldText(s, i + 1, (h ^ s[i]) *% 1099511628211)\n' \
      'def sumText(s: Bytes): u64 := foldText(s, 0, 7)\n' \
      'def few(s: Bytes): ByteBuf := append(byteBuf(0), s[0..if len(s) < 30 then len(s) else 30])\n'


def fold(x):
    h = 7
    for v in x:
        h = (h ^ v) * 1099511628211 & M
    return h


def shown(x):
    return x if isinstance(x, int) else fold(x)


def num(x, width, zeros):
    return str(x).rjust(width, '0' if zeros else ' ').encode()


def first(parts, n, none):
    return (list(parts) + [none] * n)[:n]


def lines_of(s):
    parts = s.split(b'\n')
    return parts[:-1] if parts[-1] == b'' else parts


def numbers(s):
    return [int(x) & M for x in re.findall(rb'\d+', s)]


def put(l, i, v):
    return l[:i] + [v] + l[i + 1:] if i < len(l) else l


def run(firec, source, target, work):
    c = subprocess.run([firec] + ([target] if target else []), input=source.encode(), capture_output=True)
    if c.returncode:
        return None, c.stderr.decode()
    o, exe = work / 'p.o', work / 'p'
    o.write_bytes(c.stdout)
    arm = target == '--linux-arm64'
    cc = ['aarch64-linux-gnu-gcc', '-static'] if arm else ['gcc', '-no-pie']
    subprocess.run(cc + ['-w', str(o), *RUNTIME, '-lm', '-lpthread', '-o', str(exe)], check=True)
    r = subprocess.run((['qemu-aarch64'] if arm else []) + [str(exe)], capture_output=True, timeout=120)
    return r.returncode, r.stdout.decode()


def case(q, lines, inputs):
    fire, py = q.text(lines)
    space = {'M': M, 'Aa': Aa, 'Bb': Bb, 'check': check, 'caught': caught, 'at': lambda l, i: l[i] if i < len(l) else 0, 'put': put,
             'fold': fold, 'num': num, 'lines': lines_of, 'words': bytes.split, 'split': lambda t, c: t.split(bytes([c])),
             'bytes': list, 'numbers': numbers, 'items': list, 'first': first, 'tick': ticks()}
    exec(py, space)
    return (fire, [f'#eval {q.name}Show({", ".join(map(str, x))})' for x in inputs],
            [shown(caught(lambda: space[q.name](*x), lambda: 111, lambda k: k ^ 222)) for x in inputs])


def fault(firec, q, lines, inputs, target, std, work):
    """What is wrong with this version of the program: '' if nothing, or if it is no program."""
    try:
        fire, calls, want = case(q, lines, inputs)
    except (NameError, SyntaxError, UnboundLocalError, TypeError):
        return ''
    source = PRE + fire + '\n'.join(calls) + std
    code, out = run(firec, source, '' if target == '--check' else target, work)
    if code is None:
        return re.sub(r'^firec: byte \d+|\(line.*|`.*?`', '', out, flags=re.S) or 'crash'
    return 'result' if [int(x) for x in re.findall(r'= (\d+)$', out, re.M)] != want else ''


def shrink(firec, q, inputs, target, std, work):
    lines, kind = q.lines, fault(firec, q, q.lines, inputs, target, std, work)
    again = bool(kind)
    while again:
        again = False
        for less in q.smaller(lines):
            if fault(firec, q, less, inputs, target, std, work) == kind:
                lines, again = less, True
                break
    fire, calls, want = case(q, lines, inputs)
    return f'({kind})\n{fire}' + '\n'.join(f'{c} -- {w}' for c, w in zip(calls, want))


def main():
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    p.add_argument('--seed', type=int, default=1)
    p.add_argument('--batches', type=int, default=10)
    p.add_argument('--functions', type=int, default=20)
    p.add_argument('--arm64', action='store_true')
    p.add_argument('--firec', default=str(ROOT / '.fire-build/firec'))
    p.add_argument('--keep')
    p.add_argument('--only', type=int)
    p.add_argument('--shrink', action='store_true')
    a = p.parse_args()
    std = '\n#std\n' + (ROOT / 'std/std.fire').read_text()
    targets = ['', '--reference'] + (['--linux-arm64'] if a.arm64 else [])
    failures = skipped = done = 0
    with tempfile.TemporaryDirectory() as t:
        work = Path(t)
        for batch in range(a.batches) if a.only is None else [a.only]:
            parts, expect, programs = [], [], {}
            for k in range(a.functions):
                rng = random.Random(f'{a.seed}/{batch}/{k}')
                while True:
                    q = Program(rng, f'f{k}').write()
                    inputs = [[rng.choice([0, 1, 1, 2] if p == 'q0' else [0, 1, 2, 5, 9, 100, M, rng.getrandbits(64)])
                               for p in q.params] for _ in range(4)]
                    try:
                        fire, calls, want = case(q, q.lines, inputs)
                        break
                    except Many:                    # it calls itself too often
                        pass
                programs[f'f{k}'] = q, inputs
                c = subprocess.run([a.firec, '--check'], input=(PRE + fire + std).encode(), capture_output=True)
                if not c.returncode:                # --check does not lay out the stack
                    c = subprocess.run([a.firec], input=(PRE + fire + '#eval 1' + std).encode(), capture_output=True)
                if c.returncode:
                    e = c.stderr.decode()
                    if 'more than 32 variables' in e or 'bytes of stack' in e:
                        skipped += 1
                        continue
                    failures += 1
                    text = shrink(a.firec, q, inputs, '--check', std, work) if a.shrink else fire
                    print(f'seed {a.seed} batch {batch} f{k}: refused: {e[:300]}\n{text}')
                    continue
                parts.append((fire, calls))
                expect += want
            source = PRE + ''.join(f for f, _ in parts) + '\n'.join(c for _, cs in parts for c in cs) + std
            for target in targets:
                code, out = run(a.firec, source, target, work)
                got = [int(x) for x in re.findall(r'= (\d+)$', out, re.M)] if code == 0 else out[:400]
                if got != expect:
                    failures += 1
                    names = [c for _, cs in parts for c in cs]
                    wrong = [(c, w, g) for c, w, g in zip(names, expect, got) if w != g] if code == 0 else got
                    print(f'seed {a.seed} batch {batch} {target or "default"}: {str(wrong)[:600]}')
                    if a.shrink and code == 0 and wrong:
                        q, inputs = programs[re.search(r'(f\d+)Show', wrong[0][0]).group(1)]
                        print(shrink(a.firec, q, inputs, target, std, work))
                    if a.keep:
                        Path(a.keep).mkdir(exist_ok=True)
                        (Path(a.keep) / f'{a.seed}_{batch}.fire').write_text(source)
            done += len(parts)
    print(f'{"FAIL" if failures else "OK"}: {done} programs, {4 * done} calls, {skipped} too large, '
          f'{failures} failures')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
