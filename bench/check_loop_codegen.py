#!/usr/bin/env python3
"""Compare compiled Fire loops with C on Linux and macOS, ARM64 and x64.

Every program is written twice, as Fire and as C with uint64_t arithmetic, then
both are linked into one driver and called with the same inputs. Three parts:

  1. PINNED: one small program for each miscompile this check was written for.
  2. Every parallel update of three loop variables, returning each in turn.
  3. Random loops in the shapes the register-loop backends specialise.

Run python3 -B bench/check_loop_codegen.py after bootstrap/build.sh. It needs a C
compiler, and Rosetta to add --target macos-x64 on Apple silicon. For a longer
search use --count 2000 --seed N. A failure prints the Fire source and inputs.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import itertools
import os
from pathlib import Path
import platform
import random
import subprocess
import sys
import tempfile
import zlib

ROOT = Path(__file__).resolve().parents[1]
WORDS = [0, 1, 2, 3, 5, 7, 8, 9, 10, 16, 31, 37, 63, 64, 255, 256, 4095, 65536, 1000003, 2**31 - 1, 2**31,
         2**32 - 1, 2**32, 2**62, 2**63 - 1, 2**63, 2**64 - 2, 2**64 - 1]
C_OPS = {'add': '+', 'sub': '-', 'mul': '*', 'and': '&', 'or': '|', 'xor': '^', 'shl': '<<', 'shr': '>>',
         'div': '/', 'mod': '%', '=': '==', '!=': '!=', '<': '<', '<=': '<=', '>': '>', '>=': '>=', '&&': '&&', '||': '||'}
FIRE_SYSTEM = {'add': '+', 'sub': '-', 'mul': '*', 'div': '/', 'mod': '%'}


# --- Two printers for one tree. Statements end in ret or next. ---------------

def fire(e, checked):
    op, *a = e
    if op in ('num', 'var'):
        return str(a[0])
    if op == 'if':
        return '(if %s then %s else %s)' % tuple(fire(x, checked) for x in a)
    if op == '!':
        return f'!({fire(a[0], checked)})'
    if op == 'len':
        return f'byteLen({a[0]})'
    if op == 'words':
        return f'((byteLen({a[0]}) - 8) / 8)'
    if op == 'load':
        width, buf, i = a
        return f'byteGet({buf}, {fire(i, checked)})' if width == 1 else f'byteGet64({buf}, {fire(i, checked)} * 8)'
    if op == 'loadf':
        return f'byteGet64({a[0]}, {a[1]})'
    if op in ('fadd', 'fmul'):
        return f'Float.{op[1:]}({fire(a[0], checked)}, {fire(a[1], checked)})'
    x, y = fire(a[0], checked), fire(a[1], checked)
    if op in FIRE_SYSTEM and (op in ('div', 'mod') or not checked):
        return f'({x} {FIRE_SYSTEM[op]} {y})'
    return f'({x} {op} {y})' if not op.isalpha() else f'Bit.{op}({x}, {y})'


def c(e):
    op, *a = e
    if op == 'num':
        return f'{a[0]}ull'
    if op == 'var':
        return a[0]
    if op == 'if':
        return '(%s ? %s : %s)' % tuple(c(x) for x in a)
    if op == '!':
        return f'!({c(a[0])})'
    if op == 'len':
        return f'{a[0]}->n'
    if op == 'words':
        return f'(({a[0]}->n - 8) / 8)'
    if op == 'load':
        width, buf, i = a
        return f'(u64){buf}->p[{c(i)}]' if width == 1 else f'get({buf}, {c(i)} * 8)'
    if op == 'loadf':
        return f'get({a[0]}, {a[1]})'
    if op in ('fadd', 'fmul'):
        return f'{op}({c(a[0])}, {c(a[1])})'
    return f'({c(a[0])} {C_OPS[op]} {c(a[1])})'


def fire_body(t, p):
    op, *a = t
    if op == 'ret':
        return fire(a[0], p.checked)
    if op == 'let':
        return f'let {a[0]} := {fire(a[1], p.checked)};\n  {fire_body(a[2], p)}'
    if op == 'when':
        return f'if {fire(a[0], p.checked)} then (\n  {fire_body(a[1], p)}) else (\n  {fire_body(a[2], p)})'
    if op == 'next':
        return 'main(' + ', '.join(p.bufs + [fire(x, p.checked) for x in a[0]]) + ')'
    name = f'w{zlib.crc32(repr(t[:5]).encode()) % 100000}'
    if op == 'storef':
        store = f'byteSet64({a[0]}, {a[1]}, {fire(a[2], p.checked)})'
    elif a[0] == 1:
        store = f'byteSet({a[1]}, {fire(a[2], p.checked)}, Bit.and({fire(a[3], p.checked)}, 255))'
    else:
        store = f'byteSet64({a[1]}, {fire(a[2], p.checked)} * 8, {fire(a[3], p.checked)})'
    return f'let {name} := {store};\n  {fire_body(a[-1], p)}'


def c_body(t, p):
    op, *a = t
    if op == 'ret':
        return f'return {c(a[0])};'
    if op == 'let':
        return f'{{u64 {a[0]} = {c(a[1])}; {c_body(a[2], p)}}}'
    if op == 'when':
        return f'if ({c(a[0])}) {{{c_body(a[1], p)}}} else {{{c_body(a[2], p)}}}'
    if op == 'next':
        new = ''.join(f'u64 n_{x} = {c(e)}; ' for x, e in zip(p.params, a[0]))
        return '{' + new + ''.join(f'{x} = n_{x}; ' for x in p.params) + 'continue;}'
    if op == 'storef':
        return f'put({a[0]}, {a[1]}, {c(a[2])}); ' + c_body(a[-1], p)
    if a[0] == 1:
        return f'{a[1]}->p[{c(a[2])}] = (uint8_t)({c(a[3])}); ' + c_body(a[-1], p)
    return f'put({a[1]}, {c(a[2])} * 8, {c(a[3])}); ' + c_body(a[-1], p)


class Program:
    """bufs are 'm' (MutBytes) or 'a' (Bytes). inputs is a C statement setting x[] and lengths."""
    def __init__(self, params, bufs='', checked=True, body=None, source=None, ref=None, helpers='', c_helpers='',
                 inputs='', doubles=False, need=''):
        self.params, self.bufs, self.checked = params.split(), list(bufs), checked
        self.body, self.source, self.ref = body, source, ref
        self.helpers, self.c_helpers, self.inputs, self.doubles, self.need = helpers, c_helpers, inputs, doubles, need

    def fire(self):
        types = [f'{b}: {"MutBytes" if b == "m" else "Bytes"}' for b in self.bufs] + [f'{x}: u64' for x in self.params]
        need = ''.join(f'\n  requires byteLen({b}) >= 512' for b in self.bufs) if self.doubles else self.need and f'\n  requires {self.need}'
        text = self.source or fire_body(self.body, self)
        return f'{self.helpers}partial def main({", ".join(types)}) : u64{need}\n:=\n  {text}\n'

    def c(self, name):
        args = ', '.join([f'const Buf *{b}' for b in self.bufs] + [f'u64 {x}' for x in self.params])
        return f'{self.c_helpers}static u64 {name}({args}) {{for (;;) {{{self.ref or c_body(self.body, self)}}}}}\n'


# --- 1. One pinned program for each fault. ----------------------------------

def pinned():
    small = 'for (int i = 0; i < 8; i++) x[i] = rnd() % 9;'
    axpy = 'x[0] = rnd() % 30 * 8; x[1] = rnd() % 30 * 8; x[2] = rnd() % 3; x[3] = dbl(1 << rnd() % 3); x[4] = rnd() % 40;'
    y_plus_kx = 'Float.add(byteGet64(m, d), Float.mul(k, byteGet64(a, s)))'
    return {
        # x64 updated a parameter's XMM home with a GPR-only move, or read it after another update.
        'stale-xmm-parameter': Program('n a b', checked=False, inputs=small,
            source='if n = 0 then b else main(n - 1, 0, a)',
            ref='if (!n) return b; u64 t = a; n--; a = 0; b = t;'),
        # x64 freed the XMM register of a let when an unused second name for it ended.
        'shared-xmm-let': Program('i n a b s t', doubles=True,
            inputs='x[0] = 0; x[1] = rnd() % 9; x[2] = dbl(3); x[3] = dbl(5); x[4] = dbl(7); x[5] = dbl(2);',
            source='''if i >= n then a else let v := Float.mul(t, a); let w := v;
  main(i + 1, n, s, a, v, t)''',
            ref='if (i >= n) return a; u64 v = fmul(t, a); i++; b = a; a = s; s = v;'),
        'shared-xmm-let-used': Program('i n a b s t', doubles=True,
            inputs='x[0] = 0; x[1] = rnd() % 5; x[2] = dbl(3); x[3] = dbl(5); x[4] = dbl(7); x[5] = dbl(2);',
            source='''if i >= n then Float.add(a, b) else let v := Float.mul(t, a); let w := v; let x := Float.add(w, b);
  let y := Float.add(s, t); main(i + 1, n, Float.add(v, y), Float.mul(x, y), s, t)''',
            ref='''if (i >= n) return fadd(a, b); u64 v = fmul(t, a); u64 y = fadd(s, t);
b = fmul(fadd(v, b), y); a = fadd(v, y); i++;'''),
        # x64 tested bounds once for the last index and evaluated `d` from a byte it had not loaded.
        'decimal-parser': Program('i stop acc', 'a', inputs='digits(a1); x[0] = rnd() % 3; x[1] = rnd() % 40; x[2] = 0;',
            source='''if i >= stop || i >= byteLen(a) then acc else
  let ch := byteGet(a, i);
  if ch < 48 || ch > 57 then 999 else
  let d := ch - 48;
  if acc > 1844674407370955160 then 998 else
  main(a, i + 1, stop, acc * 10 + d)''',
            ref='''if (i >= stop || i >= a->n) return acc; u64 ch = a->p[i]; if (ch < 48 || ch > 57) return 999;
if (acc > 1844674407370955160ull) return 998; acc = acc * 10 + (ch - 48); i++;'''),
        # The same probe dropped a limit on a value that changes every iteration.
        'changing-limit': Program('i stop acc', 'a', inputs='x[0] = 0; x[1] = 40; x[2] = rnd() % 9;',
            source='''if i >= stop || i >= byteLen(a) then acc else
  if acc > 50 then 999 else main(a, i + 1, stop, Bit.add(acc, 7))''',
            ref='if (i >= stop || i >= a->n) return acc; if (acc > 50) return 999; acc += 7; i++;'),
        # x64 stepped the cached j*56 by 56 for j := i + 1 and wrote past the buffer.
        'cached-offset': Program('i j', 'm', inputs='x[0] = x[1] = 0; m1.n = m2.n = 168;',
            source='''if byteLen(m) < 168 || i >= 3 then 0 else
  if j >= 3 then main(m, i + 1, i + 1) else
  let u := byteSet64(m, i * 56, Bit.add(byteGet64(m, i * 56), 1));
  let v := byteSet64(m, j * 56, Bit.add(byteGet64(m, j * 56), 10));
  main(m, i, j + 1)''',
            ref='''if (m->n < 168 || i >= 3) return 0; if (j >= 3) {i++; j = i; continue;}
put(m, i * 56, get(m, i * 56) + 1); put(m, j * 56, get(m, j * 56) + 10); j++;'''),
        # x64 ran eight elements per pass after checking for four, and left through the wrong exit.
        'axpy-count-and-exit': Program('d s j k p', 'ma', inputs=axpy, doubles=True,
            source=f'''if j >= p then d else if d > 504 || s > 504 then 7 else
  let w := byteSet64(m, d, {y_plus_kx});
  main(m, a, Bit.add(d, 8), Bit.add(s, 8), Bit.add(j, 1), k, p)''',
            ref='''if (j >= p) return d; if (d > 504 || s > 504) return 7;
put(m, d, fadd(get(m, d), fmul(k, get(a, s)))); d += 8; s += 8; j++;'''),
        'axpy-one-buffer': Program('d s j k p', 'm', inputs=axpy, doubles=True,
            source='''if j >= p then 7 else if d > 504 || s > 504 then 7 else
  let w := byteSet64(m, d, Float.add(byteGet64(m, d), Float.mul(k, byteGet64(m, s))));
  main(m, Bit.add(d, 8), Bit.add(s, 8), Bit.add(j, 1), k, p)''',
            ref='''if (j >= p || d > 504 || s > 504) return 7;
put(m, d, fadd(get(m, d), fmul(k, get(m, s)))); d += 8; s += 8; j++;'''),
        # Two limits on one offset: the vector passes must stop at the smaller one.
        'axpy-two-limits': Program('d j k p', 'ma', doubles=True,
            inputs='x[0] = rnd() % 30 * 8; x[1] = rnd() % 3; x[2] = dbl(1 << rnd() % 3); x[3] = rnd() % 60;',
            source='''if j >= p then 7 else if d > 504 || d > 128 then 7 else
  let w := byteSet64(m, d, Float.add(byteGet64(m, d), Float.mul(k, byteGet64(a, d))));
  main(m, a, Bit.add(d, 8), Bit.add(j, 1), k, p)''',
            ref='if (j >= p || d > 128) return 7; put(m, d, fadd(get(m, d), fmul(k, get(a, d)))); d += 8; j++;'),
        # These run in vector passes. The offsets may be uneven, the limit low and the count close to 2^64.
        'axpy-in-passes': Program('j k d s p z', 'ma', doubles=True,
            inputs='x[0] = rnd() % 9 ? rnd() % 9 : ~0ull - rnd() % 20; x[1] = dbl(1 << rnd() % 3);'
                   'x[2] = rnd() % 200; x[3] = rnd() % 200; x[4] = rnd() % 9 ? rnd() % 60 : ~0ull - rnd() % 3;',
            source='''if j >= p then d else if s > 256 || d > 256 then d else
  let u := byteGet64(m, d); let w := byteSet64(m, d, Float.add(Float.mul(byteGet64(a, s), k), u));
  main(m, a, Bit.add(j, 1), k, Bit.add(d, 8), Bit.add(s, 8), p, z)''',
            ref='''if (j >= p || d > 256 || s > 256) return d;
put(m, d, fadd(get(m, d), fmul(k, get(a, s)))); d += 8; s += 8; j++;'''),
        # Parameter 8 stays on the stack: "no register" was pinned as if it were one, or its update was dropped.
        'stack-parameter-pin': Program('d s j k p q', 'ma', doubles=True,
            inputs='x[0] = rnd() % 30 * 8; x[1] = 256 + rnd() % 30 * 8; x[2] = rnd() % 9; x[3] = dbl(1); x[4] = 64; x[5] = dbl(2);',
            source=f'''if j >= p then j else if s > 504 || d > 504 then 1 else
  let w := byteSet64(m, d, {y_plus_kx});
  main(m, a, d, s, Bit.add(j, 1), q, p, s)''',
            ref='''if (j >= p) return j; if (d > 504 || s > 504) return 1;
put(m, d, fadd(get(m, d), fmul(k, get(a, s)))); j++; k = q; q = s;'''),
        'stack-parameter-update': Program('p n r s t u v w', checked=False, inputs=small,
            source='''if n = 0 then w else let a := s; let b := 0; let d := 0;
  main(1 / 2, n - 1, s, b % 2, d % 1, n, v, 1)''',
            ref='if (!n) return w; u64 old = n; p = 0; n--; r = s; s = 0; t = 0; u = old; w = 1;'),
        'stack-parameter-step': Program('p q r s n t', 'am', inputs=small,
            source='''if n = 0 then p else if s > byteLen(m) then main(a, m, Bit.add(p, 1), q, 0, q, Bit.sub(n, 1), Bit.add(t, 1)) else
  if p >= byteLen(a) then Bit.add(s, t) else main(a, m, Bit.add(p, t), Bit.add(q, p), 0, q, Bit.sub(n, 1), t)''',
            ref='''if (!n) return p; r = 0; n--; if (s > m->n) {p++; s = q; t++; continue;}
if (p >= a->n) return s + t; u64 p0 = p; p += t; s = q; q += p0;'''),
        # x64 hoisted `1 ^ i`: the dependence walk stopped at a literal first operand.
        'literal-first-operand': Program('i stop', inputs=small,
            source='let t := Bit.xor(1, i); if i >= stop then t else main(Bit.add(i, 1), stop)',
            ref='u64 t = 1 ^ i; if (i >= stop) return t; i++;'),
        'let-before-header': Program('i stop p q', 'a', inputs='x[0] = rnd() % 9; x[1] = rnd() % 48;',
            source='''let t := p; if i >= stop || i >= byteLen(a) then t else
  main(a, Bit.add(i, 1), stop, q, Bit.add(p, 1))''',
            ref='u64 t = p; if (i >= stop || i >= a->n) return t; p = q; q = t + 1; i++;'),
        # Both versions of a probed loop shared the exit value of the inner header.
        'two-exit-values': Program('i p stop', 'am', inputs='x[0] = rnd() % 9; x[2] = rnd() % 48;',
            source='''if byteLen(m) < 1 then 1 else if byteLen(m) < 2 then 2 else if byteLen(a) < 8 then p else
  if i >= stop || stop > 9 then 0 else main(a, m, Bit.add(i, 1), 0, stop)''',
            ref='''if (m->n < 1) return 1; if (m->n < 2) return 2; if (a->n < 8) return p; if (i >= stop || stop > 9) return 0;
i++; p = 0;'''),
        # x64 moved a value to XMM on one side of && only, or to the XMM that carries a call result.
        'spill-in-short-circuit': Program('n p q r s t', 'm', inputs=small,
            source='''if n = 0 then q else let y := p; let z := 0;
  if byteLen(m) >= 8 && p <= Bit.sub(byteLen(m), 8) then
    let g := byteGet64(m, p);
    main(m, Bit.sub(n, 1), r, z, y, p, (if y <= t && 79 > g then 0 else 9))
  else main(m, Bit.sub(n, 1), y, q, s, 5, Bit.sub(1, r))''',
            ref='''if (!n) return q; u64 y = p, r0 = r, s0 = s; n--;
if (m->n >= 8 && p <= m->n - 8) {u64 g = get(m, p); t = y <= t && 79 > g ? 0 : 9; p = r0; q = 0; r = y; s = y;}
else {t = 1 - r0; r = s0; s = 5;}'''),
        'spill-across-call': Program('p q n r s t u v', checked=False, inputs=small,
            helpers='partial def pick(a: u64, b: u64) : u64 := if b = 0 then 0 else a\n',
            source='''if n = 0 then t else if s >= p then (
  if u > 0 then main((if v >? 1 then 0 else t), s, n - 1, t - r, 0 / 5, u, pick(1, (18446744073709551614 - s) % 16), 0)
  else main(u, 1, n - 1, 0, 0, 0, u, v)) else main(0, v, n - 1, t, 0, n, r, 1)''',
            ref='''if (!n) return t; u64 r0 = r, s0 = s, t0 = t, u0 = u, n0 = n; n--;
if (s >= p) {if (u) {p = (int64_t)v > 1 ? 0 : t; q = s0; r = t0 - r0; s = 0; t = u0; u = (18446744073709551614ull - s0) % 16 ? 1 : 0; v = 0;}
else {p = u0; q = 1; r = s = t = 0;}} else {p = 0; q = v; r = t0; s = 0; t = n0; u = r0; v = 1;}'''),
        # The loop body was compiled first, and the exit then reused the register of a let only it reads.
        'let-used-by-exit': Program('p q n st r s', 'a', inputs=small,
            source='''if n = 0 then 0 else if byteLen(a) < 8 then n else let y := 0;
  if r > (byteLen(a) - 8) / 8 then Bit.mul(16, y) else let z := 0; main(a, z, q, Bit.sub(n, 1), 0, r, 0)''',
            ref='if (!n) return 0; if (a->n < 8) return n; if (r > (a->n - 8) / 8) return 0; p = st = s = 0; n--;'),
        'one-shifted-left': Program('i stop p q r', 'a', inputs='x[0] = rnd() % 9; x[1] = rnd() % 48;',
            source='''if i >= byteLen(a) || i >= stop then Bit.shl(1, 26) else
  let ch := byteGet(a, i); main(a, i + 1, stop, 0, q, ch)''',
            ref='if (i >= a->n || i >= stop) return 1 << 26; r = a->p[i]; p = 0; i++;'),
        # Both backends reused the register of `y`, an alias of p, although p is read again.
        'alias-coalescing': Program('n p j', inputs=small,
            source='''if n = 0 then p else let y := p; let z := if j > 0 then 0 else y;
  main(Bit.sub(n, 1), Bit.add(Bit.mul(p, 10), Bit.mul(z, 159)), Bit.add(j, 1))''',
            ref='if (!n) return p; p = p * 10 + (j > 0 ? 0 : p) * 159; n--; j++;'),
        # ARM64 jumped back past `j > n`, which reads the j it had just changed, and never returned.
        'arm64-inner-header': Program('n i j', inputs=small,
            source='''if i > n then i else if j > n then main(n, Bit.add(i, 1), 0) else
  if i > 100 then 0 else main(n, i, Bit.add(j, 1))''',
            ref='if (i > n) return i; if (j > n) {i++; j = 0; continue;} if (i > 100) return 0; j++;'),
        # ARM64 returned its cached p*K register as an ordinary value.
        'arm64-two-products': Program('i stop p q r', 'a', inputs='x[0] = rnd() % 9; x[1] = rnd() % 48;',
            source='''if i >= byteLen(a) || i >= stop then p else let ch := byteGet(a, i); let y := p;
  if 1 > p then main(a, i + 1, stop, ch, 0, 0) else
  main(a, i + 1, stop, Bit.add(Bit.mul(p, 31), Bit.mul(y, 9223372036854775807)), 0, 1)''',
            ref='''if (i >= a->n || i >= stop) return p; u64 ch = a->p[i]; i++;
if (1 > p) {p = ch; q = r = 0;} else {p = p * 31 + p * 9223372036854775807ull; q = 0; r = 1;}'''),
        'arm64-product-then-step': Program('p q st n r', 'a', inputs=small,
            source='''if n = 0 then st else if r > n then main(a, 1, Bit.add(q, 1), Bit.mul(q, 16), Bit.sub(n, 1), r)
  else main(a, 1, 1, 0, Bit.sub(n, 1), p)''',
            ref='if (!n) return st; if (r > n) {st = q * 16; q++; p = 1;} else {r = p; p = q = 1; st = 0;} n--;'),
        # x64 skipped `i`, then used the address of its syntax node as a register number. Whether that
        # worked depended on the address, so put unrelated functions of several sizes in front.
        **{f'bit-set-{k}': Program('j stop p', 'm', inputs='m1.n = 40; x[0] = rnd() % 9; x[1] = 319 - rnd() % 99; x[2] = 1 + rnd() % 20;',
            helpers=''.join(f'def unrelated{i}(a: u64) : u64 := {"a" if i % 2 else "a / 2"}\n' for i in range(k)),
            need='byteLen(m) > stop / 8', source='''if j > stop then 0 else let i := Bit.shr(j, 3);
  let w := byteSet(m, i, Bit.or(byteGet(m, i), Bit.shl(1, Bit.and(j, 7))));
  let n := Bit.add(j, p); if n < j then 0 else main(m, n, stop, p)''',
            ref='if (j > stop) return 0; m->p[j >> 3] |= 1 << (j & 7); if (j + p < j) return 0; j += p;')
           for k in range(8)},
    }


# --- 2. Every update of (a, b, c) from {a, b, c, a+b, 0}, observing one variable. ---

def update_shapes(checked):
    v = {x: ('var', x) for x in 'abcn'}
    values = [v['a'], v['b'], v['c'], ('add', v['a'], v['b']), ('num', 0)]
    for k, (new, out) in enumerate(itertools.product(itertools.product(values, repeat=3), 'abc')):
        step = ('next', [('sub', v['n'], ('num', 1)), *new])
        yield f'update-{k}', Program('n a b c', checked=checked, inputs='x[0] = rnd() % 5;',
                                     body=('when', ('=', v['n'], ('num', 0)), ('ret', v[out]), step))


# --- 3. Random loops in the shapes the backends specialise. -----------------

class Random:
    def __init__(self, seed, checked):
        self.r, self.checked, self.names = random.Random(seed), checked, 0

    def fresh(self):
        self.names += 1
        return f't{self.names}'

    def value(self, env, depth):
        r, x = self.r, self.r.random()
        if depth == 0 or x < .2:
            return ('var', r.choice(env)) if r.random() < .75 else ('num', r.choice(WORDS))
        a = self.value(env, depth - 1)
        if x < .6:
            return r.choice(['add', 'add', 'sub', 'mul']), a, self.value(env, depth - 1)
        if x < .78 and self.checked:
            if r.random() < .5:
                return r.choice(['and', 'or', 'xor']), a, self.value(env, depth - 1)
            return r.choice(['shl', 'shr']), a, ('num', r.randrange(64))
        if x < .88:
            return r.choice(['div', 'mod']), a, ('num', r.choice([1, 2, 3, 5, 8, 10, 16, 100, 641, 1000003, 2**32]))
        return 'if', self.test(env, depth - 1), a, self.value(env, depth - 1)

    def test(self, env, depth):
        x = self.r.random()
        if depth and x < .25:
            return self.r.choice(['&&', '||']), self.test(env, depth - 1), self.test(env, depth - 1)
        if depth and x < .3:
            return '!', self.test(env, depth - 1)
        return self.r.choice(['=', '!=', '<', '<=', '>', '>=']), self.value(env, 1), self.value(env, 1)

    def out(self, env):
        return 'ret', ('var', self.r.choice(env)) if self.r.random() < .5 else self.value(env, 2)

    def step(self, params, env, fixed):
        """New arguments. fixed maps a parameter to the value it must take."""
        def new(p):
            plain = [('var', p), ('var', self.r.choice(env)), ('num', self.r.choice([0, 1, 9]))]
            return self.r.choice(plain + [self.value(env, 2), self.value(env, 1), ('add', ('var', p), self.value(env, 1))])
        return 'next', [fixed.get(p) or new(p) for p in params]

    def outside(self, i, buf, width):
        return ('>=', ('var', i), ('len', buf)) if width == 1 else ('>', ('var', i), ('words', buf))

    def body(self, params, env, fixed, depth, bufs, wide, ok):
        """Straight-line code and guards around one step. ok lists (index, buffer, width) proved in bounds."""
        r, x = self.r, self.r.random()
        rest = lambda e=env, k=ok, d=1: self.body(params, e, fixed, depth - d, bufs, wide, k)
        if depth <= 0:
            return self.step(params, env, fixed)
        if ok and x < .3:
            i, buf, width = r.choice(ok)
            if buf == 'm' and r.random() < .45:
                return 'store', width, buf, ('var', i), self.value(env, 1), rest()
            t = self.fresh()
            return 'let', t, ('load', width, buf, ('var', i)), rest(env + [t])
        if bufs and x < .5:
            buf = r.choice(bufs)
            guard = r.choice(params), buf, 8 if buf in wide and r.random() < .6 else 1
            bad = self.out(env) if r.random() < .6 else self.step(params, env, fixed)
            return 'when', self.outside(*guard), bad, rest(k=ok + [guard])
        if x < .62:
            limit = '>', ('var', r.choice(env)), ('num', r.choice([3, 57, 200, 2**20, 1844674407370955160]))
            return 'when', limit, self.out(env), rest()
        if x < .82:
            t = self.fresh()
            return 'let', t, self.value(env, 3), rest(env + [t])
        return 'when', self.test(env, 2), rest(), rest(d=2)

    def leading(self, params, body):
        return ('let', 't0', self.value(params, 2), body) if self.r.random() < .25 else body

    def counted(self):
        """A countdown with up to eight arguments."""
        r = self.r
        bufs = r.choice(['', 'a', 'm', 'am']) if self.checked else ''
        params = [f'p{k}' for k in range(r.randrange(2, 9 - len(bufs)))]
        n = r.choice(params)
        fixed = {n: ('sub', ('var', n), ('num', 1))}
        body = ('when', ('=', ('var', n), ('num', 0)), self.out(params), self.body(params, params, fixed, r.randrange(1, 6), bufs, '', []))
        return Program(' '.join(params), bufs, self.checked, self.leading(params, body), inputs=f'x[{params.index(n)}] = rnd() % 24;')

    def scan(self):
        """An index scan, optionally with a second index that resets for each row."""
        r = self.r
        bufs = r.choice(['a', 'm', 'am', 'ma'])
        wide = [b for b in bufs if r.random() < .5]
        params = ['i'] + ['stop'] * (r.random() < .6) + ['j'] * (r.random() < .5) + [f'p{k}' for k in range(r.randrange(4))]
        params = params[:8 - len(bufs)]
        r.shuffle(params)
        var = lambda x: ('var', x)
        up = {'i': ('add', var('i'), ('num', r.choice([1, 1, 1, 2, 3])))}
        up.update({p: var(p) for p in params if p == 'stop' or p[0] == 'p' and r.random() < .3})
        buf = r.choice(bufs)
        first = 'i', buf, 8 if buf in wide and r.random() < .6 else 1
        head = self.outside(*first)
        if 'stop' in params:
            head = r.choice([('||', ('>=', var('i'), var('stop')), head), ('||', head, ('>=', var('i'), var('stop')))])
        depth = r.randrange(1, 6)
        if 'j' in params and r.random() < .6:
            other = r.choice(bufs)
            inner = 'j', other, 8 if other in wide and r.random() < .6 else 1
            row = dict(up, j=r.choice([('num', 0), ('add', var('i'), ('num', 1)), var('i'), var('j')]))
            cell = dict(up, i=var('i'), j=('add', var('j'), ('num', 1)))
            body = ('when', self.outside(*inner), self.step(params, params, row),
                    self.body(params, params, cell, depth, bufs, wide, [first, inner]))
        else:
            body = self.body(params, params, up, depth, bufs, wide, [first])
        body = self.leading(params, ('when', head, self.out(params), body))
        for b in wide:
            body = ('when', ('<', ('len', b), ('num', 8)), self.out(params), body)
        small = ''.join(f'if (rnd() % 4) x[{k}] = rnd() % {48 if p == "stop" else 9};' for k, p in enumerate(params) if p in ('stop', 'j'))
        return Program(' '.join(params), bufs, True, body, inputs=f'x[{params.index("i")}] = rnd() % 9; {small}')

    def machine(self):
        """A state variable selects an arm. Arms check a length, then index words."""
        r = self.r
        bufs = r.choice(['a', 'm', 'am', 'ma'])
        params = (['n', 'st'] + [f'p{k}' for k in range(r.randrange(1, 5))])[:8 - len(bufs)]
        r.shuffle(params)
        arms = r.randrange(2, 5)

        def arm():
            fixed = {'n': ('sub', ('var', 'n'), ('num', 1)), 'st': ('num', r.randrange(arms))}
            buf = r.choice(bufs)
            if r.random() < .4:
                return self.body(params, params, fixed, r.randrange(1, 5), bufs, '', [])
            return ('when', ('<', ('len', buf), ('num', 8)), self.out(params),
                    self.body(params, params, fixed, r.randrange(1, 6), bufs, buf, []))
        body = arm()
        for k in reversed(range(arms - 1)):
            body = ('when', ('=', ('var', 'st'), ('num', k)), arm(), body)
        small = ''.join(f'if (rnd() % 4) x[{k}] = rnd() % 9;' for k in range(len(params)))
        return Program(' '.join(params), bufs, True, ('when', ('=', ('var', 'n'), ('num', 0)), self.out(params), body),
                       inputs=f'{small} x[{params.index("n")}] = rnd() % 24; x[{params.index("st")}] = rnd() % 4;')

    def axpy(self):
        """y[d] += k * x[s] and near misses: other strides, bounds, exits, buffers and stores."""
        r = self.r
        bufs = r.choice(['ma', 'ma', 'am', 'm'])
        params = ['d', 's', 'j', 'k'] + [f'p{k}' for k in range(r.choice([0, 0, 1, 2]))]
        if r.random() < .5:
            r.shuffle(params)
        var = lambda x: ('var', x)
        by = lambda x, k: ('add', var(x), ('num', k)) if k else var(x)
        fixed = {'d': by('d', r.choice([8, 8, 8, 8, 16, 0])), 's': by('s', r.choice([8, 8, 8, 8, 16, 0])),
                 'j': by('j', r.choice([1] * 9 + [2])), 'k': var('p1' if 'p1' in params and r.random() < .1 else 'k')}
        fixed.update({p: r.choice([var(p), var(p), by(p, 1), var('d')]) for p in params if p[0] == 'p'})
        body = 'next', [fixed[p] for p in params]
        product = r.sample([var('k'), ('loadf', r.choice(bufs), 's')], 2)
        total = r.sample([('loadf', 'm', 'd'), ('fmul', *product)], 2)
        if r.random() < .1:
            body = 'storef', 'm', r.choice('ds'), var('k'), body
        body = 'storef', 'm', 'd' if r.random() < .95 else 's', ('fadd', *total), body
        if r.random() < .1:
            body = 'storef', 'm', 'd', var('k'), body
        guards = r.sample([('>', var('d'), ('num', 504)), ('>', var('s'), ('num', 504))], 2)
        if r.random() < .15:
            guards[0] = '||', guards[0], ('>', var(r.choice(params)), ('num', r.choice([3, 504])))
        exits = [('ret', r.choice([('num', 7), ('num', 7), var(r.choice(params))])) for _ in range(2)]
        bound = var('p0') if 'p0' in params and fixed['p0'] == var('p0') else ('num', r.choice([5, 17, 64]))
        body = 'when', (r.choice(['>=', '>=', '>=', '>']), var('j'), bound), exits[0], ('when', ('||', *guards), exits[1], body)
        x = {p: f'x[{k}]' for k, p in enumerate(params)}
        inputs = ''.join(f'{x[p]} = rnd() % 50; ' for p in params if p[0] == 'p')
        inputs += f'{x["d"]} = rnd() % 40 * 8; {x["s"]} = rnd() % 40 * 8; {x["j"]} = rnd() % 16 ? rnd() % 9 : ~0ull - rnd() % 4; '
        return Program(' '.join(params), bufs, True, self.leading(params, body), inputs=inputs + f'{x["k"]} = dbl(1 << rnd() % 3);', doubles=True)


# --- Compile both versions, link one driver, run every program in its own process. ---

HEAD = r'''#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>
typedef uint64_t u64;
typedef struct {uint8_t *p; u64 n;} Buf;
typedef struct {u64 value, ok;} Result;
static u64 seed; static volatile int in_reference; static const char *running;
static u64 rnd(void) {u64 z = seed += 0x9e3779b97f4a7c15ull; z = (z ^ z >> 30) * 0xbf58476d1ce4e5b9ull; z = (z ^ z >> 27) * 0x94d049bb133111ebull; return z ^ z >> 31;}
static u64 word(void) {static const u64 k[] = {0, 1, 2, 7, 8, 63, 64, 255, 4294967295ull, 4294967296ull, 1ull << 63, ~0ull, ~0ull - 1};
 u64 r = rnd(); switch (r % 4) {case 0: return k[rnd() % 13]; case 1: return rnd() % 40; case 2: return rnd() >> rnd() % 64; default: return rnd();}}
static u64 get(const Buf *b, u64 i) {u64 v; memcpy(&v, b->p + i, 8); return v;}
static void put(const Buf *b, u64 i, u64 v) {memcpy(b->p + i, &v, 8);}
static u64 dbl(double d) {u64 v; memcpy(&v, &d, 8); return v;}
static double num(u64 v) {double d; memcpy(&d, &v, 8); return d;}
static u64 fadd(u64 a, u64 b) {return dbl(num(a) + num(b));}
static u64 fmul(u64 a, u64 b) {return dbl(num(a) * num(b));}
static void digits(Buf b) {for (u64 i = 0; i < b.n; i++) b.p[i] = 48 + rnd() % 10; if (b.n && rnd() % 3 == 0) b.p[rnd() % b.n] = 'x';}
static void late(int s) {(void)s; printf("%s: %s did not return\n", running, in_reference ? "the C reference" : "Fire"); fflush(stdout); _exit(1);}
'''


def driver(programs):
    out = [HEAD]
    for name, p in programs:
        f, size, n = name.replace('-', '_'), 544 if p.doubles else 224, len(p.params)
        kinds = ', '.join(['const Buf *'] * len(p.bufs) + ['u64'] * n)
        args = ', '.join(['&%s2' % b for b in p.bufs] + [f'x[{k}]' for k in range(n)])
        fill = ('for (int i = 16; i < 528; i += 8) {put(&whole_a, i, dbl(rnd() % 50)); put(&whole_m, i, dbl(rnd() % 50));}'
                'a1.n = m1.n = 512;') if p.doubles else ''
        call = f'Result r = fire_{f}({args}); u64 got = r.value; int ok = r.ok == 1;' if p.checked else f'u64 got = fire_{f}({args}); int ok = 1;'
        show = ', '.join([f'(unsigned long long)x[{k}]' for k in range(n)])
        out.append(p.c(f'ref_{f}') + f'''extern {'Result' if p.checked else 'u64'} fire_{f}({kinds});
static void test_{f}(void) {{seed = {zlib.crc32(name.encode())}; for (int run = 0; run < 160; run++) {{
 static uint8_t am[{size}], mm[{size}], save[{size}], want[{size}]; u64 x[8]; for (int i = 0; i < 8; i++) x[i] = word();
 for (int i = 0; i < {size}; i++) {{am[i] = rnd(); mm[i] = rnd();}}
 u64 long_run = run % 3 ? 41 : 65; Buf whole_a = {{am, {size}}}, whole_m = {{mm, {size}}}, a1 = {{am + 16, rnd() % long_run}}, m1 = {{mm + 16, rnd() % long_run}}, a2, m2;
 (void)whole_a; (void)whole_m; m2 = m1; {fill} {p.inputs} a2 = a1; m2.p = mm + 16; m2.n = m1.n; memcpy(save, mm, {size});
 in_reference = 1; u64 expected = ref_{f}({args}); in_reference = 0; memcpy(want, mm, {size}); memcpy(mm, save, {size});
 {call} (void)a2; (void)m2;
 if (got != expected || !ok || memcmp(mm, want, {size})) {{printf("%s: want %llu, got %llu, ok %d, memory %s, lengths a=%llu m=%llu, inputs", "{name}",
  (unsigned long long)expected, (unsigned long long)got, ok, memcmp(mm, want, {size}) ? "differs" : "same", (unsigned long long)a1.n, (unsigned long long)m1.n);
  printf("{' %llu' * n}\\n", {show}); fflush(stdout); _exit(1);}}}} _exit(0);}}
''')
    table = ', '.join('{"%s", test_%s}' % (name, name.replace('-', '_')) for name, _ in programs)
    out.append(f'''int main(void) {{struct {{const char *name; void (*run)(void);}} t[] = {{{table}}}; int bad = 0;
for (unsigned i = 0; i < sizeof t / sizeof *t; i++) {{fflush(stdout); pid_t p = fork(); if (!p) {{running = t[i].name; signal(SIGALRM, late); alarm(2); t[i].run();}}
 int s; waitpid(p, &s, 0); if (WIFSIGNALED(s)) printf("%s: crashed with signal %d\\n", t[i].name, WTERMSIG(s)); bad |= s != 0;}} return bad;}}
''')
    return ''.join(out)


def run_batch(job):
    programs, work, opts = job
    work.mkdir()
    objects, rejected, linked = [], [], []
    for name, p in programs:
        cmd = [str(opts.compiler), f'--{opts.target}', '--lib' if p.checked else '--system', 'fire_' + name.replace('-', '_')]
        r = subprocess.run(cmd, input=p.fire().encode(), capture_output=True, timeout=120)
        if r.returncode:
            rejected.append((name, r.stderr.decode('utf-8', 'replace').strip()))
            continue
        objects.append(work / f'{name}.o')
        objects[-1].write_bytes(r.stdout)
        linked.append((name, p))
    if not linked:
        return [], rejected
    (work / 'driver.c').write_text(driver(linked))
    cc = [os.environ.get('CC', 'cc'), '-std=gnu11', '-O1', '-w', '-ffp-contract=off']
    cc += ['-arch', 'x86_64' if opts.target.endswith('x64') else 'arm64'] if sys.platform == 'darwin' else ['-no-pie']
    subprocess.run([*cc, str(work / 'driver.c'), *map(str, objects), '-o', str(work / 'driver')], check=True, timeout=300)
    r = subprocess.run([*opts.launch, str(work / 'driver')], capture_output=True, text=True, timeout=900)
    failures = [line for line in r.stdout.splitlines() if ':' in line]
    if r.returncode and not failures:
        failures = [f'{programs[0][0]}: driver failed ({r.returncode}) {r.stderr[-200:]}']
    return failures, rejected


def check(label, programs, opts):
    programs = list(programs)
    batches = [programs[i:i + 40] for i in range(0, len(programs), 40)]
    failures, rejected = [], []
    with tempfile.TemporaryDirectory(prefix='fire-loops-') as tmp, ThreadPoolExecutor(opts.jobs) as pool:
        for bad, no in pool.map(run_batch, [(b, Path(tmp) / str(i), opts) for i, b in enumerate(batches)]):
            failures += bad
            rejected += no
    source = dict(programs)
    for line in failures[:3]:
        print(line, source[line.split(':')[0]].fire(), sep='\n', file=sys.stderr)
    for name, why in rejected[:3]:
        print(f'{name}: rejected: {why}', source[name].fire(), sep='\n', file=sys.stderr)
    print(f'{opts.target} {label}: {len(programs) - len(rejected)} programs, {len(failures)} wrong, {len(rejected)} rejected', flush=True)
    # A rejected program tests nothing. Tolerate a stray one in the random parts only.
    return not failures and len(rejected) <= (len(programs) // 100 if label.startswith('random') else 0)


def main():
    system, arch = platform.system(), {'aarch64': 'arm64', 'arm64': 'arm64', 'x86_64': 'x64'}.get(platform.machine())
    host = f'{"macos" if system == "Darwin" else "linux"}-{arch}'
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--compiler', type=Path, default=ROOT / '.fire-build/firec')
    parser.add_argument('--target', default=host, choices=[host] + ['macos-x64'] * (host == 'macos-arm64'))
    parser.add_argument('--count', type=int, default=240, help='random programs of each kind')
    parser.add_argument('--seed', type=int, default=1)
    parser.add_argument('--jobs', type=int, default=min(4, os.cpu_count() or 1))
    opts = parser.parse_args()
    if system not in ('Darwin', 'Linux') or arch is None:
        raise SystemExit('requires Linux or macOS on ARM64 or x64')
    opts.launch = ['arch', '-x86_64'] if opts.target != host else []

    def rand(kind, checked=True):
        for k in range(opts.count):
            yield f'{kind}-{opts.seed}-{k}', getattr(Random(f'{kind}{checked}{opts.seed}.{k}', checked), kind)()
    parts = [('pinned faults', pinned().items()), ('checked updates', update_shapes(True)), ('system updates', update_shapes(False)),
             ('random counted loops', rand('counted')), ('random system loops', rand('counted', False)),
             ('random index scans', rand('scan')), ('random state machines', rand('machine')), ('random axpy loops', rand('axpy'))]
    results = [check(label, programs, opts) for label, programs in parts]
    if not all(results):
        raise SystemExit('FAIL: compiled loops differ from C')
    print(f'PASS: {opts.target} loops match C')


if __name__ == '__main__':
    main()
