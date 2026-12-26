#!/usr/bin/env python3
"""Live values in register loops: every program must return what plain C returns.

A register loop keeps parameters, lets, Float values, byte masks and slice
pointers in registers at once. PROGRAMS holds one small loop for each way that
went wrong, with the same function written in C:
  mask against a parked Float constant or a Float temporary (ARM64)
  nested Float subtraction, an index evaluated between two Float loads (ARM64)
  a store inside the index or value of a store whose result is unused (ARM64)
  a let that moves to an XMM register in code a jump can skip (x64)
  a let that such a register holds as operand of % or of an overflow test (x64)
  a let without a register because its uses looked like a bit test (x64)
  the scan for zero bits, used for loops that only look like it (x64, ARM64)
  the `n < j` overflow test of `let n := j + step` at the end of a loop (x64)
  everything that is still needed after a call in an arm of an `if` (both)
  a word of a slice that was loaded once, before the length test, and kept over calls (x64)
  the word a loop remembers for an offset, after a store to the same offset (ARM64)
  a length test of `let o := i * 8` whose let stays in the register of i (ARM64)
  the two registers that hold `pointer + index`: taken for a temporary or a loaded word (ARM64)
  a loop that jumped back to its prologue and saved x19 to x28 on every round (ARM64)
The general_* programs call a function on every round, so they are compiled by the
general path: operands in their homes, their order, and the parameters of the next round.
The buffer_* programs use ByteBufs and a Stat outside loops.
SHAPES are loops with seven words, three slices and masks in every position of a
condition. They have no C form: --lib-reference on x64, which has no register
loops, gives the expected words. check_random_loops.py makes more loops.
CALLS, on the same terms, are loops of one to seven words with calls of one to six arguments in every order,
and with loops inside that call from their guard, their step, their result or their first value.
On x64 Linux the code is read as well: RSP at each call, what each POP restores, the registers a callee
must preserve, and in call_saves_live that a call saves only what is read after it.
The bool_* programs keep bools in registers, as the word 0 or 1; the entry has to refuse any other word.

Each program runs on slices that end before a guard page or start after one; the
bytes of the MutBytes are compared too. Targets: native, linux-x64-v3, linux-arm64 under
qemu and windows-x64 with ms_abi when the host can run them.

--mutations also builds a compiler without each fix and requires a wrong answer, on x64 from
linux-x64-v3 too when the CPU has it.
"""
from pathlib import Path
import argparse
import re
import shutil
import sys
import subprocess
import tempfile

import check_byte_masks as masks

ROOT = Path(__file__).resolve().parents[1]
MAIN = 'partial def main(a: Bytes, b: Bytes, m: MutBytes, n: u64, p: u64, q: u64, f: u64, g: u64) : u64 := '
ONE, TWO, HALF, MINUS = 4607182418800017408, 4611686018427387904, 4602678819172646912, 13830554455654793216
DONE = 'n = 0 || byteLen(b) < 64'
FAR = '''
partial def walk(k: u64, x: u64, y: u64, acc: u64) : u64 :=
  if k = 0 then acc else
  let s := Bit.xor(Bit.mul(x, 2147483647), Bit.mul(y, 1023));
  if Bit.and(s, 1) = 1 then walk(k - 1, Bit.add(x, s), y, Bit.add(Bit.mul(acc, 5), Bit.add(Bit.mul(x, 2147483647), Bit.mul(y, 1023))))
  else walk(k - 1, Bit.add(x, y), Bit.add(y, 3), Bit.sub(Bit.mul(acc, 5), Bit.mul(x, 2147483647)))
partial def far(x: u64, y: u64, z: u64) : u64 := if x = 987654321 then far(y, x, z) else Bit.add(walk(3, x, y, z), Bit.mul(z, 7))'''
POKE = '''
partial def poke(m: MutBytes, i: u64, x: u64) : u64 :=
  if i = 987654321 then poke(m, x, i) else
  if byteLen(m) < 8 || i > byteLen(m) - 8 then x else Bit.xor(byteSet64(m, i, Bit.mul(x, 2147483647)), 77)'''
TURN = f'''
partial def turn(k: u64, x: u64, acc: u64) : u64 :=
  if k = 0 then acc else
  let y := Float.mul(Bit.or(Bit.and(x, 255), {ONE}), 4613937818241073152);
  let c := if Float.cmp(y, 4613937818241073152) = 2 then 5 else 6;
  let d := if Float.cmp(Float.add(y, y), 4613937818241073152) = 0 then 7 else c;
  turn(k - 1, Bit.add(x, 1), Bit.add(Bit.mul(acc, 3), Bit.xor(d, Float.sub(y, Float.mul(y, 4602678819172646912)))))'''
# mix1 to mix6 take one to six words and write every register that a callee may write.
MIX = '''
partial def spin(k: u64, a: u64, b: u64, c: u64, d: u64, e: u64, f: u64, g: u64) : u64 :=
  if k = 0 then Bit.xor(Bit.add(a, Bit.mul(b, 3)), Bit.xor(Bit.add(c, Bit.mul(d, 5)), Bit.xor(Bit.add(e, Bit.mul(f, 7)), g))) else
  spin(k - 1, Bit.add(b, 1), Bit.xor(c, k), Bit.add(d, a), Bit.mul(e, 9), Bit.xor(f, b), Bit.add(g, c), Bit.xor(a, 77))
''' + ''.join(f'''partial def mix{k}({', '.join(f'{x}: u64' for x in 'abcdef'[:k])}) : u64 :=
  if a = 987654321 then mix{k}({', '.join('1bcdef'[:k])}) else spin(2, {', '.join([*'abcdef'[:k], '5', '40', '300', '2000', '1'][:6])}, 9)
''' for k in range(1, 7))


def bits(step='1', shift='j', index='k', limit='k >= byteLen(b)'):
    """Count the zero bits of b that a scan by bytes would count, with one detail changed."""
    c = limit.replace('byteLen(b)', 'b->n')
    return f'''
partial def go(b: Bytes, j: u64, n: u64, c: u64, z: u64) : u64 :=
  if j > n then c else
  let k := Bit.shr(j, 3);
  let t := if {limit} then 1 else Bit.and(Bit.shr(byteGet(b, {index}), Bit.and({shift}, 7)), 1);
  if t = 0 then go(b, Bit.add(j, {step}), n, Bit.add(c, 1), z) else go(b, Bit.add(j, {step}), n, c, z)
{MAIN}go(b, 0, Bit.mul(n, 9), 0, Bit.and(p, 1))''', f'''
  u64 c = 0, z = p & 1;
  for (u64 j = 0; j <= n * 9; j += {step}) {{ u64 k = j / 8; c += !(z * 0 + ({c}) || b->p[{index}] >> {shift} % 8 & 1); }}
  return c;'''


def crowded(use, c, v=('Bit.and(n, 63)', 'n & 63'), test=''):
    """v and w, then so many lets that they lose their registers, then z := use."""
    lets = [f'Bit.xor(Bit.mul(x, {2 * k + 3}), Bit.shr(x, {k + 1}))' for k in range(7)]
    mix = 'x'
    for k in range(7):
        mix = f'Bit.add(Bit.mul({mix}, 31), t{k})'
    body = ''.join(f'  let t{k} := {e};\n' for k, e in enumerate(lets))
    return f'''
partial def go(n: u64, x: u64, l: u64) : u64
  requires l < 1000
:=
  if n = 0 then x else
  let w := l + 64;
  let v := {v[0]};
{body}  let z := {use};
  {test}
  go(Bit.sub(n, 1), Bit.xor(z, {mix}), l)
{MAIN}go(Bit.and(n, 31), Bit.xor(p, q), Bit.and(q, 511))''', f'''
  u64 x = p ^ q, w = (q & 511) + 64;
  for (n &= 31; n; n--) {{
    u64 v = {v[1]}, z = {c}, y = x;
    {'if (z < v) return 0;' if test else ''}
    for (u64 k = 0; k < 7; k++) y = y * 31 + (x * (2 * k + 3) ^ x >> k + 1);
    x = z ^ y ^ w * 0;
  }}
  return x;'''


def mask_words():
    """Runs of ones in repeated elements of every size, turned by every kind of distance, and words that are close to one."""
    words = []
    for size in (2, 4, 8, 16, 32, 64):
        for ones in sorted({1, size // 2, size - 1}):
            for turn in sorted({0, 1, size // 2 - 1, size - 1}):
                run = (1 << ones) - 1
                element = (run >> turn | run << size - turn) & (1 << size) - 1
                words.append(sum(element << place for place in range(0, 64, size)))
    return words + [0x00FF00FF00FF00FE, 0xFFFF1234FFFF1234, 0x1234567812345678, 0x1234567812345679, 0x5C5C00005C5C0000, 0x100000002]


def wide_words():
    """Every operation with a constant on either side."""
    fire, c = '', ''
    ops = [('and', '&'), ('or', '|'), ('xor', '^'), ('add', '+'), ('mul', '*'), ('sub', '-')]
    for i, word in enumerate(mask_words()):
        name, sign = ops[i % 3]
        other, sign2 = ops[3 + i % 3]
        x, y = f'Bit.{name}(x, {word})', f'Bit.{other}({word}, y)'
        fire += f'  let v{i + 1} := Bit.xor(Bit.mul(v{i}, 31), Bit.add({x}, {y}));\n'
        c += f'    v = v * 31 ^ ((x {sign} {word}u) + ({word}u {sign2} y));\n'
    count = len(mask_words())
    return f'''
partial def go(n: u64, x: u64, y: u64, v0: u64) : u64 :=
  if n = 0 then v0 else
{fire}  go(n - 1, Bit.add(x, v{count}), Bit.xor(y, x), v{count})
{MAIN}go(Bit.and(n, 7), p, q, 1)''', f'''
  u64 x = p, y = q, v = 1;
  for (n &= 7; n; n--) {{
{c}    u64 z = x; x += v; y ^= z;
  }}
  return v;'''


def to_c(text):
    """A condition or value of `turned` and `bounds` in C."""
    text = re.sub(r'byteLen\((\w)\)', r'\1->n', re.sub(r'byteGet\((\w), (\w)\)', r'\1->p[\2]', text))
    return re.sub(r'byteGet64\((\w), (\w)\)', r'load(\1, \2)', re.sub(r'(?<![<>!])=', '==', text))


def turned():
    """name -> (Fire, C): loops whose `if` the compiler turns round, and `name by hand`: turned round in the source."""
    # The condition that is written, its opposite, what the arm behind the test may read, and the arm for the rest: does it
    # only change the state?
    index = [('i >= byteLen(a)', 'i < byteLen(a)', 'byteGet(a, i)'), ('byteLen(a) <= i', 'byteLen(a) > i', 'byteGet(a, i)'),
             ('byteLen(b) < 8 || i > byteLen(b) - 8', 'byteLen(b) >= 8 && i <= byteLen(b) - 8', 'byteGet64(b, i)'),
             ('byteLen(b) < 8 || byteLen(b) - 8 < i', 'byteLen(b) >= 8 && byteLen(b) - 8 >= i', 'byteGet64(b, i)'),
             ('byteLen(b) < 64 || i > byteLen(b) - 64 || Bit.and(x, 7) = 3', 'byteLen(b) >= 64 && i <= byteLen(b) - 64 && Bit.and(x, 7) != 3', 'byteGet64(b, i)'),
             ('x < 5 && y != 1 || i >= byteLen(a) || byteGet(a, i) = 97', '(x >= 5 || y = 1) && i < byteLen(a) && byteGet(a, i) != 97', 'byteGet(a, i)'),
             ('(i >= byteLen(a) || i >= byteLen(b)) || byteGet(a, i) <= byteGet(b, i)', '(i < byteLen(a) && i < byteLen(b)) && byteGet(a, i) > byteGet(b, i)', 'byteGet(b, i)')]
    state = [('x > y', 'x <= y', 'y'), ('Bit.and(x, 1) = 0', 'Bit.and(x, 1) != 0', '3'), ('Bit.and(y, 6) != 0 && x >= y', 'Bit.and(y, 6) = 0 || x < y', 'x')]
    res = {}
    for k, (test, other, read) in enumerate(index + state):
        # State 0 tests and goes on; state 1 comes behind it. The first arm of (0) computes, that of (1) only changes the state.
        for w in (0, 1) if k < len(index) else (1,):
            seldom = ('go(a, b, m, 1, i, n, x, y)', 'st = 1;') if w else ('go(a, b, m, 0, Bit.and(x, 15), n - 1, Bit.add(x, 1), y)', 'i = x & 15; x++; n--;')
            often = f'go(a, b, m, 0, Bit.add(i, 1), n - 1, y, Bit.add(Bit.mul(x, 31), {read}))'
            fire, c = ('', '') if w == 0 else (f'if st = 1 then go(a, b, m, 0, 0, n - 1, Bit.xor(x, 5), i) else\n  ', 'if (st == 1) { st = 0; n--; y = i; i = 0; x ^= 5; continue; }')
            for name, cond, first, second in ((f'turned_{k}{w}', test, seldom[0], often), (f'turned_{k}{w} by hand', other, often, seldom[0])):
                res[name] = f'''
partial def go(a: Bytes, b: Bytes, m: MutBytes, st: u64, i: u64, n: u64, x: u64, y: u64) : u64 :=
  if n = 0 then Bit.xor(x, Bit.add(Bit.mul(y, 3), i)) else
  {fire}if {cond} then {first} else {second}
{MAIN}go(a, b, m, 0, Bit.and(p, 7), n, p, q)''', f'''
  u64 st = 0, i = p & 7, x = p, y = q, z;
  while (n) {{
    {c}
    if ({to_c(test).replace("Bit.and(x, 7)", "(x & 7)").replace("Bit.and(x, 1)", "(x & 1)").replace("Bit.and(y, 6)", "(y & 6)")}) {{ {seldom[1]} }}
    else {{ z = x * 31 + {to_c(read)}; x = y; y = z; i++; n--; }}
  }}
  return x ^ (y * 3 + i) ^ st * 0;'''
    return res


def bounds():
    """name -> (Fire, C): byteLen(s) - k, tested in every round, for slices that stay, for some that change places, and
    with every register in use. A length may be smaller than k: then the test before says so. ARM64 keeps lengths in
    registers only in a loop that saves some, so all of these call in an arm."""
    uses = {'registers': 'a8 b8 a8 b8', 'widths': 'a8 a64 m64 a64 m8 a8 m8 m64', 'moves': 'a8 b8 m8 a8 b8 m8', 'pressure': 'a8 b8 a8 b8 a64 b64 a64 b64 m8 m8'}
    res = {}
    for name, use in uses.items():
        lets = ''.join(f"  let t{k} := if byteLen({u[0]}) < {u[1:]} || {'Bit.add(i, 5)' if k % 2 else 'i'} > byteLen({u[0]}) - {u[1:]} then {k} else byteGet64({u[0]}, {'Bit.add(i, 5)' if k % 2 else 'i'});\n" for k, u in enumerate(use.split()))
        c = ''.join(f"    u64 t{k} = {u[0]}->n < {u[1:]} || i + {k % 2 * 5} > {u[0]}->n - {u[1:]} ? {k} : load({u[0]}, i + {k % 2 * 5});\n" for k, u in enumerate(use.split()))
        count = len(use.split())
        words = [f't{k}' for k in range(count)]
        fire_sum, c_sum = 'x', 'x'
        for t in words + words[::-1] * (name == 'pressure'):  # all are read behind the last test
            fire_sum, c_sum = f'Bit.add(Bit.mul({fire_sum}, 31), {t})', f'({c_sum} * 31 + {t})'
        slices = 'b, a, m' if name == 'moves' else 'a, b, m'
        res[f'bound_{name}'] = (f'''{FAR}
partial def go(a: Bytes, b: Bytes, m: MutBytes, i: u64, n: u64, x: u64) : u64 :=
  if n = 0 then Bit.xor(x, i) else
{lets}  if Bit.and(t0, 3) = 1 then go(a, b, m, Bit.add(i, 2), n - 1, far(x, t3, i)) else
  go({slices}, Bit.add(i, 5), n - 1, {fire_sum})
{MAIN}go(a, b, m, Bit.and(p, 31), n, q)''', f'''
  u64 i = p & 31, x = q;
  for (; n; n--) {{
{c}    if ((t0 & 3) == 1) {{ x = far(x, t3, i); i += 2; continue; }}
    x = {c_sum}; i += 5; {"const Slice *s = a; a = b; b = s;" * (name == "moves")}
  }}
  return x ^ i;''')
    return res


# name -> (Fire, statements of the C function, which returns a word)
PROGRAMS = {
    # d4 holds the constant 2.0 of both comparisons while the mask runs.
    'mask_parked': (f'''
partial def go(b: Bytes, i: u64, x: u64, y: u64, acc: u64) : u64 :=
  if byteLen(b) < 64 || i > byteLen(b) - 64 then Bit.add(acc, x) else
  let s := if Float.cmp(x, {TWO}) = 2 then 1 else 0;
  let w := byteEqMask(b, i, 97);
  let c := if Float.cmp(y, {TWO}) = 2 then 16 else 0;
  go(b, i + 1, x, y, Bit.add(Bit.mul(acc, 3), Bit.add(Bit.xor(w, s), c)))
{MAIN}go(b, 0, f, g, 0)''', '''
  u64 acc = 0;
  for (u64 i = 0; b->n >= 64 && i <= b->n - 64; i++) acc = acc * 3 + ((mask(b, i, 0, 97) ^ (D(f) > 2)) + (D(g) > 2 ? 16 : 0));
  return acc + f;'''),
    # d0 holds x * 0.5 while the index of the second operand is computed.
    'mask_in_float_index': (f'''
partial def go(b: Bytes, i: u64, x: u64, acc: u64) : u64 :=
  if byteLen(b) < 128 || i > byteLen(b) - 128 then Bit.add(acc, x) else
  let y := Float.add(Float.mul(x, {HALF}), byteGet64(b, Bit.and(ctz(byteEqMask(b, i, 64)), 56)));
  go(b, i + 1, y, Bit.add(Bit.mul(acc, 3), y))
{MAIN}go(b, 0, f, 0)''', '''
  u64 acc = 0, x = f;
  for (u64 i = 0; b->n >= 128 && i <= b->n - 128; i++) { x = U(D(x) * 0.5 + D(load(b, ctz(mask(b, i, 0, 64)) & 56))); acc = acc * 3 + x; }
  return acc + x;'''),
    # Float.cmp in the index of a load uses the registers of the first operand.
    'compare_in_float_index': (f'''
partial def go(b: Bytes, i: u64, x: u64, y: u64) : u64 :=
  if i >= 64 || byteLen(b) < 72 then x else
  go(b, i + 1, Float.sub(Float.fromI64(i), byteGet64(b, Bit.and(Bit.shl(Float.cmp(x, y), 3), 56))), Float.add(y, {ONE}))
{MAIN}go(b, 0, f, g)''', '''
  if (b->n >= 72) for (u64 i = 0; i < 64; i++) { f = U((double)i - D(load(b, 8 * (D(f) > D(g) ? 2 : D(f) == D(g))))); g = U(D(g) + 1); }
  return f;'''),
    # The slice pointer and the mask of the index both want x11.
    'mask_in_compared_load': (f'''
partial def go(a: Bytes, n: u64, z: u64, m: MutBytes, x: u64, b: Bytes) : u64 :=
  if {DONE} then x else
  let k := Bit.and(byteEqMask(b, byteLen(b) - 64, x), 7);
  if Float.cmp(byteGet64(b, Bit.add(k, Bit.and(byteEqMask(b, byteLen(b) - 64, n), 15))), {HALF}) != 0
  then go(a, n - 1, {ONE}, m, Bit.add(x, 1), b) else Bit.add(x, 1000)
{MAIN}go(a, n, {ONE}, m, 90, b)''', '''
  u64 x = 90;
  for (; n && b->n >= 64; n--, x++)
    if (D(load(b, (mask(b, b->n - 64, 0, x) & 7) + (mask(b, b->n - 64, 0, n) & 15))) < 0.5) return x + 1000;
  return x;'''),
    'nested_sub': (f'''
partial def go(b: Bytes, i: u64, x: u64, p: u64, q: u64, s: u64, t: u64) : u64 :=
  if i >= byteLen(b) then x else
  let y := Float.sub(Float.fromI64(p), Float.sub(Float.fromI64(q), Float.sub(Float.fromI64(s), Float.sub(Float.fromI64(t), Float.sub(Float.fromI64(i), Float.fromI64(p))))));
  go(b, i + 1, Float.add(x, y), p, q, s, t)
{MAIN}go(b, 0, 0, 5, 7, 11, 100)''', '''
  double x = 0;
  for (u64 i = 0; i < b->n; i++) x += 5 - (7.0 - (11 - (100 - ((double)i - 5))));
  return U(x);'''),
    'multiply_sub': (f'''
partial def go(b: Bytes, i: u64, x: u64, y: u64) : u64 :=
  if i >= byteLen(b) then Bit.xor(x, y) else
  let t := Float.floor(Float.mul(y, {HALF}));
  go(b, i + 1, Float.sub(Float.mul(Float.fromI64(Bit.and(i, 63)), {MINUS}), Float.sub(t, Float.mul(t, {TWO}))), Float.add(x, y))
{MAIN}go(b, 0, f, g)''', '''
  double x = D(f), y = D(g);
  for (u64 i = 0; i < b->n; i++) { double t = floor(y * 0.5), z = x + y; x = (double)(i & 63) * -1.0 - (t - t * 2.0); y = z; }
  return U(x) ^ U(y);'''),
    # The result of the inner store is used although the outer one's is not.
    'store_in_value': (f'''
partial def go(m: MutBytes, i: u64, x: u64, y: u64) : u64 :=
  if i >= byteLen(m) || byteLen(m) - i < 64 then x else
  let t := byteSet64(m, i + 43, byteSet(m, i, y));
  go(m, i + 1, x, Bit.add(y, 1))
{MAIN}go(m, 0, p, q)''', '''
  for (u64 i = 0; i < m->n && m->n - i >= 64; i++, q++) { u64 v = m->p[i] = q; memcpy(m->p + i + 43, &v, 8); }
  return p;'''),
    'store_in_index': (f'''
partial def go(m: MutBytes, i: u64, x: u64, y: u64) : u64 :=
  if i >= byteLen(m) || byteLen(m) < 256 then x else
  let t := byteSet(m, byteSet(m, i, y), 170);
  go(m, i + 1, x, Bit.add(y, 1))
{MAIN}go(m, 0, p, q)''', '''
  for (u64 i = 0; i < m->n && m->n >= 256; i++, q++) { m->p[i] = q; m->p[(uint8_t)q] = 170; }
  return p;'''),
    # t moves to an XMM register in the compare; cmov cannot read it there.
    'cmov_arm_moves': (f'''
partial def go(m: MutBytes, n: u64, x: u64, y: u64, b: Bytes, z: u64, f: u64) : u64 :=
  if n = 0 then Bit.xor(z, Bit.mul(y, 3)) else
  if byteLen(b) < 64 then z else
  let t := Bit.mul(n, 5);
  go(m, n - 1, Bit.add(x, 1), Bit.and(y, x), b, (if byteLtMask(b, byteLen(b) - 64, x) != 0 then t else 1), f)
{MAIN}go(m, Bit.and(n, 255), 60, q, b, 1, f)''', '''
  u64 x = 60, z = 1;
  for (n &= 255; n; n--, x++) { if (b->n < 64) return z; z = mask(b, b->n - 64, 1, x) ? n * 5 : 1; q &= x; }
  return z ^ q * 3;'''),
    # The lets of the loop test are computed again at the bottom.
    'header_let_moves': (f'''
partial def go(b: Bytes, m: MutBytes, i: u64, n: u64, x: u64, y: u64, z: u64, w: u64) : u64 :=
  let s := Bit.add(z, 1);
  let t := ctz(z);
  if (n = 0 || byteLen(b) < 1) || t > 4096 then Bit.xor(Bit.xor(x, y), Bit.xor(w, z)) else
  if byteLen(m) < 2 then t else
  let u := byteSet(m, 1, s);
  go(b, m, Bit.add(i, 1), n - 1, w, Bit.add(x, t), Bit.add(byteLen(m), i), y)
{MAIN}go(b, m, 0, Bit.and(n, 255), p, q, 1, 1)''', '''
  u64 x = p, y = q, z = 1, w = 1;
  for (u64 i = 0, k = n & 255; k && b->n; k--, i++) {
    u64 t = ctz(z), v = x;
    if (m->n < 2) return t;
    m->p[1] = z + 1; x = w; w = y; y = v + t; z = m->n + i;
  }
  return x ^ y ^ w ^ z;'''),
    # The mask of the repeated test needs a register, so a let of the header moves.
    'header_let_spills': (f'''
partial def go(b: Bytes, i: u64, n: u64, x: u64, y: u64, z: u64) : u64 :=
  if byteLen(b) < 80 then i else
  let t := ctz(y);
  let s := Bit.add(z, 1);
  if Bit.and(byteLtMask(b, 0, z), y) < Bit.add(i, i) then Bit.xor(Bit.xor(Bit.xor(Bit.xor(x, y), z), t), s) else
  if n = 0 then t else
  go(b, Bit.add(i, 1), n - 1, s, t, t)
{MAIN}go(b, 0, Bit.and(n, 255), p, q, 1)''', '''
  u64 x = p, y = q, z = 1;
  for (u64 i = 0, k = n & 255; b->n >= 80; k--, i++) {
    u64 t = ctz(y), s = z + 1;
    if ((mask(b, 0, 1, z) & y) < i + i) return x ^ y ^ z ^ t ^ s;
    if (!k) return t;
    x = s; y = z = t;
  }
  return 0;'''),
    # t shares the register that keeps byteLen(b) for the whole loop.
    'let_in_pinned_register': (f'''
partial def go(b: Bytes, i: u64, x: u64, y: u64, z: u64, w: u64) : u64 :=
  if i > byteLen(b) || byteLen(b) < 65 then Bit.xor(Bit.xor(x, Bit.mul(y, 3)), Bit.xor(Bit.mul(z, 5), w)) else
  let t := 98;
  go(b, i + 1, byteLen(b), i, Bit.add(x, z), Bit.xor(w, byteLtMask(b, 1, t)))
{MAIN}go(b, 0, p, q, 1, 1)''', '''
  u64 z = 1, w = 1;
  if (b->n >= 65) for (u64 i = 0; i <= b->n; i++) { z += p; p = b->n; q = i; w ^= mask(b, 1, 1, 98); }
  return p ^ q * 3 ^ z * 5 ^ w;'''),
    # A condition that runs out of registers half way and is compiled again.
    'condition_twice': (f'''
partial def go(a: Bytes, b: Bytes, m: MutBytes, i: u64, n: u64, x: u64, y: u64) : u64 :=
  if n = 0 || byteLen(a) < 80 || i > byteLen(a) - 80 || byteLen(b) < 80 || i > byteLen(b) - 80 || byteLen(m) < 80 || i > byteLen(m) - 80 then Bit.xor(x, Bit.mul(y, 3)) else
  let s := Bit.add(Bit.and(y, i), Bit.and(n, x));
  let t := byteLen(b);
  let u := Bit.add(byteLtMask(m, i, n), byteLtMask(m, i, x));
  if byteEqMask(a, Bit.and(byteLtMask(m, i, byteEqMask(m, i, u)), 15), Bit.sub(byteLtMask(a, Bit.and(t, 15), n), byteLtMask(m, i, s))) != Bit.add(u, u) then byteLtMask(b, 1, byteLtMask(m, i, y)) else go(a, b, m, i, n - 1, Bit.and(s, u), Bit.and(u, i))
{MAIN}go(a, b, m, 0, n, p, q)''', '''
  for (; n && a->n >= 80 && b->n >= 80 && m->n >= 80; n--) {
    u64 s = n & p, u = mask(m, 0, 1, n) + mask(m, 0, 1, p);
    if (mask(a, mask(m, 0, 1, mask(m, 0, 0, u)) & 15, 0, mask(a, b->n & 15, 1, n) - mask(m, 0, 1, s)) != u + u) return mask(b, 1, 1, mask(m, 0, 1, q));
    p = s & u; q = 0;
  }
  return p ^ q * 3;'''),
    # An unused let is another name for a Float that is still needed.
    'unused_alias': (f'''
partial def go(i: u64, x: u64) : u64 :=
  if i > 9 then x else
  let s := Float.mul(x, {HALF});
  let t := s;
  go(i + 1, Float.add({ONE}, s))
{MAIN}go(0, f)''', '''
  for (int i = 0; i < 10; i++) f = U(1 + D(f) * 0.5);
  return f;'''),
    'alias_in_arm': (f'''
partial def go(b: Bytes, i: u64, x: u64, y: u64) : u64 :=
  if i > 9 || byteLen(b) < 64 then Bit.xor(x, Bit.mul(y, 3)) else
  let s := Float.mul(x, {HALF});
  let v := if Bit.and(i, 1) = 0 then (let t := s; Float.add(y, {ONE})) else x;
  go(b, i + 1, Float.add(s, v), v)
{MAIN}go(b, 0, f, g)''', '''
  for (int i = 0; i < 10 && b->n >= 64; i++) { u64 v = i & 1 ? f : U(D(g) + 1); f = U(D(f) * 0.5 + D(v)); g = v; }
  return f ^ g * 3;'''),
    # t is the only use of s, so s is dead while its register is still needed.
    'used_alias': (f'''
partial def go(x: u64, y: u64, n: u64) : u64 :=
  if n = 0 then Bit.xor(x, Bit.mul(y, 3)) else
  let s := Float.fromI64(n);
  let t := s;
  go(Float.add(x, y), t, n - 1)
{MAIN}go(f, g, Bit.and(n, 255))''', '''
  for (n &= 255; n; n--) { f = U(D(f) + D(g)); g = U(n); }
  return f ^ g * 3;'''),
    # Float.cmp builds its result in rax, where the first argument waits.
    'compare_as_argument': (f'''
partial def go(x: u64, n: u64, y: u64) : u64 :=
  if n = 0 then Bit.xor(x, Bit.mul(y, 3)) else go(y, n - 1, Float.cmp(x, {ONE}))
{MAIN}go(f, Bit.and(n, 255), g)''', '''
  for (n &= 255; n; n--) { u64 x = f; f = g; g = D(x) != D(x) ? 3 : D(x) > 1 ? 2 : D(x) == 1; }
  return f ^ g * 3;'''),
    # The overflow test at the end of a loop: other arguments, lets before the
    # test, a guard before the loop, and the same loop inside another one.
    'wrap_count': (f'''
partial def go(b: Bytes, j: u64, p: u64, x: u64) : u64 :=
  if j >= byteLen(b) then x else
  let n := Bit.add(j, p);
  if n < j then 0 else go(b, n, p, Bit.add(x, 3))
{MAIN}go(b, 3, Bit.or(p, 1), 7)''', '''
  u64 x = 7;
  for (u64 j = 3; j < b->n; j += p | 1, x += 3) if (j + (p | 1) < j) return 0;
  return x;'''),
    'wrap_let': (f'''
partial def go(b: Bytes, j: u64, p: u64, x: u64) : u64 :=
  let k := Bit.xor(j, 5);
  if k >= 99 then Bit.add(x, k) else
  let n := Bit.add(j, p);
  if n < j then 0 else go(b, n, p, x)
{MAIN}go(b, 3, Bit.or(p, 1), 7)''', '''
  for (u64 j = 3;; j += p | 1) { if ((j ^ 5) >= 99) return 7 + (j ^ 5); if (j + (p | 1) < j) return 0; }'''),
    'wrap_swap': (f'''
partial def go(b: Bytes, j: u64, p: u64, q: u64) : u64 :=
  if j >= byteLen(b) then Bit.xor(p, Bit.mul(q, 3)) else
  let n := Bit.add(j, p);
  if n < j then 0 else go(b, n, q, p)
{MAIN}go(b, 0, 2, 7)''', '''
  u64 s = 2, t = 7, u;
  for (u64 j = 0; j < b->n; u = s, s = t, t = u) j += s;
  return s ^ t * 3;'''),
    'wrap_guard': (f'''
partial def go(b: Bytes, j: u64, p: u64, q: u64) : u64 :=
  if q = 0 then 5 else
  if j >= byteLen(b) then q else
  let n := Bit.add(j, p);
  if n < j then 0 else go(b, n, p, q)
{MAIN}go(b, 0, Bit.or(p, 1), Bit.and(q, 3))''', '''
  return q & 3 ? q & 3 : 5;'''),
    'wrap_changed': (f'''
partial def go(b: Bytes, j: u64, p: u64, q: u64) : u64 :=
  if j >= byteLen(b) then j else
  let n := Bit.add(j, p);
  if n < j then 0 else go(b, Bit.xor(n, 4), p, q)
{MAIN}go(b, 0, 9, 7)''', '''
  u64 j = 0;
  while (j < b->n) j = j + 9 ^ 4;
  return j;'''),
    'wrap_inside': (f'''
partial def mark(b: Bytes, j: u64, p: u64) : u64 :=
  if j >= byteLen(b) then j else
  let n := Bit.add(j, p);
  if n < j then 0 else mark(b, n, p)
partial def go(b: Bytes, i: u64, x: u64) : u64 :=
  if i >= 20 then x else
  let y := mark(b, i, 7);
  go(b, i + 1, Bit.add(Bit.mul(x, 31), y))
{MAIN}go(b, 0, 7)''', '''
  u64 x = 7;
  for (u64 i = 0; i < 20; i++) { u64 j = i; while (j < b->n) j += 7; x = x * 31 + j; }
  return x;'''),
    'wrap_store': (f'''
partial def go(m: MutBytes, j: u64, p: u64) : u64 :=
  if j >= byteLen(m) then 1 else
  let w := byteSet(m, j, 7);
  let n := Bit.add(j, p);
  if n < j then 0 else go(m, n, p)
{MAIN}go(m, 0, 3)''', '''
  for (u64 j = 0; j < m->n; j += 3) m->p[j] = 7;
  return 1;'''),
    # x changes, so 3 * x is not a constant of the loop.
    'literal_first': (f'''
partial def go(x: u64, s: u64, y: u64) : u64 :=
  let z := Bit.mul(3, x);
  if s = 0 then go(5, y, y) else
  if s = 7 then z else go(1, 7, 1)
{MAIN}go(1, 0, 7)''', '''
  return 15;'''),
    # One side of a comparison writes the byte that the other side reads.
    'compare_order': (f'''
partial def go(m: MutBytes, i: u64, p: u64, acc: u64) : u64 :=
  if i >= byteLen(m) then acc else
  let x := Bit.and(Bit.mul(i, p), 255);
  let c := if byteGet(m, i) < byteSet(m, i, x) then 1 else 2;
  let d := if byteSet(m, i, Bit.xor(x, 5)) < byteGet(m, i) then 1 else if byteGet(m, 0) = byteSet(m, 0, x) then 5 else 7;
  go(m, i + 1, p, Bit.add(Bit.mul(acc, 3), Bit.mul(c, d)))
{MAIN}go(m, 0, p, q)''', '''
  u64 acc = q;
  for (u64 i = 0; i < m->n; i++) {
    u64 x = i * p & 255, c = m->p[i] < x ? 1 : 2;
    m->p[i] = x ^ 5;
    u64 d = m->p[0] == x ? 5 : 7;
    m->p[0] = x;
    acc = acc * 3 + c * d;
  }
  return acc;'''),
    # The helper is copied into the loop and writes the byte that its second argument is read from.
    # The scan for zero bits skips whole bytes: j stops at n + 1, and s is computed from the last j and c.
    'bit_scan': (f'''
partial def go(b: Bytes, j: u64, n: u64, c: u64) : u64 :=
  let s := Bit.xor(Bit.mul(c, 1000), j);
  if j > n then s else
  let k := Bit.shr(j, 3);
  let t := if k >= byteLen(b) then 1 else Bit.and(Bit.shr(byteGet(b, k), Bit.and(j, 7)), 1);
  if t = 0 then go(b, Bit.add(j, 1), n, Bit.add(c, 1)) else go(b, Bit.add(j, 1), n, c)
{MAIN}go(b, 0, Bit.mul(n, 9), 0)''', '''
  u64 c = 0, j = 0;
  for (; j <= n * 9; j++) c += j / 8 < b->n && !(b->p[j / 8] >> j % 8 & 1);
  return c * 1000 ^ j;'''),
    'bit_scan_end': (f'''
partial def go(b: Bytes, j: u64, n: u64, c: u64) : u64 :=
  if j > n then Bit.xor(Bit.mul(c, 1000), j) else
  let k := Bit.shr(j, 3);
  let t := if k >= byteLen(b) then 1 else Bit.and(Bit.shr(byteGet(b, k), Bit.and(j, 7)), 1);
  if t = 0 then go(b, Bit.add(j, 1), n, Bit.add(c, 1)) else go(b, Bit.add(j, 1), n, c)
{MAIN}go(b, p, Bit.mul(n, 9), 0)''', '''
  u64 c = 0, j = p;
  for (; j <= n * 9; j++) c += j / 8 < b->n && !(b->p[j / 8] >> j % 8 & 1);
  return c * 1000 ^ j;'''),
    # A second update needs all the original iterations, even when the count itself is a popcount.
    'bit_scan_xor': (f'''
partial def go(b: Bytes, j: u64, n: u64, c: u64, x: u64) : u64 :=
  if j > n then Bit.xor(Bit.mul(c, 1000), x) else
  let k := Bit.shr(j, 3);
  let t := if k >= byteLen(b) then 1 else Bit.and(Bit.shr(byteGet(b, k), Bit.and(j, 7)), 1);
  if t = 0 then go(b, Bit.add(j, 1), n, Bit.add(c, 1), Bit.xor(x, Bit.add(Bit.shl(j, 1), 1)))
  else go(b, Bit.add(j, 1), n, c, x)
{MAIN}go(b, 0, Bit.mul(n, 9), 0, q)''', '''
  u64 c = 0, x = q;
  for (u64 j = 0; j <= n * 9; j++) {
    if (j / 8 < b->n && !(b->p[j / 8] >> j % 8 & 1)) { ++c; x ^= 2 * j + 1; }
  }
  return c * 1000 ^ x;'''),
    # An increment can extend the interval or wrap the bound. Start near wrap
    # only when the first two bits are zero, so the ordinary loop ends at j = 2.
    'bit_scan_moving': (f'''
partial def go(b: Bytes, j: u64, c: u64) : u64 :=
  if j > c then Bit.xor(Bit.mul(c, 1000), j) else
  let k := Bit.shr(j, 3);
  let t := if k >= byteLen(b) then 1 else Bit.and(Bit.shr(byteGet(b, k), Bit.and(j, 7)), 1);
  if t = 0 then go(b, Bit.add(j, 1), Bit.add(c, 1)) else go(b, Bit.add(j, 1), c)
{MAIN}
  let start := if byteLen(b) > 0 && Bit.and(byteGet(b, 0), 3) = 0 then Bit.sub(0, 2) else n;
  go(b, 0, start)''', '''
  u64 c = b->n && !(b->p[0] & 3) ? ~(u64)1 : n, j = 0;
  for (; j <= c; j++) c += j / 8 < b->n && !(b->p[j / 8] >> j % 8 & 1);
  return c * 1000 ^ j;'''),
    # The guard before the scan is tested in every round.
    'bit_scan_guard': (f'''
partial def go(b: Bytes, j: u64, n: u64, c: u64) : u64 :=
  if c > 3 then Bit.add(j, 1000) else
  if j > n then c else
  let k := Bit.shr(j, 3);
  let t := if k >= byteLen(b) then 1 else Bit.and(Bit.shr(byteGet(b, k), Bit.and(j, 7)), 1);
  if t = 0 then go(b, Bit.add(j, 1), n, Bit.add(c, 1)) else go(b, Bit.add(j, 1), n, c)
{MAIN}go(b, 0, Bit.mul(n, 9), 0)''', '''
  u64 c = 0, j = 0;
  for (; c <= 3 && j <= n * 9; j++) c += j / 8 < b->n && !(b->p[j / 8] >> j % 8 & 1);
  return c > 3 ? j + 1000 : c;'''),
    # t is computed from the x of the last round, after a loop that handles two or four words at a time.
    'axpy_header_let': (f'''
partial def go(m: MutBytes, a: Bytes, x: u64, y: u64, j: u64, n: u64, s: u64) : u64
  requires byteLen(m) >= 160 && byteLen(a) >= 160
:=
  let t := Bit.xor(x, j);
  if j >= n then t else
  if x > 152 || y > 152 then t else
  let w := byteSet64(m, x, Float.add(byteGet64(m, x), Float.mul(s, byteGet64(a, y))));
  go(m, a, Bit.add(x, 8), Bit.add(y, 8), Bit.add(j, 1), n, s)
{MAIN}if byteLen(m) < 160 || byteLen(a) < 160 then 1 else go(m, a, 0, 0, 0, n, {TWO})''', '''
  if (m->n < 160 || a->n < 160) return 1;
  u64 j = 0;
  for (; j < n && j < 20; j++) { u64 v = U(D(load(m, j * 8)) + 2 * D(load(a, j * 8))); memcpy(m->p + j * 8, &v, 8); }
  return j * 8 ^ j;'''),
    # The scan is only for a j that grows by one and tests bit j of byte j / 8 below byteLen(b).
    'bit_scan_step': bits(step='2'),
    'bit_scan_shift': bits(shift='c'),
    'bit_scan_index': bits(index='k / 2'),
    'bit_scan_limit': bits(limit='k >= byteLen(b) || c > 5'),
    'bit_scan_bound': bits(limit='j >= byteLen(b)'),
    # k has no register when it is only the index of a byteSet that becomes a BTS. These need it.
    'bit_byte': (f'''
partial def go(b: Bytes, j: u64, n: u64, c: u64) : u64 :=
  if j >= n || Bit.shr(j, 3) >= byteLen(b) then c else
  let k := Bit.shr(j, 3);
  go(b, Bit.add(j, 1), n, Bit.add(Bit.mul(c, 31), byteGet(b, k)))
{MAIN}go(b, 0, n, 1)''', '''
  u64 c = 1;
  for (u64 j = 0; j < n && j / 8 < b->n; j++) c = c * 31 + b->p[j / 8];
  return c;'''),
    'bit_store_byte': (f'''
partial def go(m: MutBytes, j: u64, n: u64, c: u64) : u64 :=
  if j >= n || Bit.shr(j, 3) >= byteLen(m) then c else
  let k := Bit.shr(j, 3);
  let w := byteSet(m, k, Bit.and(c, 255));
  go(m, Bit.add(j, 1), n, Bit.add(Bit.mul(c, 31), j))
{MAIN}go(m, 0, n, 1)''', '''
  u64 c = 1;
  for (u64 j = 0; j < n && j / 8 < m->n; j++) { m->p[j / 8] = c; c = c * 31 + j; }
  return c;'''),
    'bit_set_from': (f'''
partial def go(m: MutBytes, j: u64, n: u64, c: u64) : u64 :=
  if j >= n || Bit.shr(j, 3) >= byteLen(m) then c else
  let w := byteSet(m, Bit.shr(j, 3), Bit.or(byteGet(m, 0), Bit.shl(1, Bit.and(j, 7))));
  go(m, Bit.add(j, 3), n, Bit.add(Bit.mul(c, 31), j))
{MAIN}go(m, 0, n, 1)''', '''
  u64 c = 1;
  for (u64 j = 0; j < n && j / 8 < m->n; j += 3) { m->p[j / 8] = m->p[0] | 1 << j % 8; c = c * 31 + j; }
  return c;'''),
    # v has moved to an XMM register when each operation uses it.
    'moved_mod': crowded('v % 4294967296', 'v & 0xffffffff', v=('Bit.shr(x, 7)', 'x >> 7')),
    'moved_mod_sum': crowded('(v + v) % 4294967296', '2 * v & 0xffffffff'),
    'moved_mod_next': crowded('(v + 1) % w', '(v + 1) % w'),
    'moved_mod_once': crowded('(v + 60) % w', '(v + 60) % w'),
    'moved_wrap': crowded('Bit.add(x, v)', 'x + v', test='if z < v then 0 else'),
    # far and turn overwrite x16, x17, d0..d5 and d16: they are loops with parked products and Float values.
    # The arguments go to x0..x2 in an order in which x2 and x0 change places.
    'call_swaps': (f'''{FAR}
partial def go(n: u64, x: u64, y: u64, acc: u64) : u64 :=
  if n = 0 then Bit.xor(acc, Bit.xor(x, y)) else
  let v := if Bit.and(y, 1) = 1 then far(y, x, n) else Bit.add(x, 5);
  go(n - 1, y, Bit.add(v, x), Bit.add(Bit.mul(acc, 3), v))
{MAIN}go(n, p, q, 1)''', '''
  u64 acc = 1, x = p, y = q;
  for (; n; n--) { u64 v = y & 1 ? far(y, x, n) : x + 5, w = v + x; x = y; y = w; acc = acc * 3 + v; }
  return acc ^ x ^ y;'''),
    # The call is the first, the middle and the last of several live temporaries.
    'call_between': (f'''{FAR}
partial def go(n: u64, x: u64, y: u64, acc: u64) : u64 :=
  if n = 0 then Bit.xor(acc, Bit.xor(x, y)) else
  let s := Bit.xor(x, n);
  let t := Bit.add(Bit.mul(y, n), 9);
  let u := if t < y then far(s, t, n) else Bit.xor(s, y);
  let v := Bit.add(Bit.xor(s, t), if Bit.and(u, 1) = 0 then far(u, s, x) else t);
  let w := if v < u then Bit.sub(s, v) else far(t, u, v);
  go(n - 1, Bit.add(w, s), Bit.xor(v, t), Bit.add(Bit.mul(acc, 31), Bit.xor(u, w)))
{MAIN}go(n, p, q, 1)''', '''
  u64 acc = 1, x = p, y = q;
  for (; n; n--) {
    u64 s = x ^ n, t = y * n + 9, u = t < y ? far(s, t, n) : s ^ y;
    u64 v = (s ^ t) + (u & 1 ? t : far(u, s, x)), w = v < u ? s - v : far(t, u, v);
    x = w + s; y = v ^ t; acc = acc * 31 + (u ^ w);
  }
  return acc ^ x ^ y;'''),
    # The second operand of && calls, and both comparisons are needed.
    'call_in_condition': (f'''{FAR}
partial def go(n: u64, x: u64, y: u64, acc: u64) : u64 :=
  if n = 0 then Bit.xor(acc, Bit.xor(x, y)) else
  let v := if x < y && (if Bit.and(x, 1) = 1 then far(x, y, n) else acc) > y then 3 else 5;
  let w := if x > 99 || Bit.add(v, if y > x then far(y, v, x) else n) < acc then Bit.add(x, v) else y;
  go(n - 1, Bit.xor(y, v), w, Bit.add(Bit.mul(acc, 3), Bit.add(v, w)))
{MAIN}go(n, p, q, 1)''', '''
  u64 acc = 1, x = p, y = q;
  for (; n; n--) {
    u64 v = x < y && (x & 1 ? far(x, y, n) : acc) > y ? 3 : 5, w = x > 99 || v + (y > x ? far(y, v, x) : n) < acc ? x + v : y;
    x = y ^ v; y = w; acc = acc * 3 + v + w;
  }
  return acc ^ x ^ y;'''),
    # Calls on every round: in the loop's own test, as an index, as a stored word and as its operand.
    'call_every_round': (f'''{FAR}{POKE}
partial def go(m: MutBytes, n: u64, x: u64, y: u64, acc: u64) : u64 :=
  if n != 0 && far(n, x, 3) != y && byteLen(m) >= 64 then
    let a := byteGet64(m, Bit.and(far(x, y, n), 56));
    let u := byteSet64(m, 8, Bit.sub(poke(m, 8, x), byteGet64(m, 8)));
    let w := Bit.sub(byteGet64(m, 16), poke(m, 16, u));
    go(m, n - 1, Bit.xor(y, a), Bit.add(x, w), Bit.add(Bit.mul(acc, 31), Bit.xor(u, w)))
  else Bit.add(far(acc, x, y), n)
{MAIN}go(m, n, p, q, 1)''', '''
  u64 acc = 1, x = p, y = q;
  for (; n && far(n, x, 3) != y && m->n >= 64; n--) {
    u64 a = load(m, far(x, y, n) & 56), u = poke(m, 8, x), w, t; u -= load(m, 8); memcpy(m->p + 8, &u, 8);
    w = load(m, 16); w -= poke(m, 16, u); t = y ^ a; y = x + w; x = t; acc = acc * 31 + (u ^ w);
  }
  return far(acc, x, y) + n;'''),
    # The test that ends the loop calls: every parameter is needed after it, also y, which the last step does not read.
    'call_in_test': (f'''{FAR}
partial def go(n: u64, acc: u64, y: u64, x: u64, w: u64) : u64 :=
  if n = 0 || far(n, x, 7) < 1152921504606846976 then acc else
  let t := far(y, 1, 2);
  go(n - 1, Bit.add(Bit.mul(acc, 5), w), Bit.add(w, 3), Bit.xor(x, w), t)
{MAIN}go(n, 1, q, p, 5)''', '''
  u64 acc = 1, w = 5, x = p, y = q;
  for (; n && far(n, x, 7) >= 1ull << 60; n--) { u64 t = w; acc = acc * 5 + w; x ^= w; w = far(y, 1, 2); y = t + 3; }
  return acc;'''),
    # After the call the index is only read through the let before it.
    'call_behind_let': (f'''{FAR}
partial def go(b: Bytes, n: u64, i: u64, acc: u64) : u64 :=
  let t := Bit.shl(i, 3);
  if n = 0 || byteLen(b) < 8 || t > byteLen(b) - 8 then acc else
  let v := far(n, acc, 5);
  go(b, n - 1, Bit.and(v, 7), Bit.add(acc, Bit.xor(v, byteGet64(b, t))))
{MAIN}go(b, n, Bit.and(p, 7), q)''', '''
  u64 i = p & 7, acc = q;
  for (; n && b->n >= 8 && i * 8 <= b->n - 8; n--) { u64 v = far(n, acc, 5); acc += v ^ load(b, i * 8); i = v & 7; }
  return acc;'''),
    # A million rounds with a call in each: a word that stays on the stack would end it.
    'call_million': (f'''{FAR}
partial def go(n: u64, x: u64, acc: u64) : u64 :=
  if n = 0 then acc else
  let v := if Bit.and(n, 255) = 7 then far(x, n, acc) else Bit.xor(x, acc);
  let w := if Bit.and(n, 1) = 0 then far(v, 1, 987654321) else v;
  go(n - 1, Bit.add(x, w), Bit.xor(acc, v))
{MAIN}go(if n = 1 && q = 0 then 1000000 else n, p, 1)''', '''
  u64 acc = 1, x = p;
  for (n = n == 1 && q == 0 ? 1000000 : n; n; n--) { u64 v = (n & 255) == 7 ? far(x, n, acc) : x ^ acc; x += n & 1 ? v : far(v, 1, 987654321); acc ^= v; }
  return acc;'''),
    # Seven left operands wait in registers while the last right one is called.
    'call_deep': (f'''{FAR}
partial def go(n: u64, x: u64, y: u64, acc: u64) : u64 :=
  if n = 0 then Bit.xor(acc, x) else
  let v := Bit.sub(Bit.xor(x, 1), Bit.mul(Bit.xor(y, 2), Bit.sub(Bit.xor(acc, 4), Bit.mul(Bit.xor(x, 8), Bit.sub(Bit.xor(y, 16), Bit.mul(Bit.xor(acc, 32), Bit.sub(Bit.xor(x, 64), far(x, y, n))))))));
  go(n - 1, y, Bit.add(x, v), Bit.add(Bit.mul(acc, 3), v))
{MAIN}go(n, p, q, 1)''', '''
  u64 acc = 1, x = p, y = q;
  for (; n; n--) {
    u64 v = (x ^ 1) - (y ^ 2) * ((acc ^ 4) - (x ^ 8) * ((y ^ 16) - (acc ^ 32) * ((x ^ 64) - far(x, y, n)))), t = x;
    x = y; y = t + v; acc = acc * 3 + v;
  }
  return acc ^ x;'''),
    # Two computed arguments wait behind four operands while the third argument is called.
    'call_staged': (f'''{FAR}
partial def go(n: u64, x: u64, y: u64) : u64 :=
  if n = 0 then Bit.xor(y, x) else
  go(n - 1, y, Bit.sub(Bit.xor(x, 1), Bit.mul(Bit.xor(y, 2), Bit.sub(Bit.xor(n, 4), Bit.mul(Bit.xor(x, 8), far(Bit.add(x, 9), Bit.add(y, 5), far(x, y, n)))))))
{MAIN}go(n, p, q)''', '''
  u64 x = p, y = q;
  for (; n; n--) { u64 v = (x ^ 1) - (y ^ 2) * ((n ^ 4) - (x ^ 8) * far(x + 9, y + 5, far(x, y, n))); x = y; y = v; }
  return y ^ x;'''),
    # No loop: two calls of itself, arms and lets with calls, the last value a call. The operands of sub are in order.
    'value_calls': (f'''{FAR}{POKE}
partial def tree(m: MutBytes, n: u64, x: u64) : u64 :=
  if n < 2 then Bit.add(x, n) else
  let i := Bit.shl(Bit.and(x, 7), 3);
  if byteLen(m) < 64 then Bit.xor(tree(m, n - 1, Bit.xor(x, 5)), Bit.mul(tree(m, n - 2, Bit.add(x, n)), 3))
  else Bit.sub(Bit.add(poke(m, i, x), tree(m, n - 2, Bit.xor(x, 5))), Bit.mul(tree(m, n - 1, Bit.add(i, n)), 3))
partial def pick(m: MutBytes, a: u64, b: u64, c: u64, d: u64, e: u64) : u64 :=
  let v := if a < b then far(b, a, c) else Bit.sub(far(a, b, d), far(b, a, e));
  let w := if Bit.and(v, 1) = 0 && far(v, c, 1) > e then tree(m, Bit.and(c, 7), v) else Bit.xor(d, v);
  far(Bit.add(w, a), Bit.xor(v, b), Bit.add(Bit.mul(d, 3), Bit.mul(e, 5)))
{MAIN}Bit.add(pick(m, p, q, n, 7, Bit.xor(p, q)), Bit.mul(tree(m, Bit.and(n, 15), q), 3))''', '''
  u64 e = p ^ q, v = p < q ? far(q, p, n) : far(p, q, 7) - far(q, p, e);
  u64 w = !(v & 1) && far(v, n, 1) > e ? tree(m, n & 7, v) : 7 ^ v, r = far(w + p, v ^ q, 21 + e * 5);
  return r + tree(m, n & 15, q) * 3;'''),
    # Thirteen words are needed behind the call.
    'call_many': (f'''{FAR}
partial def go(n: u64, x: u64, y: u64, z: u64, w: u64, acc: u64) : u64 :=
  if n = 0 then Bit.xor(acc, Bit.xor(Bit.add(x, y), Bit.add(z, w))) else
  let a := Bit.xor(x, n);
  let b := Bit.add(y, z);
  let c := Bit.xor(z, w);
  let d := Bit.sub(w, x);
  let e := Bit.xor(a, b);
  let f := Bit.add(b, c);
  let v := if Bit.and(e, 3) != 0 then far(w, a, n) else x;
  go(n - 1, Bit.add(a, v), Bit.xor(b, x), Bit.add(c, y), Bit.xor(d, z), Bit.add(Bit.mul(acc, 31), Bit.xor(Bit.add(e, f), Bit.xor(v, w))))
{MAIN}go(n, p, q, 7, 11, 1)''', '''
  u64 acc = 1, x = p, y = q, z = 7, w = 11;
  for (; n; n--) {
    u64 a = x ^ n, b = y + z, c = z ^ w, d = w - x, e = a ^ b, f = b + c, v = e & 3 ? far(w, a, n) : x;
    acc = acc * 31 + (e + f ^ v ^ w); w = d ^ z; z = c + y; y = b ^ x; x = a + v;
  }
  return acc ^ x + y ^ z + w;'''),
    # x * 2147483647 is computed once, before the `if`, and used behind it.
    'call_keeps_product': (f'''{FAR}
partial def go(n: u64, x: u64, y: u64, acc: u64) : u64 :=
  if n = 0 then Bit.xor(acc, x) else
  let s := Bit.xor(Bit.mul(x, 2147483647), Bit.mul(y, 4095));
  let v := if Bit.and(s, 3) != 1 then far(x, s, n) else y;
  let t := Bit.add(Bit.mul(x, 2147483647), Bit.mul(y, 4095));
  go(n - 1, Bit.add(v, t), Bit.xor(y, v), Bit.add(Bit.mul(acc, 31), t))
{MAIN}go(n, p, q, 1)''', '''
  u64 acc = 1, x = p, y = q;
  for (; n; n--) {
    u64 s = x * 2147483647 ^ y * 4095, v = (s & 3) != 1 ? far(x, s, n) : y, t = x * 2147483647 + y * 4095;
    x = v + t; y ^= v; acc = acc * 31 + t;
  }
  return acc ^ x;'''),
    # d0 and d1 hold x and 0.5 while the index of the second operand is computed.
    'call_in_float_index': (f'''{TURN}
partial def go(b: Bytes, n: u64, x: u64, acc: u64) : u64 :=
  if n = 0 || byteLen(b) < 64 then Bit.add(acc, x) else
  let y := Float.add(Float.mul(x, {HALF}), byteGet64(b, Bit.and(if Bit.and(n, 1) = 1 then turn(3, n, x) else n, 56)));
  go(b, n - 1, Bit.or(Bit.and(y, 4503599627370495), {ONE}), Bit.add(Bit.mul(acc, 3), y))
{MAIN}go(b, n, f, 0)''', '''
  u64 acc = 0, x = f;
  for (; n && b->n >= 64; n--) { u64 y = U(D(x) * 0.5 + D(load(b, (n & 1 ? turn(3, n, x) : n) & 56))); acc = acc * 3 + y; x = y & 4503599627370495 | U(1); }
  return acc + x;'''),
    # d4 holds the constant 2.0 of both comparisons.
    'call_keeps_constant': (f'''{TURN}
partial def go(n: u64, x: u64, y: u64, acc: u64) : u64 :=
  if n = 0 then Bit.xor(acc, y) else
  let c := if Float.cmp(x, {TWO}) = 2 then turn(3, x, y) else y;
  let d := if Float.cmp(y, {TWO}) = 2 then 16 else 1;
  go(n - 1, y, Float.mul(x, {HALF}), Bit.add(Bit.mul(acc, 3), Bit.xor(c, d)))
{MAIN}go(n, f, g, 0)''', '''
  u64 acc = 0, x = f, y = g;
  for (; n; n--) { u64 c = D(x) > 2 ? turn(3, x, y) : y, d = D(y) > 2 ? 16 : 1, z = U(D(x) * 0.5); x = y; y = z; acc = acc * 3 + (c ^ d); }
  return acc ^ y;'''),
    # y is only used by Float operations, so it could live in a d register.
    'call_keeps_float': (f'''{TURN}
partial def go(n: u64, x: u64, k: u64, acc: u64) : u64 :=
  if n = 0 then Bit.xor(acc, x) else
  let y := Float.mul(x, {HALF});
  let z := if Bit.and(n, 1) = 1 then turn(3, n, k) else k;
  go(n - 1, Float.add(y, y), Bit.add(z, 1), Bit.add(Bit.mul(acc, 3), Bit.xor(Float.add(y, {ONE}), z)))
{MAIN}go(n, f, p, 0)''', '''
  u64 acc = 0, x = f, k = p;
  for (; n; n--) { u64 y = U(D(x) * 0.5), z = n & 1 ? turn(3, n, k) : k; x = U(D(y) + D(y)); k = z + 1; acc = acc * 3 + (U(D(y) + 1) ^ z); }
  return acc ^ x;'''),
    # Pointers and lengths of the slices are in registers too, and the callee changes one of them.
    'call_and_slices': (f'''{FAR}{POKE}
partial def go(b: Bytes, m: MutBytes, n: u64, i: u64, acc: u64) : u64 :=
  if byteLen(b) < 8 || i > byteLen(b) - 8 || byteLen(m) < 16 || i > byteLen(m) - 16 || n = 0 then Bit.xor(acc, i) else
  let x := byteGet64(b, i);
  let y := byteGet64(m, i + 8);
  let v := if Bit.and(x, 1) = 1 then poke(m, i, y) else far(x, y, i);
  let z := byteSet64(m, i + 8, Bit.add(byteGet64(m, i), v));
  let w := byteGet64(b, i);
  go(b, m, n - 1, i + 3, Bit.add(Bit.mul(acc, 31), Bit.xor(w, byteGet64(m, i + 8))))
{MAIN}go(b, m, n, 0, 1)''', '''
  u64 acc = 1, i = 0;
  for (; b->n >= 8 && i <= b->n - 8 && m->n >= 16 && i <= m->n - 16 && n; n--, i += 3) {
    u64 x = load(b, i), y = load(m, i + 8), v;
    if (x & 1) { v = y * 2147483647; memcpy(m->p + i, &v, 8); v ^= 77; } else v = far(x, y, i);
    v += load(m, i); memcpy(m->p + i + 8, &v, 8); acc = acc * 31 + (x ^ v);
  }
  return acc ^ i;'''),
    # The arguments are calls, literals and lets, and the callee gets one of them twice.
    'call_nested': (f'''{FAR}
partial def go(n: u64, x: u64, y: u64, acc: u64) : u64 :=
  if n = 0 then Bit.xor(acc, Bit.xor(x, y)) else
  let s := Bit.xor(x, n);
  let v := if Bit.and(s, 1) = 0 then far(far(y, s, 7), far(x, far(s, n, y), y), s) else far(3, s, far(s, 5, s));
  go(n - 1, Bit.add(y, s), Bit.xor(v, x), Bit.add(Bit.mul(acc, 31), Bit.xor(v, s)))
{MAIN}go(n, p, q, 1)''', '''
  u64 acc = 1, x = p, y = q;
  for (; n; n--) { u64 s = x ^ n, v = s & 1 ? far(3, s, far(s, 5, s)) : far(far(y, s, 7), far(x, far(s, n, y), y), s), w = v ^ x; x = y + s; y = w; acc = acc * 31 + (v ^ s); }
  return acc ^ x ^ y;'''),
    # Only t, u and k are read after the calls, but the accesses scale i, h and j themselves.
    'call_scaled_let': (f'''{FAR}
partial def go(b: Bytes, m: MutBytes, n: u64, j: u64, x: u64, acc: u64) : u64 :=
  if n = 0 || byteLen(b) < 72 || byteLen(m) < 72 then Bit.xor(acc, x) else
  let i := Bit.and(x, 7);
  let t := Bit.mul(i, 8);
  let h := Bit.and(Bit.add(x, n), 7);
  let u := Bit.shl(h, 3);
  let k := Bit.shr(j, 3);
  let r := Bit.and(j, 7);
  let v := if Bit.and(x, 1) = 0 then far(x, 5, acc) else Bit.add(acc, 1);
  let w := if Bit.and(v, 2) = 0 then far(v, n, 9) else Bit.xor(v, 3);
  let y := Bit.add(byteGet64(b, t), Bit.mul(byteGet64(b, Bit.add(u, 8)), 3));
  let z := if k < byteLen(b) && Bit.and(Bit.shr(byteGet(b, k), r), 1) = 0 then 5 else 6;
  let o := byteSet64(m, u, w);
  go(b, m, n - 1, Bit.and(Bit.add(v, w), 511), Bit.xor(v, y), Bit.add(Bit.mul(acc, 31), Bit.add(w, z)))
{MAIN}go(b, m, n, Bit.and(p, 511), q, 1)''', '''
  u64 acc = 1, j = p & 511, x = q;
  for (; n && b->n >= 72 && m->n >= 72; n--) {
    u64 i = x & 7, h = x + n & 7, v = x & 1 ? acc + 1 : far(x, 5, acc), w = v & 2 ? v ^ 3 : far(v, n, 9);
    u64 y = load(b, i * 8) + load(b, h * 8 + 8) * 3, z = j / 8 < b->n && !(b->p[j / 8] >> j % 8 & 1) ? 5 : 6;
    memcpy(m->p + h * 8, &w, 8); j = v + w & 511; x = v ^ y; acc = acc * 31 + (w + z);
  }
  return acc ^ x;'''),
    # The callee writes the word that the loop compares.
    'call_writes_word': (f'''{POKE}
partial def go(m: MutBytes, n: u64, x: u64, y: u64, z: u64, w: u64, acc: u64, s: u64) : u64 :=
  if n = 0 || byteLen(m) < 32 then Bit.add(acc, w) else
  if byteGet64(m, 16) = x then go(m, n - 1, Bit.add(x, 1), y, z, w, Bit.add(acc, 7), 1) else
  let v := if Bit.and(n, 1) = 0 then poke(m, 16, Bit.add(acc, y)) else y;
  let u := if byteGet64(m, 16) > z then 3 else 5;
  if s = 1 then go(m, n - 1, x, Bit.add(y, v), z, Bit.add(w, u), Bit.add(Bit.mul(acc, 31), u), 0)
  else go(m, n - 1, x, y, Bit.add(z, 1), w, Bit.add(Bit.mul(acc, 5), u), 1)
{MAIN}go(m, n, p, q, f, g, 1, 0)''', '''
  u64 x = p, y = q, z = f, w = g, acc = 1, s = 0;
  for (; n && m->n >= 32; n--) {
    if (load(m, 16) == x) { x++; acc += 7; s = 1; continue; }
    u64 v = n & 1 ? y : poke(m, 16, acc + y), u = load(m, 16) > z ? 3 : 5;
    if (s == 1) { y += v; w += u; acc = acc * 31 + u; s = 0; } else { z++; acc = acc * 5 + u; s = 1; }
  }
  return acc + w;'''),
    # b ends before the word at 280 unless its length says otherwise: no load before the test.
    'word_behind_length': (f'''
partial def go(b: Bytes, n: u64, x: u64, y: u64, z: u64, w: u64, acc: u64, s: u64) : u64 :=
  if byteLen(b) < 288 then acc else
  if n = 0 then Bit.add(acc, w) else
  let u := if byteGet64(b, 280) > z then 3 else 5;
  if s = 1 then go(b, n - 1, x, Bit.add(y, u), z, Bit.add(w, u), Bit.add(Bit.mul(acc, 31), u), 0)
  else go(b, n - 1, x, y, Bit.add(z, 1), w, Bit.add(Bit.mul(acc, 5), u), 1)
{MAIN}go(b, n, p, q, f, g, 1, 0)''', '''
  u64 z = f, w = g, acc = 1, s = 0;
  for (; n && b->n >= 288; n--) { u64 u = load(b, 280) > z ? 3 : 5; if (s) { w += u; acc = acc * 31 + u; s = 0; } else { z++; acc = acc * 5 + u; s = 1; } }
  return b->n < 288 ? acc : acc + w;'''),
    # Both arms leave the loaded word alone. The second access can reuse it after the join.
    'branch_kept': (f'''
partial def go(m: MutBytes, n: u64, x: u64, acc: u64, s: u64) : u64 :=
  if n = 0 || byteLen(m) < 32 then Bit.add(acc, x) else
  let u := byteGet64(m, 16);
  let t := if x < n then Bit.add(acc, 7) else Bit.xor(acc, 8);
  let v := byteGet64(m, 16);
  if s = 0 then go(m, n - 1, Bit.add(x, u), Bit.add(Bit.mul(t, 31), v), 1)
  else go(m, n - 1, Bit.xor(x, v), Bit.add(Bit.mul(t, 7), u), 0)
{MAIN}go(m, n, p, q, 0)''', '''
  u64 x = p, acc = q, s = 0;
  for (; n && m->n >= 32; n--, s ^= 1) {
    u64 u = load(m, 16), t = x < n ? acc + 7 : acc ^ 8;
    if (s) { x ^= u; acc = t * 7 + u; } else { x += u; acc = t * 31 + u; }
  }
  return acc + x;'''),
    # The loop remembers u as the word at 16; the store has to end that.
    'store_after_load': (f'''
partial def go(m: MutBytes, n: u64, x: u64, acc: u64, s: u64) : u64 :=
  if n = 0 || byteLen(m) < 32 then Bit.add(acc, x) else
  let u := byteGet64(m, 16);
  let w := byteSet64(m, 16, Bit.add(x, n));
  let v := byteGet64(m, 16);
  if s = 0 then go(m, n - 1, Bit.add(x, u), Bit.add(Bit.mul(acc, 31), v), 1)
  else go(m, n - 1, Bit.xor(x, v), Bit.add(Bit.mul(acc, 7), u), 0)
{MAIN}go(m, n, p, q, 0)''', '''
  u64 x = p, acc = q, s = 0;
  for (; n && m->n >= 32; n--, s ^= 1) {
    u64 u = load(m, 16), v = x + n; memcpy(m->p + 16, &v, 8);
    if (s) { x ^= v; acc = acc * 7 + u; } else { x += u; acc = acc * 31 + v; }
  }
  return acc + x;'''),
    # o may stay in the register of i for the accesses, but the length test is about i * 8.
    'scaled_let_bound': (f'''
partial def go(b: Bytes, n: u64, i: u64, acc: u64) : u64 :=
  if n = 0 || byteLen(b) < 8 then Bit.add(acc, i) else
  let o := Bit.mul(i, 8);
  if o > byteLen(b) - 8 then go(b, n - 1, Bit.shr(i, 2), Bit.add(Bit.mul(acc, 31), 7))
  else go(b, n - 1, Bit.add(i, 1), Bit.add(Bit.mul(acc, 31), byteGet64(b, o)))
{MAIN}Bit.add(go(b, n, Bit.and(q, 63), 1), go(b, n, Bit.shl(p, 60), 2))''', '''
  u64 r = 0;
  for (u64 k = 0; k < 2; k++) {
    u64 i = k ? p << 60 : q & 63, acc = k + 1;
    for (u64 c = b->n < 8 ? 0 : n; c; c--) if (i * 8 > b->n - 8) { acc = acc * 31 + 7; i >>= 2; } else acc = acc * 31 + load(b, i++ * 8);
    r += acc + i;
  }
  return r;'''),
    # Neither the test of another slice nor its other arm says anything about o and b.
    'scaled_let_other_bound': (f'''
partial def go(a: Bytes, b: Bytes, n: u64, i: u64, acc: u64) : u64 :=
  if n = 0 || byteLen(a) < 8 || byteLen(b) < 8 then Bit.add(acc, i) else
  if i > (byteLen(a) - 8) / 8 then (let o := Bit.mul(i, 8);
  if o > byteLen(b) - 8 || acc = 77 then go(a, b, n - 1, Bit.shr(i, 2), Bit.add(Bit.mul(acc, 31), 7))
  else go(a, b, n - 1, Bit.add(i, 1), Bit.add(Bit.mul(acc, 31), byteGet64(b, o)))) else
  let o := Bit.mul(i, 8);
  if o > byteLen(b) - 8 || acc = 78 then go(a, b, n - 1, Bit.add(i, 3), Bit.add(Bit.mul(acc, 31), byteGet64(a, o)))
  else go(a, b, n - 1, Bit.add(i, 1), Bit.add(Bit.mul(acc, 7), byteGet64(b, o)))
{MAIN}go(a, b, n, Bit.and(q, 31), 1)''', '''
  u64 i = q & 31, acc = 1;
  for (u64 c = a->n < 8 || b->n < 8 ? 0 : n; c; c--)
    if (i > (a->n - 8) / 8) {
      if (i * 8 > b->n - 8 || acc == 77) { acc = acc * 31 + 7; i >>= 2; } else acc = acc * 31 + load(b, i++ * 8);
    } else if (i * 8 > b->n - 8 || acc == 78) { acc = acc * 31 + load(a, i * 8); i += 3; } else acc = acc * 7 + load(b, i++ * 8);
  return acc + i;'''),
    # A reader that does not scale: o needs a register of its own.
    'scaled_let_read': (f'''
partial def go(b: Bytes, n: u64, i: u64, acc: u64) : u64 :=
  if n = 0 || byteLen(b) < 8 then acc else
  let o := Bit.mul(i, 8);
  if o > byteLen(b) - 8 then go(b, n - 1, Bit.shr(i, 1), Bit.add(Bit.mul(acc, 31), o))
  else go(b, n - 1, Bit.add(i, 1), Bit.add(Bit.mul(acc, 31), byteGet64(b, o)))
{MAIN}go(b, n, Bit.and(q, 63), 1)''', '''
  u64 i = q & 63, acc = 1;
  for (; n && b->n >= 8; n--) if (i * 8 > b->n - 8) { acc = acc * 31 + i * 8; i >>= 1; } else acc = acc * 31 + load(b, i++ * 8);
  return acc;'''),
    # o does not change: it is computed once in front of the loop, in a register of its own.
    'scaled_let_hoisted': (f'''
partial def go(b: Bytes, i: u64, n: u64, acc: u64) : u64 :=
  let o := Bit.shl(i, 3);
  if n = 0 || byteLen(b) < 8 then acc else
  if o > byteLen(b) - 8 then go(b, i, n - 1, Bit.add(Bit.mul(acc, 3), 1))
  else go(b, i, n - 1, Bit.add(Bit.mul(acc, 3), byteGet64(b, o)))
{MAIN}go(b, Bit.and(q, 31), n, 1)''', '''
  u64 i = q & 31, acc = 1;
  for (; n && b->n >= 8; n--) acc = acc * 3 + (i * 8 > b->n - 8 ? 1 : load(b, i * 8));
  return acc;'''),
    # x21 holds m + i * 24 for the second access and then a part of the sums: it must not move on with i.
    # x20 holds m + i * 24 for the first access and then c, the next x.
    **{f'row_pointer_{name}': (f'''
partial def go(m: MutBytes, n: u64, i: u64, x: u64, acc: u64) : u64 :=
  if n = 0 || byteLen(m) < 160 || i >= 4 then Bit.add(acc, x) else
  let a := byteGet64(m, Bit.add(Bit.mul(i, 24), 8));
  let c := byteGet64(m, 24);
  let d := byteGet64(m, 32);
  let e := byteGet64(m, 40);
  let f := byteGet64(m, 48);
  let g := byteGet64(m, 56);
  let h := byteGet64(m, Bit.add(Bit.mul(i, 24), 16));
  let b := byteGet64(m, 16);
  if Bit.and(x, 1) = 0 then go(m, n - 1, i + 1, {word}, Bit.add(Bit.mul(acc, 31), Bit.xor(Bit.xor(a, c), Bit.add(d, Bit.xor(e, Bit.add(f, Bit.xor(g, h)))))))
  else go(m, n - 1, i + 1, {word}, Bit.add(Bit.mul(acc, 7), Bit.xor(Bit.add(a, c), Bit.xor(d, Bit.add(e, Bit.xor(f, Bit.add(g, Bit.xor(b, h))))))))
{MAIN}go(m, n, 0, p, 1)''', f'''
  u64 i = 0, x = p, acc = 1;
  if (m->n >= 160) for (; n && i < 4; n--, i++) {{
    u64 a = load(m, i * 24 + 8), b = load(m, 16), c = load(m, 24), d = load(m, 32), e = load(m, 40), v = load(m, 48), w = load(m, 56), h = load(m, i * 24 + 16);
    acc = x & 1 ? acc * 7 + ((a + c) ^ d ^ (e + (v ^ (w + (b ^ h))))) : acc * 31 + (a ^ c ^ (d + (e ^ (v + (w ^ h)))));
    x = {word};
  }}
  return acc + x;''') for name, word in (('temporary', 'b'), ('word', 'c'))},
    # Without a product x16 and x17 are plain temporaries: the next index in one of them is another one.
    'index_in_temporary': (f'''
partial def go(m: MutBytes, n: u64, acc: u64) : u64 :=
  if n = 0 || byteLen(m) < 64 then acc else
  let a := byteGet64(m, Bit.and(acc, 56));
  let b := byteGet64(m, Bit.and(Bit.add(acc, 8), 56));
  let c := byteGet64(m, Bit.and(Bit.add(acc, 16), 56));
  let d := byteGet64(m, Bit.and(Bit.add(acc, 24), 56));
  let e := byteGet64(m, Bit.and(Bit.add(acc, 32), 56));
  let f := byteGet64(m, Bit.and(Bit.add(acc, 40), 56));
  let g := byteGet64(m, Bit.and(Bit.add(acc, 48), 56));
  let h := Bit.xor(Bit.xor(Bit.xor(a, b), Bit.xor(c, d)), Bit.xor(e, Bit.xor(f, g)));
  if byteGet64(m, Bit.add(Bit.and(Bit.shl(acc, 4), 48), 8)) < a then go(m, n - 1, Bit.add(h, b))
  else if byteGet64(m, Bit.add(Bit.and(Bit.shl(Bit.xor(acc, 24), 5), 48), 8)) < b then go(m, n - 1, Bit.add(h, Bit.shl(c, 1)))
  else if byteGet64(m, Bit.add(Bit.and(Bit.add(acc, 40), 48), 8)) < c then go(m, n - 1, Bit.add(h, Bit.shl(d, 2)))
  else go(m, n - 1, Bit.add(h, Bit.xor(Bit.xor(e, f), g)))
{MAIN}go(m, n, p)''', '''
  if (m->n >= 64) for (; n; n--) {
    u64 w[7], h = 0;
    for (int k = 0; k < 7; k++) h ^= w[k] = load(m, p + k * 8 & 56);
    p = h + (load(m, (p << 4 & 48) + 8) < w[0] ? w[1] : load(m, ((p ^ 24) << 5 & 48) + 8) < w[1] ? w[2] << 1
             : load(m, (p + 40 & 48) + 8) < w[2] ? w[3] << 2 : w[4] ^ w[5] ^ w[6]);
  }
  return p;'''),
    # Fourteen words fit in the registers only if nothing is hoisted. A round must not save x19 to x28 again.
    'saved_once': (f'''
partial def go(m: MutBytes, n: u64, w: u64, acc: u64) : u64 :=
  let o := Bit.shl(w, 3);
  if n = 0 || byteLen(m) < 160 || w > (byteLen(m) - 8) / 8 then acc else
  let t0 := byteGet64(m, 0);
  let t1 := byteGet64(m, 8);
  let t2 := byteGet64(m, 16);
  let t3 := byteGet64(m, 24);
  let t4 := byteGet64(m, 32);
  let t5 := byteGet64(m, 40);
  let t6 := byteGet64(m, 48);
  let t7 := byteGet64(m, 56);
  let t8 := byteGet64(m, 64);
  let t9 := byteGet64(m, 72);
  let t10 := byteGet64(m, 80);
  let t11 := byteGet64(m, 88);
  let t12 := byteGet64(m, 96);
  let t13 := byteGet64(m, 104);
  let u := byteSet64(m, o, Bit.xor(Bit.add(Bit.xor(Bit.add(Bit.xor(Bit.add(Bit.xor(Bit.add(Bit.xor(Bit.add(Bit.xor(Bit.add(Bit.xor(Bit.add(acc, t0), t1), t2), t3), t4), t5), t6), t7), t8), t9), t10), t11), t12), t13));
  let v := byteGet64(m, 8);
  go(m, n - 1, w, Bit.add(Bit.shl(u, 1), Bit.xor(v, Bit.add(t13, Bit.xor(t12, Bit.add(t11, Bit.xor(t10, Bit.add(t9, Bit.xor(t8, Bit.add(t7, Bit.xor(t6, Bit.add(t5, Bit.xor(t4, Bit.add(t3, Bit.xor(t2, Bit.add(t1, t0))))))))))))))))
{MAIN}go(m, n, Bit.and(q, 15), p)''', '''
  u64 w = q & 15, acc = p;
  for (; n && m->n >= 160 && w <= (m->n - 8) / 8; n--) {
    u64 t[14], x = acc, y;
    for (int k = 0; k < 14; k++) t[k] = load(m, k * 8);
    for (int k = 0; k < 14; k++) x = k & 1 ? x ^ t[k] : x + t[k];
    memcpy(m->p + w * 8, &x, 8);
    y = t[0];
    for (int k = 1; k < 14; k++) y = k & 1 ? t[k] + y : t[k] ^ y;
    acc = (x << 1) + (load(m, 8) ^ y);
  }
  return acc;'''),
    # A second name for a value, in one arm: the value is still read in the other one, after a new value came.
    # (From random programs that a register plan got wrong: it took the register of t for v.)
    'general_alias': (f'''{FAR}
partial def pick(m: MutBytes, n: u64, x: u64, y: u64, z: u64) : u64 :=
  if byteLen(m) < 16 then 5 else
  let s := far(x, y, n);
  let r := far(s, z, n);
  let t := Bit.xor(s, 7);
  if Bit.and(r, 1) = 1 then (let c := t; let w := byteGet64(m, 8); Bit.add(Bit.mul(w, 5), c)) else
  let v := byteGet64(m, 0);
  let u := far(v, r, n);
  Bit.xor(Bit.add(Bit.mul(u, 3), t), Bit.mul(v, 5))
{MAIN}Bit.add(pick(m, n, p, q, f), Bit.mul(pick(m, n, q, p, g), 3))''', '''
  u64 sum = 0;
  for (int k = 0; k < 2; k++) {
    u64 x = k ? q : p, y = k ? p : q, z = k ? g : f, one = 5;
    if (m->n >= 16) {
      u64 s = far(x, y, n), r = far(s, z, n), t = s ^ 7, w = load(m, 8), v = load(m, 0);
      one = r & 1 ? w * 5 + t : far(v, r, n) * 3 + t ^ v * 5;
    }
    sum += k ? one * 3 : one;
  }
  return sum;'''),
    # The object begins with a branch on a bool, so there is no instruction before it.
    'first_branch': (f'''
def pick(t: bool, x: u64, y: u64) : u64 := if t then (if x < y then x else 9) else Bit.add(y, 1)
{MAIN}pick(Bit.and(n, 1) = 1, p, q)''', '''
  return n & 1 ? p < q ? p : 9 : q + 1;'''),
    # Only x is not read after the call, or in the other arm or the condition: it saves the other four.
    'call_saves_live': (f'''{FAR}
partial def go(n: u64, x: u64, y: u64, z: u64, acc: u64) : u64 :=
  if n = 0 then Bit.xor(acc, x) else
  let s := Bit.xor(y, z);
  let v := if Bit.and(s, 1) = 0 then far(x, y, s) else z;
  go(n - 1, v, Bit.add(v, 3), Bit.xor(v, n), Bit.add(Bit.mul(acc, 31), v))
{MAIN}go(n, p, q, 5, 1)''', '''
  u64 acc = 1, x = p, y = q, z = 5;
  for (; n; n--) { u64 s = y ^ z, v = s & 1 ? z : far(x, y, s); x = v; y = v + 3; z = v ^ n; acc = acc * 31 + v; }
  return acc ^ x;'''),
    # Bools in registers: parameters that change places, lets, operands of && || and !, compared with each other.
    'bool_state': (f'''
partial def go(t: bool, u: bool, n: u64, x: u64, acc: u64) : u64 :=
  if n = 0 then (if t then acc else Bit.xor(acc, 1)) else
  let v := x < acc;
  let w := (t || v) && !(u && Bit.and(x, 1) = 0);
  go(u, if v then !t else w, n - 1, Bit.add(Bit.mul(x, 5), 3), Bit.add(Bit.mul(acc, 31), if w = u then x else if t then 7 else n))
{MAIN}go(p < q, n = 3, n, p, q)''', '''
  u64 x = p, acc = q;
  int t = p < q, u = n == 3;
  for (; n; n--) {
    int v = x < acc, w = (t || v) && !(u && !(x & 1));
    acc = acc * 31 + (w == u ? x : t ? 7 : n); x = x * 5 + 3;
    v = v ? !t : w; t = u; u = v;
  }
  return t ? acc : acc ^ 1;'''),
    # As values, && and || still run the right side only when they need it: here it loads, stores and calls.
    'bool_short_circuit': (f'''
partial def mark(m: MutBytes, i: u64, x: u64) : bool :=
  if byteLen(m) < 32 then i < x else
  let o := Bit.and(i, 24);
  let old := byteGet64(m, o);
  let w := byteSet64(m, o, Bit.add(Bit.mul(x, 5), 1));
  old < x
partial def go(a: Bytes, m: MutBytes, i: u64, acc: u64) : u64 :=
  if i > 40 then acc else
  let t := i < byteLen(a) && byteGet(a, i) < 128;
  let u := t || mark(m, i, acc);
  let v := u && (t || byteLen(a) > i && byteGet(a, i) > 200);
  go(a, m, i + 1, Bit.add(Bit.mul(acc, 31), Bit.add(if t then 1 else i, Bit.add(if u then 5 else 9, if v = t then acc else 3))))
{MAIN}go(a, m, n, p)''', '''
  u64 acc = p;
  for (u64 i = n; i <= 40; i++) {
    int t = i < a->n && a->p[i] < 128, u = t, v;
    if (!t && m->n < 32) u = i < acc;
    else if (!t) { u64 w = acc * 5 + 1; u = load(m, i & 24) < acc; memcpy(m->p + (i & 24), &w, 8); }
    v = u && (t || a->n > i && a->p[i] > 200);
    acc = acc * 31 + (t ? 1 : i) + (u ? 5 : 9) + (v == t ? acc : 3);
  }
  return acc;'''),
    # Bools as arguments and results of register loops and of the general path, live across the calls.
    'bool_calls': (f'''
partial def seven(t: bool, a: u64, b: u64, c: u64, d: u64, e: u64, u: bool) : bool :=
  if a = 987654321 then seven(u, b, a, c, d, e, t) else if t && a < b then u else (c < d) = (Bit.and(e, 1) = 0)
partial def near(t: bool, x: u64, y: u64) : bool := if t then x < y else near(!t, y, x)
partial def go(t: bool, n: u64, x: u64, acc: u64) : u64 :=
  if n = 0 then (if t then acc else x) else
  let s := seven(t, x, acc, n, 3, x, n = 2);
  let r := near(s, x, acc) || seven(s, acc, x, x, acc, n, t);
  go(r = t, n - 1, Bit.add(Bit.mul(x, 5), if s then 1 else 2), Bit.add(Bit.mul(acc, 31), if near(r, acc, x) && !s then x else if s = r then n else 7))
{MAIN}go(p < q, n, p, q)''', '''
#define SEVEN(t, a, b, c, d, e, u) ((t) && (a) < (b) ? (u) : ((c) < (d)) == !((e) & 1))
#define NEAR(t, x, y) ((t) ? (x) < (y) : (y) < (x))
  int t = p < q;
  u64 x = p, acc = q;
  for (; n; n--) {
    int s = SEVEN(t, x, acc, n, 3, x, n == 2), r = NEAR(s, x, acc) || SEVEN(s, acc, x, x, acc, n, t);
    u64 y = NEAR(r, acc, x) && !s ? x : s == r ? n : 7;
    x = x * 5 + (s ? 1 : 2); acc = acc * 31 + y; t = r == t;
  }
  return t ? acc : x;'''),
    # The same behind a call with seven arguments, which no x64 register loop takes.
    'general_rotate_7': (f'''
partial def seven(a: u64, b: u64, c: u64, d: u64, e: u64, f: u64, g: u64) : u64 :=
  if a = 987654321 then seven(b, a, c, d, e, f, g) else Bit.xor(Bit.mul(Bit.add(a, c), Bit.xor(b, d)), Bit.add(Bit.mul(e, f), g))
partial def go(n: u64, x: u64, y: u64, z: u64, w: u64) : u64 :=
  if n = 0 then Bit.xor(Bit.mul(Bit.xor(Bit.mul(x, 31), y), 31), Bit.xor(Bit.mul(z, 7), w)) else
  let s := seven(x, y, n, z, 3, w, 5);
  go(n - 1, Bit.add(y, 1), Bit.add(z, s), w, Bit.xor(x, Bit.mul(y, n)))
{MAIN}go(n, p, q, 5, Bit.xor(p, q))''', '''
  u64 x = p, y = q, z = 5, w = p ^ q;
  for (; n; n--) { u64 s = (x + n) * (y ^ z) ^ 3 * w + 5, t = x ^ y * n; x = y + 1; y = z + s; z = w; w = t; }
  return (x * 31 ^ y) * 31 ^ z * 7 ^ w;'''),
    # fuzz_loops seed 1, batches 41 and 64. On ARM64, computing argument ten
    # again reads the old ninth argument while the new ninth is still live.
    'general_tail_flags': (f'''
partial def go(n: u64, a: u64, b: u64, c: u64, d: u64, e: u64, f: u64, g: u64, x: bool, y: bool) : u64 :=
  if n = 0 then (if x then 2 else 0) + (if y then 1 else 0) else
  go(n - 1, a, b, c, d, e, f, g, !x, !x)
{MAIN}go(n, 1, 2, 3, 4, 5, 6, 7, p < q, p = q)''', '''
  u64 x = p < q, y = p == q;
  for (; n; n--) { y = !x; x = !x; }
  return 2 * x + y;'''),
    'general_tail_words': (f'''
partial def go(n: u64, a: u64, b: u64, c: u64, d: u64, e: u64, f: u64, g: u64, x: u64, y: u64) : u64 :=
  if n = 0 then Bit.add(Bit.mul(x, 31), y) else
  go(n - 1, a, b, c, d, e, f, g, Bit.add(x, 1), Bit.add(x, 2))
{MAIN}go(n, 1, 2, 3, 4, 5, 6, 7, p, q)''', '''
  u64 x = p, y = q;
  for (; n; n--) { y = x + 2; x++; }
  return x * 31 + y;'''),
    'general_tail_swap': (f'''
partial def go(n: u64, a: u64, b: u64, c: u64, d: u64, e: u64, f: u64, g: u64, x: bool, y: bool) : u64 :=
  if n = 0 then (if x then 2 else 0) + (if y then 1 else 0) else
  go(n - 1, a, b, c, d, e, f, g, y, !x)
{MAIN}go(n, 1, 2, 3, 4, 5, 6, 7, p < q, p = q)''', '''
  u64 x = p < q, y = p == q;
  for (; n; n--) { u64 t = x; x = y; y = !t; }
  return 2 * x + y;'''),
    'general_tail_float': (f'''
partial def go(n: u64, a: u64, b: u64, c: u64, d: u64, e: u64, f: u64, g: u64, x: u64, y: u64) : u64 :=
  if n = 0 then Bit.xor(Bit.mul(x, 31), y) else
  go(n - 1, a, b, c, d, e, f, g, Float.add(x, {ONE}), Float.add(x, {TWO}))
{MAIN}go(n, 1, 2, 3, 4, 5, 6, 7, f, g)''', '''
  for (; n; n--) { g = U(D(f) + 2); f = U(D(f) + 1); }
  return f * 31 ^ g;'''),
    # At sixteen parameters every argument past the eighth but the last
    # needs its own waiting place. Send a value through all of them.
    'general_tail_16': (f'''
partial def go(n: u64, a: u64, b: u64, c: u64, d: u64, e: u64, f: u64, g: u64,
               x: u64, y: u64, z: u64, h: u64, i: u64, j: u64, k: u64, l: u64) : u64 :=
  if n = 0 then Bit.xor(Bit.mul(x, 31), l) else
  go(n - 1, a, b, c, d, e, f, g, Bit.add(x, 1), Bit.add(x, 2), Bit.add(y, 3), Bit.add(z, 4),
     Bit.add(h, 5), Bit.add(i, 6), Bit.add(j, 7), Bit.add(k, 8))
{MAIN}go(n, 1, 2, 3, 4, 5, 6, 7, p, q, 8, 9, 10, 11, 12, 13)''', '''
  u64 v[8] = {p, q, 8, 9, 10, 11, 12, 13};
  for (; n; n--) {
    for (int i = 7; i > 0; i--) v[i] = v[i - 1] + i + 1;
    v[0]++;
  }
  return v[0] * 31 ^ v[7];'''),
    # Every parameter of the next round is needed by one that is computed later.
    'general_rotate': (f'''{FAR}
partial def go(n: u64, x: u64, y: u64, z: u64, w: u64) : u64 :=
  if n = 0 then Bit.xor(Bit.mul(Bit.xor(Bit.mul(x, 31), y), 31), Bit.xor(Bit.mul(z, 7), w)) else
  let s := far(x, y, n);
  go(n - 1, Bit.add(y, 1), Bit.add(z, s), w, Bit.xor(x, Bit.mul(y, n)))
{MAIN}go(n, p, q, 5, Bit.xor(p, q))''', '''
  u64 x = p, y = q, z = 5, w = p ^ q;
  for (; n; n--) { u64 s = far(x, y, n), v = x ^ y * n; x = y + 1; y = z + s; z = w; w = v; }
  return (x * 31 ^ y) * 31 ^ z * 7 ^ w;'''),
    # The same, and the next w is there before two loads at offsets made of the old one, through one let and through two.
    'general_scaled': (f'''{FAR}
partial def go(m: MutBytes, n: u64, w: u64, x: u64, y: u64, z: u64, v: u64) : u64 :=
  if n = 0 || byteLen(m) < 32 then Bit.xor(Bit.mul(Bit.xor(Bit.mul(x, 31), y), 31), Bit.xor(Bit.mul(z, 7), v)) else
  let t := Bit.mul(w, 8);
  let s := far(x, y, n);
  if w > (byteLen(m) - 32) / 8 then go(m, n - 1, 0, Bit.add(y, 1), Bit.add(z, s), v, Bit.xor(x, Bit.mul(y, n))) else
  let u := Bit.add(t, 8);
  go(m, n - 1, Bit.add(w, 1), Bit.add(y, byteGet64(m, t)), byteSet64(m, u, Bit.xor(byteGet64(m, u), Bit.add(z, s))), v, Bit.xor(x, Bit.mul(y, n)))
{MAIN}go(m, n, Bit.and(q, 7), p, q, 5, Bit.xor(p, q))''', '''
  u64 w = q & 7, x = p, y = q, z = 5, v = p ^ q;
  for (; n && m->n >= 32; n--) {
    u64 t = w * 8, s = far(x, y, n), next = x ^ y * n;
    if (w > (m->n - 32) / 8) { w = 0; x = y + 1; y = z + s; }
    else { x = y + load(m, t); y = load(m, t + 8) ^ z + s; memcpy(m->p + t + 8, &y, 8); w++; }
    z = v; v = next;
  }
  return (x * 31 ^ y) * 31 ^ z * 7 ^ v;'''),
    # More values than registers: some live in the frame, and no register is left to load all of them.
    'general_many': (f'''{FAR}
partial def go(n: u64, x: u64, y: u64, acc: u64) : u64 :=
  if n = 0 then Bit.xor(acc, Bit.xor(x, y)) else
  let a := far(x, y, n);
  let b := far(y, a, n);
  let c := far(a, b, x);
  let d := far(b, c, y);
  let e := far(c, d, a);
  let f := far(d, e, b);
  let g := far(e, f, c);
  let h := far(f, g, d);
  let i := far(g, h, e);
  let j := far(h, i, f);
  let k := Bit.sub(Bit.mul(h, 3), Bit.sub(i, j));
  let l := Bit.sub(Bit.xor(a, Bit.mul(b, c)), Bit.sub(Bit.xor(d, Bit.mul(e, f)), Bit.sub(Bit.xor(g, Bit.mul(h, i)), Bit.sub(j, Bit.mul(x, Bit.sub(y, acc))))));
  go(n - 1, k, l, Bit.add(Bit.mul(acc, 31), Bit.xor(e, g)))
{MAIN}go(Bit.and(n, 7), p, q, 1)''', '''
  u64 acc = 1, x = p, y = q;
  for (n &= 7; n; n--) {
    u64 a = far(x, y, n), b = far(y, a, n), c = far(a, b, x), d = far(b, c, y), e = far(c, d, a), f = far(d, e, b);
    u64 g = far(e, f, c), h = far(f, g, d), i = far(g, h, e), j = far(h, i, f);
    u64 l = (a ^ b * c) - ((d ^ e * f) - ((g ^ h * i) - (j - x * (y - acc))));
    x = h * 3 - (i - j); y = l; acc = acc * 31 + (e ^ g);
  }
  return acc ^ x ^ y;'''),
    # A load comes before the call that overwrites the same bytes, and another one after it.
    'general_order': (f'''{FAR}{POKE}
partial def go(m: MutBytes, n: u64, x: u64) : u64 :=
  if n = 0 || byteLen(m) < 16 then x else
  let s := Bit.sub(byteGet64(m, 0), poke(m, 0, Bit.add(x, n)));
  let t := far(byteGet64(m, 8), poke(m, 8, s), byteGet64(m, 8));
  go(m, n - 1, Bit.add(Bit.mul(s, 31), t))
{MAIN}go(m, n, p)''', '''
  u64 x = p;
  if (m->n < 16) return x;
  for (; n; n--) {
    u64 a = load(m, 0), s = a - poke(m, 0, x + n), b = load(m, 8), c = poke(m, 8, s);
    x = s * 31 + far(b, c, load(m, 8));
  }
  return x;'''),
    # An if whose arms end with an instruction that could write its target directly.
    'general_merge': (f'''{FAR}
partial def go(n: u64, x: u64, y: u64, z: u64) : u64 :=
  if n = 0 then Bit.xor(x, Bit.xor(y, z)) else
  let v := far(x, y, n);
  let w := Bit.xor(z, if v > x then Bit.mul(v, 5) else v);
  go(n - 1, if Bit.and(v, 2) = 0 then Bit.add(x, v) else Bit.mul(y, n), if w < x then Bit.sub(w, 3) else x, if y = 0 then 9 else w)
{MAIN}go(n, p, q, 1)''', '''
  u64 x = p, y = q, z = 1;
  for (; n; n--) {
    u64 v = far(x, y, n), w = z ^ (v > x ? v * 5 : v), a = v & 2 ? y * n : x + v, b = w < x ? w - 3 : x;
    z = y ? w : 9; x = a; y = b;
  }
  return x ^ y ^ z;'''),
    # Conditions with a call in them, compared both ways round, with zero, negated and as a value.
    'general_tests': (f'''{FAR}
partial def go(n: u64, x: u64, y: u64, acc: u64) : u64 :=
  if n = 0 then Bit.xor(acc, Bit.xor(x, y)) else
  let s := if far(x, y, n) < x || !(y <= n) then 1 else 2;
  let t := if Bit.and(far(y, x, s), 3) = 0 && x != 0 then 3 else if Bit.and(x, 1) != 0 then 4 else 5;
  let u := !(x < y) && (acc > x || s = 1);
  let v := if u != (y >= 3) then far(s, t, n) else 7;
  go(n - 1, Bit.add(y, v), Bit.xor(x, t), Bit.add(Bit.mul(acc, 31), Bit.add(s, if u then t else 0)))
{MAIN}go(n, p, q, 1)''', '''
  u64 acc = 1, x = p, y = q;
  for (; n; n--) {
    u64 s = far(x, y, n) < x || y > n ? 1 : 2, t = !(far(y, x, s) & 3) && x ? 3 : x & 1 ? 4 : 5;
    int u = x >= y && (acc > x || s == 1);
    u64 v = u != (y >= 3) ? far(s, t, n) : 7, w = x ^ t;
    x = y + v; y = w; acc = acc * 31 + s + (u ? t : 0);
  }
  return acc ^ x ^ y;'''),
    # The product is rounded before the sum, whether or not its rounding error is all that is left.
    'general_float': (f'''{FAR}
partial def go(n: u64, x: u64, y: u64, acc: u64) : u64 :=
  if n = 0 then acc else
  let a := Bit.or(Bit.and(far(x, y, n), 4503599627370495), {ONE});
  let b := Bit.or(Bit.and(far(y, a, n), 4503599627370495), {ONE});
  let c := Float.mul(a, b);
  let d := Float.sub(Float.mul(a, b), c);
  let e := Float.sub(c, Float.mul(a, b));
  let f := Float.add(Float.mul(a, b), Float.mul(b, b));
  go(n - 1, f, Bit.add(y, 1), Bit.add(Bit.mul(acc, 31), Bit.xor(f, Bit.xor(d, Bit.mul(e, 3)))))
{MAIN}go(n, p, q, 1)''', '''
  u64 acc = 1, x = p, y = q, low = ((u64)1 << 52) - 1;
  for (; n; n--, y++) {
    u64 i = far(x, y, n) & low | U(1);
    double a = D(i), b = D(far(y, i, n) & low | U(1)), c = a * b, d = a * b - c, e = c - a * b, f = a * b + b * b;
    x = U(f); acc = acc * 31 + (U(f) ^ U(d) ^ U(e) * 3);
  }
  return acc;'''),
    # Masks as immediates, and constants on the left of an operation.
    'const_masks': wide_words(),
    # Constants that wait in registers: more of them than registers, in a loop whose caller keeps values.
    'const_registers': ('''
partial def scan(k: u64, w: u64, a: u64, b: u64) : u64 :=
  if k = 0 then Bit.xor(w, Bit.add(a, b)) else
  let s := Bit.xor(Bit.mul(w, 1311768467294899695), Bit.add(a, 81985529216486895));
  let t := Bit.add(Bit.xor(s, 1147797409030816545), Bit.mul(b, 81985529216486895));
  let u := if Bit.and(t, 4) = 0 then Bit.mul(t, 1311768467294899695) else Bit.sub(1147797409030816545, t);
  let v := Bit.xor(Bit.add(u, 2459565876494606883), Bit.mul(s, 2459565876494606883));
  scan(k - 1, Bit.add(v, 3689348814741910325), Bit.xor(t, 3689348814741910325), Bit.add(u, s))
partial def go(n: u64, x: u64, y: u64, acc: u64) : u64 :=
  if n = 0 then Bit.xor(acc, Bit.mul(x, y)) else
  let v := scan(3, x, y, n);
  go(n - 1, Bit.add(y, v), Bit.xor(x, n), Bit.add(Bit.mul(acc, 31), v))
''' + MAIN + 'go(n, p, q, 1)', '''
  u64 x = p, y = q, acc = 1, A = 1311768467294899695u, B = 81985529216486895u, C = 1147797409030816545u;
  for (; n; n--) {
    u64 w = x, a = y, b = n;
    for (int k = 0; k < 3; k++) {
      u64 s = w * A ^ (a + B), t = (s ^ C) + b * B, u = t & 4 ? C - t : t * A;
      w = ((u + 2459565876494606883u) ^ (s * 2459565876494606883u)) + 3689348814741910325u;
      a = t ^ 3689348814741910325u; b = u + s;
    }
    u64 v = w ^ (a + b), z = x ^ n;
    x = y + v; y = z; acc = acc * 31 + v;
  }
  return acc ^ x * y;'''),
    # Ten values at once need saved registers too, and the caller keeps its own values in them during the call.
    'const_pressure': ('''
partial def crowd(n: u64, x: u64, y: u64, acc: u64) : u64 :=
  if n = 0 then Bit.xor(acc, Bit.xor(x, y)) else
  let a := Bit.xor(Bit.mul(x, 1311768467294899695), y);
  let b := Bit.add(Bit.mul(a, 1311768467294899695), n);
  let c := Bit.xor(a, Bit.shr(b, 3));
  let d := Bit.add(b, Bit.shl(c, 1));
  let e := Bit.xor(c, Bit.shr(d, 5));
  let f := Bit.add(d, Bit.shl(e, 2));
  let g := Bit.xor(e, Bit.shr(f, 7));
  let h := Bit.add(f, Bit.shl(g, 3));
  let i := Bit.xor(Bit.add(a, h), Bit.mul(b, Bit.xor(g, Bit.add(c, Bit.mul(f, Bit.xor(d, Bit.add(e, Bit.mul(a, g))))))));
  let j := Bit.add(Bit.xor(b, g), Bit.mul(c, Bit.add(f, Bit.xor(d, e))));
  crowd(n - 1, Bit.add(i, a), Bit.xor(j, b), Bit.add(Bit.mul(acc, 31), Bit.xor(Bit.add(c, d), Bit.xor(Bit.add(e, f), Bit.add(g, h)))))
partial def keep(n: u64, x: u64, y: u64, z: u64, w: u64) : u64 :=
  if n = 987654321 then keep(x, n, y, z, w) else
  let u := crowd(n, x, y, 1);
  let v := crowd(3, y, z, u);
  Bit.add(Bit.mul(Bit.xor(x, u), 3), Bit.add(Bit.mul(Bit.xor(y, v), 5), Bit.add(Bit.mul(Bit.xor(z, w), 7), n)))
''' + MAIN + 'keep(n, p, q, f, g)', '''
  u64 u = 1, v = 0, s[5] = { p, q, 0, q, f };
  for (int k = 0; k < 2; k++) {
    u64 x = s[3 * k], y = s[3 * k + 1], acc = k ? v : 1;
    for (u64 l = k ? 3 : n; l; l--) {
      u64 a = x * 1311768467294899695u ^ y, b = a * 1311768467294899695u + l, c = a ^ b >> 3, d = b + (c << 1), e = c ^ d >> 5;
      u64 f = d + (e << 2), g = e ^ f >> 7, h = f + (g << 3);
      u64 i = (a + h) ^ b * (g ^ (c + f * (d ^ (e + a * g)))), j = (b ^ g) + c * (f + (d ^ e));
      x = i + a; y = j ^ b; acc = acc * 31 + ((c + d) ^ (e + f) ^ (g + h));
    }
    v = acc ^ x ^ y;
    if (!k) u = v;
  }
  return (p ^ u) * 3 + (q ^ v) * 5 + (f ^ g) * 7 + n;'''),
    # A call in the loop keeps the registers of constants, also when the call has constants of its own,
    # and the loop saves them for its caller.
    'const_call': (f'''{FAR}
partial def turn(k: u64, x: u64, acc: u64) : u64 :=
  if k = 0 then acc else turn(k - 1, Bit.xor(Bit.mul(x, 1234605616436508552), 7), Bit.add(Bit.mul(acc, 1234605616436508552), Bit.xor(x, 987654321234567)))
partial def go(n: u64, x: u64, y: u64, acc: u64) : u64 :=
  if n = 0 then acc else
  if Bit.and(Bit.xor(x, 81985529216486895), 3) = 0 then go(n - 1, Bit.add(far(x, 81985529216486895, y), y), turn(3, y, x), Bit.add(acc, 1147797409030816545))
  else go(n - 1, Bit.add(Bit.mul(x, 1147797409030816545), y), Bit.add(y, 81985529216486895), Bit.xor(Bit.mul(acc, 5), x))
partial def hold(n: u64, x: u64, y: u64) : u64 :=
  if n = 987654321 then hold(x, n, y) else
  let u := go(n, x, y, 1);
  let v := go(3, y, u, n);
  Bit.add(Bit.mul(Bit.xor(x, u), 3), Bit.add(Bit.mul(Bit.xor(y, v), 5), n))
{MAIN}hold(n, p, q)''', '''
  u64 r[2], A = 81985529216486895u, B = 1147797409030816545u, C = 1234605616436508552u;
  for (int k = 0; k < 2; k++) {
    u64 x = k ? q : p, y = k ? r[0] : q, acc = k ? n : 1;
    for (u64 l = k ? 3 : n; l; l--) {
      if (((x ^ A) & 3) == 0) {
        u64 z = far(x, A, y) + y, w = y, t = x;
        for (int m = 0; m < 3; m++) { t = t * C + (w ^ 987654321234567u); w = w * C ^ 7; }
        x = z; y = t; acc += B;
      } else {
        acc = acc * 5 ^ x; x = x * B + y; y += A;
      }
    }
    r[k] = acc;
  }
  return (p ^ r[0]) * 3 + (q ^ r[1]) * 5 + n;'''),
    # A test against zero is one branch: on words that were just computed, either way round, unsigned and signed.
    'fuse_branches': ('''
partial def go(n: u64, x: u64, y: u64, acc: u64) : u64 :=
  if n = 0 then Bit.xor(acc, Bit.xor(x, y)) else
  if Bit.and(x, 6) = 0 then go(n - 1, Bit.add(x, y), Bit.mul(y, 3), Bit.add(acc, 1)) else
  if 0 < Bit.and(y, 12) && Bit.and(x, 48) != 0 then go(n - 1, Bit.xor(x, Bit.shr(y, 3)), Bit.add(y, 5), Bit.mul(acc, 3)) else
  let s := if Bit.xor(Bit.add(x, y), 9223372036854775808) < 9223372036854775808 then 7 else 9;
  let t := if Bit.shr(x, 62) <= 0 || !(Bit.and(y, 3) > 0) then Bit.add(s, x) else Bit.sub(y, s);
  let u := if !(Bit.and(t, 5) = 0) then t else 1;
  if Bit.xor(Bit.mul(t, y), 9223372036854775808) >= 9223372036854775808 then go(n - 1, Bit.add(y, u), t, Bit.add(acc, 3)) else
  if Bit.and(Bit.xor(t, y), 7) > 0 then go(n - 1, Bit.mul(y, 5), Bit.add(t, x), Bit.xor(Bit.mul(acc, 31), u))
  else go(n - 1, y, Bit.add(x, 77), Bit.add(acc, t))
''' + MAIN + 'go(n, p, q, 1)', '''
  u64 x = p, y = q, acc = 1;
  for (; n; n--) {
    if (!(x & 6)) { x += y; y *= 3; acc++; continue; }
    if (y & 12 && x & 48) { x ^= y >> 3; y += 5; acc *= 3; continue; }
    u64 s = (long long)(x + y) < 0 ? 7 : 9, t = !(x >> 62) || !(y & 3) ? s + x : y - s, u = t & 5 ? t : 1, z = x;
    if ((long long)(t * y) >= 0) { x = y + u; y = t; acc += 3; }
    else if ((t ^ y) & 7) { x = y * 5; y = t + z; acc = acc * 31 ^ u; }
    else { x = y; y = z + 77; acc += t; }
  }
  return acc ^ x ^ y;'''),
    # A field of a word, also one that ends above bit 63, and shifts by six and by five bits of a word.
    'fuse_fields': ('''
partial def go(n: u64, x: u64, y: u64, acc: u64) : u64 :=
  if n = 0 then acc else
  let a := Bit.add(Bit.and(Bit.shr(x, 13), 1023), Bit.mul(Bit.and(Bit.shr(y, 60), 255), 1000));
  let b := Bit.add(Bit.and(Bit.shr(x, 63), 1), Bit.mul(Bit.and(4294967295, Bit.shr(y, 32)), 4));
  let c := Bit.xor(Bit.shl(x, Bit.and(y, 63)), Bit.shr(x, Bit.and(63, y)));
  let d := Bit.xor(Bit.shl(y, Bit.and(x, 31)), Bit.shr(y, Bit.and(31, x)));
  go(n - 1, Bit.add(Bit.mul(x, 31), a), Bit.xor(Bit.mul(y, 7), b), Bit.add(Bit.mul(acc, 5), Bit.add(Bit.xor(a, b), Bit.xor(c, d))))
''' + MAIN + 'go(n, p, q, 1)', '''
  u64 x = p, y = q, acc = 1;
  for (; n; n--) {
    u64 a = (x >> 13 & 1023) + (y >> 60 & 255) * 1000, b = (x >> 63 & 1) + (y >> 32) * 4;
    u64 c = x << (y & 63) ^ x >> (y & 63), d = y << (x & 31) ^ y >> (x & 31);
    acc = acc * 5 + (a ^ b) + (c ^ d); x = x * 31 + a; y = y * 7 ^ b;
  }
  return acc;'''),
    # Several masks of one block, and of another one with the same index in between.
    'block_shared': (f'''
partial def go(a: Bytes, b: Bytes, i: u64, x: u64, acc: u64) : u64 :=
  if byteLen(b) < 64 || i > byteLen(b) - 64 || byteLen(a) < 64 || i > byteLen(a) - 64 then acc else
  let p := Bit.or(byteEqMask(b, i, 97), Bit.and(byteLtMask(b, i, 98), byteEqMask(b, i, x)));
  let q := Bit.or(byteEqMask(a, i, 97), byteLtMask(b, i, Bit.and(x, 127)));
  go(a, b, i + 1, Bit.add(x, p), Bit.add(Bit.mul(acc, 5), Bit.xor(p, Bit.xor(q, byteLtMask(a, i, 99)))))
{MAIN}go(a, b, 0, p, 1)''', '''
  u64 acc = 1, x = p;
  for (u64 i = 0; b->n >= 64 && i <= b->n - 64 && a->n >= 64 && i <= a->n - 64; i++) {
    u64 r = mask(b, i, 0, 97) | (mask(b, i, 1, 98) & mask(b, i, 0, x)), t = mask(a, i, 0, 97) | mask(b, i, 1, x & 127);
    acc = acc * 5 + (r ^ t ^ mask(a, i, 1, 99)); x += r;
  }
  return acc;'''),
    # A store between two masks of the block changes the second one.
    'block_stored': (f'''
partial def go(m: MutBytes, i: u64, x: u64, acc: u64) : u64 :=
  if byteLen(m) < 72 || i > byteLen(m) - 72 then acc else
  let p := byteLtMask(m, i, 99);
  let s := byteSet64(m, i + 8, Bit.mul(x, 2147483647));
  let q := byteLtMask(m, i, 99);
  let t := byteSet(m, i + 1, Bit.and(q, 255));
  let r := byteLtMask(m, i, 99);
  go(m, i + 1, Bit.add(x, Bit.xor(p, q)), Bit.add(Bit.mul(acc, 5), Bit.xor(Bit.mul(p, 3), Bit.xor(q, Bit.mul(r, 7)))))
{MAIN}go(m, 0, p, 1)''', '''
  u64 acc = 1, x = p;
  for (u64 i = 0; m->n >= 72 && i <= m->n - 72; i++) {
    u64 a = mask(m, i, 1, 99), w = x * 2147483647u, c, d;
    memcpy(m->p + i + 8, &w, 8); c = mask(m, i, 1, 99);
    m->p[i + 1] = c; d = mask(m, i, 1, 99);
    acc = acc * 5 + (a * 3 ^ c ^ d * 7); x += a ^ c;
  }
  return acc;'''),
    # Only one of two ways to the last mask has loaded the block.
    'block_merged': (f'''
partial def go(b: Bytes, i: u64, x: u64, acc: u64) : u64 :=
  if byteLen(b) < 64 || i > byteLen(b) - 64 then acc else
  let p := if Bit.and(x, 4) != 0 then Bit.add(x, acc) else byteEqMask(b, i, 97);
  let q := byteLtMask(b, i, 99);
  go(b, i + 1, Bit.add(Bit.mul(x, 3), q), Bit.add(Bit.mul(acc, 5), Bit.xor(p, q)))
{MAIN}go(b, 0, p, 1)''', '''
  u64 acc = 1, x = p;
  for (u64 i = 0; b->n >= 64 && i <= b->n - 64; i++) {
    u64 a = x & 4 ? x + acc : mask(b, i, 0, 97), c = mask(b, i, 1, 99);
    x = x * 3 + c; acc = acc * 5 + (a ^ c);
  }
  return acc;'''),
    # The second index takes over the register of the first one.
    'block_index': (f'''
partial def go(b: Bytes, n: u64, x: u64, y: u64) : u64 :=
  if n = 0 || byteLen(b) < 95 then Bit.xor(x, Bit.mul(y, 3)) else
  let i := Bit.and(x, 31);
  let j := Bit.and(i, byteLtMask(b, i, 99));
  let k := byteLtMask(b, j, 99);
  if Bit.and(k, 1) = 0 then go(b, n - 1, Bit.add(x, 1), Bit.add(y, k)) else go(b, n - 1, Bit.add(x, k), Bit.add(Bit.mul(y, 5), Bit.xor(j, k)))
{MAIN}go(b, n, p, q)''', '''
  for (; n && b->n >= 95; n--) {
    u64 j = p & 31 & mask(b, p & 31, 1, 99), k = mask(b, j, 1, 99);
    if (k & 1) { p += k; q = q * 5 + (j ^ k); } else { p++; q += k; }
  }
  return p ^ q * 3;'''),
    # Calls between two masks, whose slice and index outlive them: they use the vector registers for blocks of their own.
    'block_call': (f'''
partial def count(b: Bytes, i: u64, c: u64, acc: u64) : u64 :=
  if byteLen(b) < 64 || i > byteLen(b) - 64 then acc else
  count(b, i + 9, c, Bit.add(Bit.mul(acc, 5), Bit.xor(byteLtMask(b, i, c), byteEqMask(b, i, 97))))
partial def go(b: Bytes, i: u64, a: Bytes, x: u64) : u64 :=
  if byteLen(b) < 64 || i > byteLen(b) - 64 then x else
  let p := byteLtMask(b, i, 99);
  let q := count(a, 0, Bit.and(x, 127), p);
  let r := Bit.add(Bit.mul(byteLtMask(b, i, 98), 3), q);
  let s := count(a, 1, 99, r);
  Bit.xor(Bit.add(byteEqMask(b, i, 97), s), Bit.mul(p, 7))
{MAIN}Bit.add(go(b, Bit.and(n, 7), a, p), Bit.mul(go(a, Bit.and(p, 15), b, q), 5))''', '''
  u64 res = 0;
  for (int k = 0; k < 2; k++) {
    const Slice *s = k ? a : b, *o = k ? b : a;
    u64 i = k ? p & 15 : n & 7, x = k ? q : p, l;
    if (s->n >= 64 && i <= s->n - 64) {
      u64 u = l = mask(s, i, 1, 99);
      for (u64 j = 0; o->n >= 64 && j <= o->n - 64; j += 9) u = u * 5 + (mask(o, j, 1, x & 127) ^ mask(o, j, 0, 97));
      u += mask(s, i, 1, 98) * 3;
      for (u64 j = 1; o->n >= 64 && j <= o->n - 64; j += 9) u = u * 5 + (mask(o, j, 1, 99) ^ mask(o, j, 0, 97));
      x = mask(s, i, 0, 97) + u ^ l * 7;
    }
    res += k ? x * 5 : x;
  }
  return res;'''),
    # Float values between masks, and a mask while one is kept.
    'block_float': (f'''
partial def go(b: Bytes, i: u64, x: u64, y: u64, acc: u64) : u64 :=
  if byteLen(b) < 128 || i > byteLen(b) - 128 then Bit.add(acc, x) else
  let p := byteEqMask(b, i, 97);
  let z := Float.add(Float.mul(x, {HALF}), Float.add(Float.mul(y, {HALF}), Float.add(Float.mul(x, y), Float.mul(y, y))));
  let q := byteLtMask(b, i, 99);
  let w := Float.add(Float.mul(x, {HALF}), byteGet64(b, Bit.and(ctz(byteLtMask(b, i, 98)), 56)));
  go(b, i + 1, Float.mul(z, {HALF}), Float.mul(y, {HALF}), Bit.add(Bit.mul(acc, 5), Bit.xor(Bit.xor(p, w), Bit.xor(q, z))))
{MAIN}go(b, 0, f, g, 1)''', '''
  u64 acc = 1;
  for (u64 i = 0; b->n >= 128 && i <= b->n - 128; i++) {
    double x = D(f), y = D(g), z = x * 0.5 + (y * 0.5 + (x * y + y * y));
    u64 w = U(x * 0.5 + D(load(b, ctz(mask(b, i, 1, 98)) & 56)));
    acc = acc * 5 + (mask(b, i, 0, 97) ^ w ^ mask(b, i, 1, 99) ^ U(z)); f = U(z * 0.5); g = U(y * 0.5);
  }
  return acc + f;'''),
    # An inner loop that starts with the block of its argument and goes on with another one.
    'block_inner': (f'''
partial def inner(b: Bytes, k: u64, i: u64, acc: u64) : u64 :=
  if k = 0 || byteLen(b) < 128 || i > byteLen(b) - 128 then acc else
  let p := byteLtMask(b, i, 99);
  let q := byteLtMask(b, i + 64, 99);
  inner(b, k - 1, i, Bit.add(Bit.mul(acc, 5), Bit.xor(p, Bit.mul(q, 3))))
partial def go(b: Bytes, i: u64, x: u64) : u64 :=
  if byteLen(b) < 128 || i > byteLen(b) - 128 then x else
  let z := inner(b, 3, i, byteEqMask(b, i, 97));
  go(b, i + 1, Bit.add(Bit.mul(x, 7), z))
{MAIN}go(b, 0, p)''', '''
  for (u64 i = 0; b->n >= 128 && i <= b->n - 128; i++) {
    u64 z = mask(b, i, 0, 97);
    for (int k = 0; k < 3; k++) z = z * 5 + (mask(b, i, 1, 99) ^ mask(b, i + 64, 1, 99) * 3);
    p = p * 7 + z;
  }
  return p;'''),
    # The arm behind || is only a jump to the other state: the branch of the left operand ends at that jump.
    'state_or': (f'''
partial def go(st: u64, n: u64, x: u64, y: u64) : u64 :=
  if st = 0 then
    if n = 0 then Bit.add(x, Bit.mul(y, 7)) else
    if x = y || n < x then go(1, n, x, y) else go(0, n - 1, y, Bit.add(x, 3))
  else if st = 1 then (if n = 0 then Bit.xor(x, y) else go(2, n - 1, Bit.and(Bit.mul(x, 5), 63), y))
  else if n = 0 then Bit.sub(x, y) else go(0, n - 1, x, Bit.and(Bit.add(y, x), 31))
{MAIN}go(Bit.and(f, 3), Bit.and(n, 63), Bit.and(p, 31), Bit.and(q, 31))''', '''
  u64 t, s = f & 3, x = p & 31, y = q & 31;
  for (n &= 63; n; n--) {
    if (!s && (x == y || n < x)) s = 1;
    if (s == 1) x = x * 5 & 63, s = 2;
    else if (s) y = y + x & 31, s = 0;
    else t = x, x = y, y = t + 3;
  }
  return s == 1 ? x ^ y : s ? x - y : x + y * 7;'''),
    # ByteBufs outside loops: values, indexes and nested stores in the registers of their operands.
    'buffer_words': (f'''
partial def turn(b: ByteBuf, i: u64, j: u64, x: u64) : ByteBuf :=
  if byteBufLen(b) < 64 || i > 5 || j > 7 then b else
  let u := byteBufGet64(b, i + 2);
  let v := Bit.add(Bit.mul(byteBufGet64(b, Bit.and(byteBufGet64(b, i), 7)), 5), byteBufGet64(b, 3));
  let c := byteBufSet64(byteBufSet64(b, j, Bit.xor(v, u)), Bit.and(Bit.add(j, x), 7), Bit.add(x, Bit.mul(u, 3)));
  let d := byteBufSet64(if Bit.and(x, 1) = 0 then c else byteBufSet64(c, 0, j), Bit.and(u, 7), Bit.xor(Bit.mul(v, 9), i));
  byteBufSet64(byteBufSet64(byteBufSet64(d, i + 1, Bit.sub(v, x)), 3, u), i, Bit.add(Bit.mul(x, 7), j))
partial def sum(b: Bytes, i: u64, x: u64) : u64 := if i >= byteLen(b) / 8 then x else sum(b, i + 1, Bit.add(Bit.mul(x, 31), byteGet64(b, i * 8)))
{MAIN}
  let c := turn(turn(turn(byteBuf(64), Bit.and(p, 7), Bit.and(q, 7), n), Bit.and(q, 3), Bit.and(n, 7), p), Bit.and(n, 3), Bit.and(p, 7), q);
  let r := sum(byteBufBytes(c), 0, n);
  let z := byteBufDrop(c);
  r''', '''
  u64 w[8] = {0}, r = n;
  u64 A[3][3] = {{p & 7, q & 7, n}, {q & 3, n & 7, p}, {n & 3, p & 7, q}};
  for (int k = 0; k < 3; k++) {
    u64 i = A[k][0], j = A[k][1], x = A[k][2];
    if (i > 5) continue;
    u64 u = w[i + 2], v = w[w[i] & 7] * 5 + w[3];
    w[j] = v ^ u; w[j + x & 7] = x + u * 3;
    if (x & 1) w[0] = j;
    w[u & 7] = v * 9 ^ i; w[i + 1] = v - x; w[3] = u; w[i] = x * 7 + j;
  }
  for (int k = 0; k < 8; k++) r = r * 31 + w[k];
  return r;'''),
    # x[j] := x[j] + s * x[n + j] on the words of a ByteBuf, in pairs or fours and one by one.
    'axpy_buffer_words': (f'''
partial def axpy(m: ByteBuf, s: u64, j: u64, n: u64) : ByteBuf :=
  if j >= n then m else
  let k := Bit.add(n, j);
  if j > 2199023255551 || k > 2199023255551 || Bit.add(Bit.mul(j, 8), 8) > byteBufLen(m) || Bit.add(Bit.mul(k, 8), 8) > byteBufLen(m) then m else
  let old := byteBufGet64(m, j);
  let v := byteBufGet64(m, k);
  axpy(byteBufSet64(m, j, Float.add(old, Float.mul(s, v))), s, Bit.add(j, 1), n)
partial def fill(b: ByteBuf, i: u64, x: u64) : ByteBuf :=
  if i >= byteBufLen(b) / 8 then b else fill(byteBufSet64(b, i, Float.fromU64(Bit.and(Bit.mul(x, i + 1), 4095))), i + 1, Bit.add(x, 5))
partial def sum(b: Bytes, i: u64, x: u64) : u64 := if i >= byteLen(b) / 8 then x else sum(b, i + 1, Bit.add(Bit.mul(x, 31), byteGet64(b, i * 8)))
{MAIN}
  let c := axpy(fill(byteBuf(640), 0, p), Float.fromU64(Bit.and(q, 63)), Bit.and(f, 7), Bit.and(n, 63));
  let r := sum(byteBufBytes(c), 0, n);
  let z := byteBufDrop(c);
  r''', '''
  double w[80], s = q & 63;
  u64 r = n, x = p, v;
  for (int i = 0; i < 80; i++, x += 5) w[i] = x * (i + 1) & 4095;
  for (u64 j = f & 7, k = n & 63; j < k && k + j < 80; j++) w[j] += s * w[k + j];
  for (int i = 0; i < 80; i++) memcpy(&v, w + i, 8), r = r * 31 + v;
  return r;'''),
    # In a loop: the ByteBuf of a store is itself a value-if, so its handle is in a temporary and is still needed.
    'buffer_value_if': (f'''
partial def go(n: u64, b: ByteBuf, i: u64, j: u64, x: u64) : ByteBuf :=
  if n = 0 || byteBufLen(b) < 64 || i > 5 || j > 7 then b else
  let k := if Bit.and(x, 2) = 0 then i else j;
  let d := byteBufSet64(if Bit.and(x, 1) = 0 then b else byteBufSet64(b, j, x), Bit.and(x, 7), Bit.xor(x, k));
  go(n - 1, byteBufSet(byteBufSet64(if Bit.and(x, 4) = 0 then d else byteBufSet(d, i, k), i, x), j, k), i, j, Bit.add(Bit.mul(x, 7), 3))
partial def sum(b: Bytes, i: u64, x: u64) : u64 := if i >= byteLen(b) / 8 then x else sum(b, i + 1, Bit.add(Bit.mul(x, 31), byteGet64(b, i * 8)))
{MAIN}
  let c := go(Bit.and(n, 63), byteBuf(64), Bit.and(p, 3), Bit.and(q, 7), n);
  let r := sum(byteBufBytes(c), 0, n);
  let z := byteBufDrop(c);
  r''', '''
  u64 w[8] = {0}, i = p & 3, j = q & 7, x = n, r = n;
  for (u64 t = n & 63; t; t--) {
    u64 k = x & 2 ? j : i;
    if (x & 1) w[j] = x;
    w[x & 7] = x ^ k;
    if (x & 4) ((unsigned char *)w)[i] = k;
    w[i] = x;
    ((unsigned char *)w)[j] = k;
    x = x * 7 + 3;
  }
  for (int k = 0; k < 8; k++) r = r * 31 + w[k];
  return r;'''),
    'buffer_bytes': (f'''
partial def turn(b: ByteBuf, i: u64, x: u64) : ByteBuf :=
  if byteBufLen(b) < 65 || i >= 63 then b else
  let u := byteBufGet(b, i);
  let c := byteBufSet(byteBufSet(b, i + 1, Bit.and(x, 255)), i, Bit.xor(u, 90));
  let v := Bit.add(byteBufGet(c, Bit.and(x, 63)), byteBufGet(c, 64));
  byteBufSet(byteBufSet(c, 64, Bit.and(Bit.add(i, u), 255)), Bit.and(u, 63), Bit.and(v, 255))
partial def sum(b: Bytes, i: u64, x: u64) : u64 := if i >= byteLen(b) then x else sum(b, i + 1, Bit.add(Bit.mul(x, 31), byteGet(b, i)))
{MAIN}
  let c := turn(turn(turn(byteBuf(65), Bit.and(p, 63), q), Bit.and(p, 63), n), Bit.and(q, 63), p);
  let r := sum(byteBufBytes(c), 0, n);
  let z := byteBufDrop(c);
  r''', '''
  uint8_t w[65] = {0};
  u64 r = n, A[3][2] = {{p & 63, q}, {p & 63, n}, {q & 63, p}};
  for (int k = 0; k < 3; k++) {
    u64 i = A[k][0], x = A[k][1];
    if (i >= 63) continue;
    u64 u = w[i];
    w[i + 1] = x; w[i] = u ^ 90;
    u64 v = w[x & 63] + w[64];
    w[64] = i + u; w[u & 63] = v;
  }
  for (int k = 0; k < 65; k++) r = r * 31 + w[k];
  return r;'''),
    # Lengths, capacities and truncation inside of expressions, and two buffers that change places.
    'buffer_header': (f'''
partial def cut(b: ByteBuf, x: u64) : ByteBuf :=
  let l := byteBufLen(b);
  let k := if x % 2 = 0 then l else byteBufCap(b);
  if l < 65 || k < l then b else
  let u := byteBufGet64(b, 1);
  let c := byteBufTrunc(byteBufSet64(b, 1, Bit.add(k, u)), l - 1);
  let v := Bit.add(byteBufLen(c), Bit.mul(byteBufCap(c), 256));
  if byteBufLen(c) < 24 then c else (let w := Bit.add(v, Bit.mul(byteBufGet64(c, 1), 3)); byteBufSet64(c, 2, w))
partial def swap(b: ByteBuf, c: ByteBuf, i: u64, x: u64) : ByteBuf :=
  if byteBufLen(b) < 64 || byteBufLen(c) < 64 || i > 7 then (let z := byteBufDrop(c); b) else
  let u := byteBufGet64(b, i);
  let d := byteBufSet64(b, Bit.and(byteBufGet64(c, i), 7), Bit.add(byteBufGet64(c, 2), Bit.add(x, byteBufLen(c))));
  let e := byteBufSet64(c, i, Bit.add(byteBufGet64(d, i), Bit.xor(u, x)));
  if x % 3 = 0 then (let z := byteBufDrop(d); e) else (let z := byteBufDrop(e); d)
partial def sum(b: Bytes, i: u64, x: u64) : u64 := if i >= byteLen(b) / 8 then x else sum(b, i + 1, Bit.add(Bit.mul(x, 31), byteGet64(b, i * 8)))
{MAIN}
  let c := cut(cut(byteBuf(66 + n % 8), n), p);
  let d := cut(byteBuf(80), q);
  let e := swap(c, d, Bit.and(q, 7), p);
  let r := sum(byteBufBytes(e), 0, byteBufLen(e));
  let z := byteBufDrop(e);
  r''', '''
  u64 w[2][10] = {{0}}, l[2] = {66 + n % 8, 80}, cap[2] = {66 + n % 8, 80}, X[3] = {n, p, q}, i = q & 7;
  for (int t = 0; t < 3; t++) {
    u64 *v = w[t / 2], h = t / 2, k = X[t] % 2 ? cap[h] : l[h];
    if (l[h] < 65) continue;
    v[1] += k; l[h]--;
    v[2] = l[h] + cap[h] * 256 + v[1] * 3;
  }
  u64 u = w[0][i];
  w[0][w[1][i] & 7] = w[1][2] + p + l[1];
  w[1][i] = w[0][i] + (u ^ p);
  int s = p % 3 == 0;
  u64 r = l[s];
  for (u64 k = 0; k < l[s] / 8; k++) r = r * 31 + w[s][k];
  return r;'''),
    # Parameters in the registers that they came in: before a call on one of two ways, and not after it.
    'buffer_args': (f'''{FAR}
partial def one(b: Bytes, x: u64, y: u64, z: u64, v: u64, w: u64, s: u64, t: u64) : u64 :=
  if x < y then Bit.add(Bit.xor(far(y, z, x), v), Bit.add(w, Bit.mul(s, t))) else
  if v > w then (let u := far(Bit.sub(z, y), w, Bit.add(t, s)); Bit.add(u, Bit.add(Bit.xor(x, y), Bit.add(Bit.mul(z, 3), byteLen(b))))) else
  Bit.add(Bit.mul(Bit.xor(x, t), 5), Bit.sub(Bit.add(y, s), Bit.xor(z, Bit.add(v, w))))
{MAIN}
  Bit.add(Bit.mul(one(b, n, p, q, f, g, 3, p), 7), Bit.add(Bit.mul(one(a, q, n, p, g, f, q, 9), 5), one(b, p, p, n, 1, n, q, f)))''', '''
  u64 A[3][8] = {{b->n, n, p, q, f, g, 3, p}, {a->n, q, n, p, g, f, q, 9}, {b->n, p, p, n, 1, n, q, f}}, K[3] = {7, 5, 1}, r = 0;
  for (int k = 0; k < 3; k++) {
    u64 *c = A[k], x = c[1], y = c[2], z = c[3], v = c[4], w = c[5], s = c[6], t = c[7];
    r += K[k] * (x < y ? (far(y, z, x) ^ v) + w + s * t : v > w ? far(z - y, w, t + s) + (x ^ y) + z * 3 + c[0]
                 : (x ^ t) * 5 + y + s - (z ^ v + w));
  }
  return r;'''),
    # What was known about the register of a variable that a new value replaces, or only behind one side of a test.
    # v > 0 is not known although x was tested against 0.
    'tested_then_replaced': (f'''
partial def go(b: Bytes, x: u64, y: u64, n: u64, acc: u64) : u64 :=
  if n = 0 then acc else
  if x = 0 then go(b, 1, Bit.add(y, 1), n - 1, Bit.add(acc, 2)) else
  let v := if y < 3 then 0 else x;
  if v = 0 || n > acc then go(b, y, Bit.and(acc, 7), n - 1, Bit.add(acc, 5))
  else go(b, v, y, n - 1, Bit.add(Bit.mul(acc, 3), 1))
{MAIN}go(b, Bit.and(p, 7), Bit.and(q, 7), n, p)''', '''
  u64 x = p & 7, y = q & 7, acc = p;
  for (; n; n--) {
    if (!x) { x = 1; y++; acc += 2; continue; }
    u64 v = y < 3 ? 0 : x;
    if (!v || n > acc) { x = y; y = acc & 7; acc += 5; } else { x = v; acc = acc * 3 + 1; }
  }
  return acc;'''),
    # j takes the register of i: the address b + i is not the address b + j.
    'address_of_replaced': (f'''
partial def go(b: Bytes, x: u64, y: u64, n: u64, acc: u64) : u64 :=
  if n = 0 || byteLen(b) < 64 then acc else
  let i := Bit.and(x, 15);
  let w := byteGet64(b, i + 8);
  let v := byteGet64(b, i + 16);
  if v = w then go(b, y, i, n - 1, 7) else
  let j := Bit.add(i, 7);
  let u := byteGet64(b, j + 16);
  go(b, Bit.add(y, u), Bit.xor(j, y), n - 1, Bit.add(Bit.mul(acc, 3), u))
{MAIN}go(b, p, q, n, p)''', '''
  u64 x = p, y = q, acc = p;
  for (; n && b->n >= 64; n--) {
    u64 i = x & 15, j = i + 7, u = load(b, j + 16);
    if (load(b, i + 8) == load(b, i + 16)) { x = y; y = i; acc = 7; continue; }
    x = y + u; y ^= j; acc = acc * 3 + u;
  }
  return acc;'''),
    # The address b + i is computed only when the first test fails.
    'address_after_or': (f'''
partial def go(b: Bytes, x: u64, y: u64, n: u64, acc: u64) : u64 :=
  if n = 0 || byteLen(b) < 64 then acc else
  let i := Bit.and(x, 15);
  if acc < y || byteGet64(b, i + 8) = y then
    (let u := byteGet64(b, i + 16);
     go(b, Bit.add(x, u), Bit.xor(acc, y), n - 1, Bit.add(Bit.mul(acc, 3), u)))
  else go(b, Bit.add(x, 1), Bit.add(y, 3), n - 1, Bit.shr(acc, 1))
{MAIN}go(b, p, q, n, p)''', '''
  u64 x = p, y = q, acc = p;
  for (; n && b->n >= 64; n--) {
    u64 i = x & 15, u = load(b, i + 16);
    if (acc < y || load(b, i + 8) == y) { x += u; y ^= acc; acc = acc * 3 + u; } else { x++; y += 3; acc >>= 1; }
  }
  return acc;'''),
    # The same for the second address, of a product that was computed before the test.
    'second_address_after_or': (f'''
partial def go(m: MutBytes, x: u64, y: u64, n: u64, acc: u64) : u64 :=
  if n = 0 || byteLen(m) < 72 then acc else
  if x >= 3 || y >= 3 then go(m, 0, 1, n - 1, acc) else
  let a := byteGet64(m, x * 24 + 8);
  let c := byteGet64(m, y * 24);
  if acc < a || byteGet64(m, y * 24 + 8) = c then
    (let u := byteGet64(m, y * 24 + 16);
     go(m, y, x, n - 1, Bit.add(Bit.mul(acc, 3), Bit.xor(c, u))))
  else go(m, y, Bit.add(x, 1), n - 1, Bit.shr(acc, 1))
{MAIN}go(m, 1, 2, n, p)''', '''
  u64 x = 1, y = 2, acc = p;
  for (; n && m->n >= 72; n--) {
    if (x >= 3 || y >= 3) { x = 0; y = 1; continue; }
    u64 c = load(m, y * 24), u = load(m, y * 24 + 16), t = y;
    if (acc < load(m, x * 24 + 8) || load(m, y * 24 + 8) == c) { y = x; acc = acc * 3 + (c ^ u); } else { y = x + 1; acc >>= 1; }
    x = t;
  }
  return acc;'''),
    # The lets of the inlined loop take the registers of both addresses.
    'inlined_over_addresses': (f'''
partial def mix(k: u64, h: u64) : u64 :=
  if k = 0 then h else
  let r := Bit.xor(Bit.mul(h, 5), k);
  let s := Bit.xor(Bit.mul(r, 7), k);
  let t := Bit.xor(Bit.mul(s, 9), k);
  let u := Bit.xor(Bit.mul(t, 11), k);
  mix(k - 1, Bit.add(Bit.add(Bit.add(Bit.add(h, r), s), t), u))
partial def go(m: MutBytes, x: u64, y: u64, n: u64, acc: u64) : u64 :=
  if n = 0 || byteLen(m) < 72 then acc else
  if x >= 3 || y >= 3 then go(m, 0, 1, n - 1, acc) else
  let a := byteGet64(m, x * 24 + 8);
  let c := byteGet64(m, y * 24 + 8);
  let s := mix(3, a);
  let u := byteGet64(m, y * 24 + 16);
  let v := byteGet64(m, x * 24 + 16);
  go(m, y, x, n - 1, Bit.add(Bit.mul(acc, 3), Bit.xor(Bit.add(s, c), Bit.add(u, v))))
{MAIN}go(m, 1, 2, n, p)''', '''
  u64 x = 1, y = 2, acc = p;
  for (; n && m->n >= 72; n--) {
    u64 h = load(m, x * 24 + 8), c = load(m, y * 24 + 8), w = load(m, y * 24 + 16) + load(m, x * 24 + 16);
    for (u64 k = 3; k; k--) { u64 r = h * 5 ^ k, s = r * 7 ^ k, t = s * 9 ^ k; h += r + s + t + (t * 11 ^ k); }
    u64 z = x; x = y; y = z; acc = acc * 3 + ((h + c) ^ w);
  }
  return acc;'''),
    # v takes the register of i, which passed the test: v - 1 has to be tested, i - 1 would not.
    'step_of_replaced': (f'''
partial def go(b: Bytes, i: u64, j: u64, n: u64, acc: u64, st: u64) : u64
  requires byteLen(b) >= 8
:=
  if st = 1 then
    (if i > (byteLen(b) - 8) / 8 then 0 else
     let u := byteGet64(b, i * 8);
     let v := if j < 5 then Bit.and(u, 1023) else i;
     if n = 0 then Bit.add(acc, j) else
     if v = 0 then go(b, v, Bit.xor(j, u), n - 1, Bit.add(Bit.mul(acc, 3), u), 0)
     else go(b, v - 1, Bit.xor(j, u), n - 1, Bit.add(Bit.mul(acc, 3), u), 1))
  else if n = 0 then acc else go(b, Bit.and(i, 3), Bit.and(j, 7), n - 1, acc, 1)
{MAIN}if byteLen(b) >= 8 then go(b, p, q, n, p, 0) else p''', '''
  u64 i = p, j = q, acc = p, st = 0;
  if (b->n < 8) return p;
  for (;; n--) {
    if (!st) { if (!n) return acc; i &= 3; j &= 7; st = 1; continue; }
    if (i > (b->n - 8) / 8) return 0;
    u64 u = load(b, i * 8), v = j < 5 ? u & 1023 : i;
    if (!n) return acc + j;
    st = v != 0; i = v ? v - 1 : v; j ^= u; acc = acc * 3 + u;
  }'''),
    # The two states share no fact: the step of state 0 has no test to go back to.
    'step_without_test': (f'''
partial def go(b: Bytes, i: u64, j: u64, n: u64, acc: u64, st: u64) : u64
  requires byteLen(b) >= 8
:=
  if st = 1 then
    (if i > (byteLen(b) - 8) / 8 then 0 else
     if n = 0 then Bit.add(acc, j) else
     if j < 5 then go(b, i, Bit.add(j, 3), n - 1, Bit.add(acc, 1), 0)
     else go(b, Bit.add(i, 1), Bit.xor(j, byteGet64(b, i * 8)), n - 1, Bit.add(Bit.mul(acc, 3), i), 1))
  else
    (if n = 0 then acc else
     if j < 9 then go(b, 0, Bit.xor(j, 77), n - 1, Bit.mul(acc, 5), 1)
     else go(b, Bit.add(i, 1), Bit.sub(j, 1), n - 1, Bit.add(Bit.mul(acc, 7), i), 0))
{MAIN}if byteLen(b) >= 8 then go(b, p, q, n, p, 0) else p''', '''
  u64 i = p, j = q, acc = p, st = 0;
  if (b->n < 8) return p;
  for (;; n--) {
    if (st) {
      if (i > (b->n - 8) / 8) return 0;
      if (!n) return acc + j;
      if (j < 5) { j += 3; acc++; st = 0; } else { j ^= load(b, i * 8); acc = acc * 3 + i; i++; }
    } else {
      if (!n) return acc;
      if (j < 9) { i = 0; j ^= 77; acc *= 5; st = 1; } else { acc = acc * 7 + i; i++; j--; }
    }
  }'''),
    # The loop that counts is tried first and given up after its first jump: nothing may bind that jump later.
    'count_given_up_not_and': (f'''
partial def go(m: MutBytes, j: u64, k: u64, n: u64, x: u64) : u64 :=
  if j >= n || Bit.add(k, j) > 2199023255551 || Bit.add(Bit.mul(Bit.add(k, j), 8), 8) > byteLen(m) || j > 2199023255551 || Bit.add(Bit.mul(j, 8), 8) > byteLen(m) then x else
  let t := byteGet64(m, Bit.mul(Bit.add(k, j), 8));
  let u := byteGet64(m, Bit.mul(j, 8));
  if !(t < u && u > x) then go(m, j + 1, k, n, Bit.add(Bit.mul(x, 31), u)) else go(m, j + 1, k, n, Bit.xor(x, t))
{MAIN}go(m, 0, Bit.and(p, 3), n, q)''', '''
  u64 k = p & 3, x = q;
  for (u64 j = 0; j < n && (k + j) * 8 + 8 <= m->n; j++) {
    u64 t = load(m, (k + j) * 8), u = load(m, j * 8);
    x = t < u && u > x ? x ^ t : x * 31 + u;
  }
  return x;'''),
    'count_given_up_exit': (f'''
partial def go(m: MutBytes, j: u64, k: u64, n: u64, x: u64) : u64 :=
  if j >= n || Bit.add(k, j) > 2199023255551 || Bit.add(Bit.mul(Bit.add(k, j), 8), 8) > byteLen(m) || j > 2199023255551 || Bit.add(Bit.mul(j, 8), 8) > byteLen(m) then x else
  let t := byteGet64(m, Bit.mul(Bit.add(k, j), 8));
  let u := byteGet64(m, Bit.mul(j, 8));
  if t < u && u > x then Bit.add(t, x) else go(m, j + 1, k, n, Bit.xor(x, t))
{MAIN}go(m, 0, Bit.and(p, 3), n, q)''', '''
  u64 k = p & 3, x = q;
  for (u64 j = 0; j < n && (k + j) * 8 + 8 <= m->n; j++) {
    u64 t = load(m, (k + j) * 8), u = load(m, j * 8);
    if (t < u && u > x) return t + x;
    x ^= t;
  }
  return x;'''),
    # The loop that counts tests only j < n. The loop behind it tests the length again.
    'count_then_test': (f'''
partial def go(m: MutBytes, j: u64, n: u64, x: u64) : u64 :=
  if j >= n || Bit.add(j, 2) > 4096 || Bit.add(Bit.mul(Bit.add(j, 2), 8), 8) > byteLen(m) || j > 2199023255551 || Bit.add(Bit.mul(j, 8), 8) > byteLen(m) then x else
  let u := byteGet64(m, Bit.mul(j, 8));
  let t := byteGet64(m, Bit.mul(Bit.add(j, 2), 8));
  go(m, j + 1, n, Bit.add(Bit.mul(x, 31), Bit.xor(t, u)))
{MAIN}go(m, 0, n, q)''', '''
  u64 x = q;
  for (u64 j = 0; j < n && j * 8 + 24 <= m->n; j++) x = x * 31 + (load(m, j * 8) ^ load(m, j * 8 + 16));
  return x;'''),
    # go needs a fifth slice after four pinned pointers. next reads a different fifth slice.
    'overflow_slice': ('''partial def go(a: Bytes, b: Bytes, c: Bytes, d: Bytes, e: Bytes, k: u64, x: u64, st: u64) : u64 :=
  if k = 0 || byteLen(e) < 8 then x else
  let v := Bit.add(Bit.mul(x, 31), byteGet64(e, 0));
  if st = 0 then go(a, b, c, d, e, k - 1, v, 1)
  else go(a, b, c, d, e, k - 1, Bit.xor(v, 7), 0)
partial def next(a: Bytes, b: Bytes, c: Bytes, d: Bytes, e: Bytes, k: u64, x: u64) : u64 :=
  if k = 0 || byteLen(e) < 8 then x else
  next(a, b, c, d, e, k - 1, Bit.add(x, byteGet64(e, 0)))
''' + MAIN + 'let v := go(a, b, b, a, b, n, p, 0); next(b, a, b, a, a, n, v)', '''
  u64 x = p;
  for (u64 j = 0; b->n >= 8 && j < n; j++) {
    x = x * 31 + load(b, 0);
    if (j & 1) x ^= 7;
  }
  if (a->n >= 8) x += n * load(a, 0);
  return x;'''),
    # The loop keeps both constants in registers, the function behind it has to make its own.
    'constant_of_loop_before': (f'''
partial def go(b: Bytes, i: u64, x: u64, acc: u64) : u64 :=
  if i >= byteLen(b) then Bit.xor(acc, x) else
  let u := byteGet(b, i);
  let v := Bit.xor(Bit.mul(Bit.xor(acc, u), 1099511628211), 81985529216486895);
  if u < 77 then go(b, i + 1, Bit.add(x, 81985529216486895), v)
  else go(b, i + 1, Bit.xor(x, v), Bit.add(Bit.mul(v, 1099511628211), 1))
partial def leaf(x: u64, y: u64) : u64 := Bit.xor(Bit.mul(x, 1099511628211), Bit.xor(y, 81985529216486895))
{MAIN}Bit.add(go(b, 0, p, q), leaf(p, q))''', '''
  u64 x = p, acc = q;
  for (u64 i = 0; i < b->n; i++) {
    u64 u = b->p[i], v = (acc ^ u) * 1099511628211u ^ 81985529216486895u;
    if (u < 77) { x += 81985529216486895u; acc = v; } else { x ^= v; acc = v * 1099511628211u + 1; }
  }
  return (acc ^ x) + (p * 1099511628211u ^ q ^ 81985529216486895u);'''),
    # A new Stat is 112 bytes of the frame that are cleared through a pointer, next to stored parameters.
    'buffer_stat': (f'''
partial def look(x: u64, y: u64, z: u64, w: u64) : u64 :=
  let s := statNew();
  let t := Bit.add(Bit.mul(x, 3), statSize(s));
  let u := Bit.xor(Bit.add(z, statBlocks(s)), Bit.mul(w, 5));
  if statKind(s) = 0 then Bit.add(Bit.mul(t, y), Bit.add(u, statMtime(s))) else Bit.sub(x, t)
{MAIN}
  Bit.add(look(p, q, n, 7), Bit.mul(look(q, n, 11, p), 9))''', '''
  return p * 3 * q + (n ^ 35) + (q * 3 * n + (11 ^ p * 5)) * 9;'''),
    # The last paired zero store uses offset 96 from the Stat pointer.
    # Keep two live parameters at offsets 96 and 104 from SP. A frame
    # reload must distinguish the two bases even at the same offset.
    'buffer_stat_pair': (f'''
partial def look(a: u64, b: u64, c: u64, d: u64, e: u64, f: u64, g: u64, h: u64, x: u64, y: u64) : u64 :=
  let s := statNew();
  let t := Bit.add(Bit.mul(x, 3), statSize(s));
  let u := Bit.xor(y, statBlocks(s));
  Bit.add(Bit.add(t, u), Bit.add(Bit.add(a, b), Bit.add(Bit.add(c, d), Bit.add(Bit.add(e, f), Bit.add(g, h)))))
{MAIN}look(n, 1, 2, 3, 4, 5, 6, 7, p, q)''', '''
  return n + 28 + 3 * p + q;'''),
}

# Each go has already checked byteLen(b) >= 8. The two forms agree there,
# but Bit.sub preserves the comparison that tests an index scaled in a let.
for name in ('scaled_let_bound', 'scaled_let_hoisted', 'scaled_let_other_bound', 'scaled_let_read'):
    source, expected = PROGRAMS[name]
    assert 'byteLen(b) - 8' in source
    PROGRAMS[name + '_word'] = source.replace('byteLen(b) - 8', 'Bit.sub(byteLen(b), 8)'), expected

PROGRAMS |= turned() | bounds()

# Three slices, two counters and two words, with a let that can lose its register.
SHAPE = '''partial def go(a: Bytes, b: Bytes, m: MutBytes, i: u64, n: u64, x: u64, y: u64) : u64 :=
  if n = 0 || byteLen(a) < 80 || i > byteLen(a) - 80 || byteLen(b) < 128 || i > byteLen(b) - 128 || byteLen(m) < 80 || i > byteLen(m) - 80 then Bit.xor(x, Bit.mul(y, 3)) else
  let t := {let};
  {body}
''' + MAIN + 'go(a, b, m, 0, Bit.and(n, 255), Bit.xor(p, q), q)'


def shapes():
    """name -> program: a condition, an arm or a value holds two masks at once."""
    lets = ['byteLen(b)', 'Bit.add(x, y)', 'Bit.and(Bit.add(x, 7), 1023)']
    cheap = ['byteEqMask(b, 35, 64) = 0', 'x > 9', 'Bit.and(y, 1) = 0']
    two = 'Bit.and(byteLtMask(m, i, y), byteLtMask(a, i, x))'
    dear = ['byteEqMask(m, i, 256) != 0', f'{two} != 0', 'byteLtMask(m, i, y) < byteLtMask(a, i, x)']
    late = 'Bit.xor(Bit.xor(byteLtMask(m, i, Bit.add(y, 1)), byteLtMask(a, i, Bit.add(x, n))), Bit.mul(t, 3))'
    step, turn, out = 'go(a, b, m, Bit.add(i, 1), n - 1, t, Bit.xor(y, t))', 'go(a, b, m, i, n - 1, Bit.add(t, 1), x)', 'Bit.xor(t, y)'
    keep = 'go(a, b, m, i, n - 1, v, t)'
    res = {}
    for k, let in enumerate(lets):
        bodies = {}
        for u, c in enumerate(cheap):
            for v, d in enumerate(dear):
                for w, op in enumerate(('&&', '||')):
                    t = f'{u}{v}{w}'
                    bodies |= {f'exit{t}': f'if {c} {op} {d} then {out} else {step}', f'stay{t}': f'if {c} {op} {d} then {step} else {out}',
                               f'turn{t}': f'if {c} {op} {d} then {step} else {turn}', f'value{t}': f'let v := if {c} {op} {d} then t else x; {keep}'}
            bodies |= {f'leave{u}': f'if {c} then {late} else {step}', f'last{u}': f'if {c} then {step} else {late}',
                       f'nested{u}': f'if {c} then (if y > 5 then {late} else {step}) else {turn}', f'arm{u}': f'let v := if {c} then {late} else t; {keep}'}
        for v, d in enumerate(dear):
            more = 't + 1' if k == 2 else 'Bit.add(t, 1)'  # only that t is bounded
            bodies |= {f'plus{v}': f'let v := if {d} then {more} else t; {keep}', f'same{v}': f'let v := if {d} then t else {more}; {keep}',
                       f'pick{v}': f'let v := if {d} then t else x; {keep}'}
        new = 'Bit.xor(byteLtMask(m, i, Bit.add(y, 1)), byteLtMask(a, i, Bit.add(x, n))), Bit.mul(t, 3)'
        for s in 'abm':
            bodies[f'length{s}'] = f'if x > (byteLen({s}) - 8) / 8 then {late} else go(a, b, m, i, n - 1, {new})'
        res |= {f'{name}_{k}': SHAPE.format(let=let, body=body) for name, body in bodies.items()}
    return res


def calls():
    """name -> program: all words and lets are needed after two calls, in arms, with nested and literal arguments."""
    res = {}
    for k in range(1, 8):
        words = [f'x{i}' for i in range(k)]
        for count in range(1, 7):
            lets = [f's{i}' for i in range((k + count) % 5 + 1)]
            pool = words + lets
            text = ''.join(f'  let {s} := Bit.xor(Bit.mul({words[i * 3 % k]}, {2 * i + 3}), n);\n' for i, s in enumerate(lets))
            back, forth = ([pool[(start + step * i) % len(pool)] for i in range(count)] for start, step in ((k - 1, -1), (1, 1)))
            nested = [f'mix2(v, {lets[-1]})', *pool[::-1], '9', *pool][:count]
            rest = 'w'
            for x in pool[::-1]:
                rest = f'Bit.add(Bit.mul({rest}, 31), {x})'
            turn = [f'Bit.add({words[(i + 1) % k]}, {[*pool, "v", "w"][(5 * i + count) % (len(pool) + 2)]})' for i in range(k)]
            turn[-1] = f'Bit.xor({turn[-1]}, {rest})'
            out = 'n'
            for x in words:
                out = f'Bit.add(Bit.mul({out}, 31), {x})'
            res[f'calls_{k}_{count}'] = f"""{MIX}partial def go(n: u64, {', '.join(f'{x}: u64' for x in words)}) : u64 :=
  if n = 0 then {out} else
{text}  let v := if Bit.and({lets[-1]}, 1) = 0 then mix{count}({', '.join(back)}) else mix{count}({', '.join(forth)});
  let w := if v < {lets[0]} then mix{count}({', '.join(nested)}) else Bit.xor(v, {words[-1]});
  go(n - 1, {', '.join(turn)})
{MAIN}go(Bit.and(n, 15), {', '.join(['p', 'q', '3', 'Bit.xor(p, q)', '1', 'Bit.and(q, 255)', '0'][:k])})"""
        # Loops inside the loop: two after each other, the second with one in its argument. They call behind a name, and
        # all words are read only when they are done. A loop that calls must not be written in place of its call.
        for place in ['guard', 'step', 'end', 'start']:
            put = {place: 'Bit.xor(c, mix6(x, c, i, 1, 2, 3))'}
            res[f'calls_in_{place}_{k}'] = f"""{MIX}partial def turn(c: u64, i: u64, x: u64) : u64 :=
  if i >= 4 || c = {put.get('guard', '7')} then {put.get('end', 'x')} else turn(c, i + 1, {put.get('step', 'Bit.add(Bit.mul(x, 31), i)')})
partial def go(n: u64, {', '.join(f'{x}: u64' for x in words)}) : u64 :=
  if n = 0 || n > 15 then {out} else
  let v := turn({'Bit.xor(n, mix6(n, 1, n, 2, n, 3))' if place == 'start' else 'n'}, 0, n);
  let w := turn(v, 1, turn(n, 2, v));
  go(n - 1, {', '.join(f'Bit.add({words[(i + 1) % k]}, Bit.xor(w, {words[i]}))' for i in range(k))})
{MAIN}go(Bit.and(n, 15), {', '.join(['p', 'q', '3', 'Bit.xor(p, q)', '1', 'Bit.and(q, 255)', '0'][:k])})"""
    return res


DRIVER = r'''
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>
typedef uint64_t u64;
typedef struct { uint8_t *p; u64 n; } Slice;
typedef struct { u64 v, ok; } Res;
static double D(u64 x) { double d; memcpy(&d, &x, 8); return d; }
static u64 U(double d) { u64 x; memcpy(&x, &d, 8); return x; }
static u64 load(const Slice *s, u64 i) { u64 x; memcpy(&x, s->p + i, 8); return x; }
static u64 ctz(u64 x) { u64 k = 0; while (k < 64 && !(x >> k & 1)) k++; return k; }
static u64 mask(const Slice *s, u64 i, int lt, u64 c) {
  u64 m = 0;
  for (int j = 0; j < 64; j++) if (lt ? s->p[i + j] < c : s->p[i + j] == c) m |= (u64)1 << j;
  return m;
}
static u64 far(u64 x, u64 y, u64 z) {
  if (x == 987654321) { x = y; y = 987654321; }
  if (x == 987654321) return 0;
  u64 acc = z;
  for (u64 k = 3; k; k--) {
    u64 s = x * 2147483647 ^ y * 1023;
    if (s & 1) { acc = acc * 5 + x * 2147483647 + y * 1023; x += s; } else { acc = acc * 5 - x * 2147483647; x += y; y += 3; }
  }
  return acc + z * 7;
}
static u64 poke(const Slice *m, u64 i, u64 x) {
  if (m->n < 8 || i > m->n - 8) return x;
  x *= 2147483647; memcpy(m->p + i, &x, 8);
  return x ^ 77;
}
static u64 tree(const Slice *m, u64 n, u64 x) {
  if (n < 2) return x + n;
  if (m->n < 64) { u64 l = tree(m, n - 1, x ^ 5); return l ^ tree(m, n - 2, x + n) * 3; }
  u64 i = (x & 7) * 8, l = poke(m, i, x);
  l += tree(m, n - 2, x ^ 5);
  return l - tree(m, n - 1, i + n) * 3;
}
static u64 turn(u64 k, u64 x, u64 acc) {
  for (; k; k--, x++) { double y = D(x & 255 | U(1)) * 3; acc = acc * 3 + ((y + y < 3 ? 7 : y > 3 ? 5 : 6) ^ U(y - y * 0.5)); }
  return acc;
}
// n bytes of zeros that end where a page without access begins. fence(n, p) gives those at p back.
static uint8_t *fence(u64 n, uint8_t *p) {
  size_t page = sysconf(_SC_PAGESIZE), size = (n + page - 1) / page * page;
  if (p) return munmap(p + n - size, size + page) ? abort(), p : 0;
  p = mmap(0, size + page, PROT_NONE, MAP_PRIVATE | MAP_ANON, -1, 0);
  if (p == MAP_FAILED || (size && mprotect(p, size, PROT_READ | PROT_WRITE))) abort();
  return p + size - n;
}
// What byteBuf, byteBufPush64, buffer and the drops call, with the headers that the compiled code reads and writes.
typedef struct { uint8_t *data; u64 len, cap; } Buf;
@ABI@Buf *fire_os_buf_alloc(u64 n) { Buf *b = malloc(sizeof *b); *b = (Buf){fence(n, 0), n, n}; return b; }
@ABI@u64 fire_os_buf_free(Buf *b) { fence(b->cap, b->data); free(b); return 0; }
// This one moves the bytes on every call, so an address from before it is no longer valid.
@ABI@Buf *fire_os_buf_push64(Buf *b, u64 x) {
  uint8_t *p = fence(b->len + 8, 0);
  memcpy(p, b->data, b->len); memcpy(p + b->len, &x, 8); fence(b->cap, b->data);
  *b = (Buf){p, b->len + 8, b->len + 8}; return b;
}
@ABI@u64 *fire_heap_new(u64 n) { u64 *b = (u64 *)fence(16 + n * 8, 0); *b = n; return b; }
@ABI@u64 fire_heap_drop(u64 *b) { fence(16 + *b * 8, (uint8_t *)b); return 0; }
#define ARGS const Slice *a, const Slice *b, const Slice *m, u64 n, u64 p, u64 q, u64 f, u64 g
@FUNCTIONS@
typedef Res (@ABI@*Run)(ARGS);
static const Run run[] = {@TABLE@};
static u64 seed = 88172645463325252ull;
static u64 rnd(void) { seed ^= seed << 13; seed ^= seed >> 7; return seed ^= seed << 17; }
// A Float between 1/8 and 2 with 26 bits, so that the product of two of them is exact: whether x + y * z is rounded
// once, as ARM64 does, or twice, the result is the same. With an argument it has all 53 bits: x64 rounds twice.
// Some are 0, -0 or equal to others.
static u64 digits = 0xF8000000;
static u64 word(void) {
  u64 x = rnd(), few = rnd() % 8;
  return few == 0 ? x & 1ull << 63 : few == 1 ? 0x3FE0000000000000 | (x & 0x8010000000000000) : 0x3FC0000000000000 | (x & (0x803FFFFF00000000 | digits));
}
enum { WORDS = @WORDS@, MOST = WORDS ? 640 : 300 };  // WORDS: slices of such Floats, for loops of n rounds
int main(int argc, char **argv) {
  if (argc > 1) digits = 0xFFFFFFFF;
  static const u64 lens[] = {0, 1, 63, 64, 65, 72, 80, 100, 127, 128, 129, 160, 255, 256, 300}, words[] = {0, 1, 2, 7, 97, 98, 255, 256, 1ull << 63, ~0ull, ~0ull - 6};
  static const u64 rounds[] = {0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 15, 16, 17, 31, 32, 33}, whole[] = {136, 256, 264, 384, 632, 640};
  static const double floats[] = {0, 1, -1, 2, 0.5, 3, 10, -2};
  size_t page = sysconf(_SC_PAGESIZE);
  uint8_t *area[3], data[3][MOST];
  for (int k = 0; k < 3; k++) {
    area[k] = mmap(0, 3 * page, PROT_NONE, MAP_PRIVATE | MAP_ANON, -1, 0);
    if (area[k] == MAP_FAILED || mprotect(area[k] + page, page, PROT_READ | PROT_WRITE)) return 9;
  }
  alarm(120);
  for (int t = 0; t < 48; t++) {
    Slice s[3];
    for (int k = 0; k < 3; k++) {
      s[k].n = !WORDS ? lens[t < 15 ? t : rnd() % 9 + 6] : t < 16 ? whole[rnd() % 6] : t < 32 ? 8 * ((1 + rnd() % 2) * rounds[t % 16] + rnd() % 4) : rnd() % 600;
      s[k].p = area[k] + page + (rnd() % 3 ? page - s[k].n : 0);
      for (int j = 0; WORDS && j < MOST / 8; j++) memcpy(data[k] + j * 8, &(u64){word()}, 8);
      for (int j = 0; !WORDS && j < MOST; j++) data[k][j] = t % 4 == 3 ? 96 + rnd() % 3 : rnd() % 3 ? 94 + rnd() % 8 : rnd() % 100;
    }
    u64 n = t % 5 ? rnd() % 40 : 0, p = rnd() % 3 ? words[rnd() % 11] : rnd() >> rnd() % 64, q = rnd() % 3 ? words[rnd() % 11] : rnd() >> rnd() % 64;
    u64 f = U(floats[rnd() % 8]), g = U(floats[rnd() % 8]);
    if (t % 5 == 0) n = 1;
    if (WORDS) { n = rounds[t % 16]; f = word(); g = word(); }
    for (unsigned k = 0; k < sizeof run / sizeof *run; k++) {
      for (int j = 0; j < 3; j++) { memset(area[j] + page, 0xAA, page); memcpy(s[j].p, data[j], s[j].n); }
      printf("%u %d ", k, t); fflush(stdout);
      Res r = run[k](&s[0], &s[1], &s[2], n, p, q, f, g);
      u64 h = memcmp(s[1].p, data[1], s[1].n);
      for (size_t j = 0; j < 2 * page; j++) h = h * 1099511628211ull + area[j < page ? 0 : 2][page + j % page];
      printf("%016llx %d %016llx\n", (unsigned long long)r.v, (int)r.ok, (unsigned long long)h);
    }
  }
}
'''


def build(firec, work, variant, sources, each=map, words=False):
    """Link the driver with the programs, or with their C form when variant is None. words: see WORDS in the driver."""
    label, target, form, cc, launch, _ = variant or ('c', '', '', ['cc'], [], 0)
    tag, windows = label.split()[0] + target, target == 'windows-x64'
    abi = '__attribute__((ms_abi)) ' if windows else ''
    if variant:
        objs = list(each(lambda k: masks.compile_obj(firec, work, f'{tag}-{k}', sources[k], [f'--{target}', form, f'k_{k}']), range(len(sources))))
        text = '\n'.join(f'extern Res {abi}k_{k}(ARGS);' for k in range(len(sources)))
        for obj in objs if windows else []:
            subprocess.run(['objcopy', '-I', 'pe-x86-64', '-O', 'elf64-x86-64', str(obj)], check=True)
    else:
        objs, text = [], '\n'.join(f'static u64 r_{k}(ARGS) {{{src}\n}}\nstatic Res k_{k}(ARGS) {{ return (Res){{r_{k}(a, b, m, n, p, q, f, g), 1}}; }}'
                                   for k, src in enumerate(sources))
    code = DRIVER.replace('@FUNCTIONS@', text).replace('@ABI@', abi).replace('@WORDS@', str(int(words))).replace('@TABLE@', ', '.join(f'k_{k}' for k in range(len(sources))))
    if form == '--system':  # there a program returns one word
        code = code.replace('u64 v, ok;', 'u64 v;').replace('(int)r.ok', '1')
    c, exe = work / f'{tag}.c', work / tag
    c.write_text(code)
    # Fire rounds every operation on its own, so C must not fuse them.
    subprocess.run([*cc, '-std=gnu11', '-O1', '-ffp-contract=off', '-Wall', '-Werror', '-Wno-unused-function', '-Wno-parentheses', *(['-Wl,-z,noexecstack'] if windows else []),
                    str(c), *map(str, objs), '-o', str(exe), '-lm'], check=True)
    return [*launch, str(exe)]


# A call that reads memory without a parameter to show for it. A loop must not take it for a constant.
# Checked programs have no such call.
HOST = ('''
partial def next(k: u64) : u64 := sys_host_next(k)
partial def go(acc: u64) : u64 :=
  let u := next(7);
  if next(u) >= 30 then acc else go(acc * 31 + u)
partial def main(x: u64) : u64 := go(x)''', '''
#include <stdint.h>
static uint64_t count;
uint64_t host_next(uint64_t k) { return ++count + k; }
extern uint64_t host(uint64_t);
int main(void) {
  uint64_t acc = 5, k = 0, got = host(5), all = count;
  for (;;) { uint64_t u = 7 + ++k; if (u + ++k >= 30) break; acc = acc * 31 + u; }
  return got == acc && all == k ? 0 : 1;
}''')

# A bool is the word 0 or 1 everywhere behind the entry, so the entry refuses every other word.
GUARD = ('''
partial def go(t: bool, u: bool, n: u64) : bool := if n = 0 then t = u else go(u, !t, n - 1)
partial def main(t: bool, n: u64) : bool := go(t, true, n)''', '''
#include <stdint.h>
typedef struct { uint64_t v, ok; } Res;
extern Res guard(uint64_t, uint64_t);
int main(void) {
  const uint64_t words[] = {0, 1, 2, 3, 255, 256, 257, 1ull << 32, 1ull << 63, ~0ull};
  for (int k = 0; k < 10; k++) for (uint64_t n = 0; n < 5; n++) {
    uint64_t t = words[k], u = 1, x = t;
    for (uint64_t i = n; i; i--) { uint64_t y = u; u = !x; x = y; }
    Res r = guard(t, n);
    if (r.ok != (t < 2) || (r.ok && r.v != (x == u))) return 1 + k;
  }
  return 0;
}''')


def host_calls(firec, work, variant, name='host'):
    """What is wrong with HOST or GUARD when it is compiled for this variant, or None."""
    form, (text, driver) = (variant[2], GUARD) if name == 'guard' else ('--system', HOST)
    obj = masks.compile_obj(firec, work, name, text, [f'--{variant[1]}', form, name])
    (work / f'{name}.c').write_text(driver)
    subprocess.run([*variant[3], '-O1', str(work / f'{name}.c'), str(obj), '-o', str(work / name)], check=True)
    try:
        code = subprocess.run([*variant[4], str(work / name)], timeout=20).returncode
    except subprocess.TimeoutExpired:
        return f'{name}: no answer in 20 s'
    return f'{name}: exit {code}' if code else None


def difference(cmd, want, names, limit=None):
    """The first call that differs from the expected lines, or None."""
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=limit)
    except subprocess.TimeoutExpired:
        return f'no answer in {limit} s'
    got = res.stdout.splitlines()
    for a, b in zip(got, want):
        if a != b:
            k, t = map(int, b.split()[:2])
            return f'{names[k]} input {t}: got {" ".join(a.split()[2:]) or f"signal {-res.returncode}"} want {" ".join(b.split()[2:])}'
    return None if len(got) == len(want) and res.returncode == 0 else f'exit {res.returncode} after {len(got)} of {len(want)} lines'


def check_frames(objs, windows):
    """(object number, what is wrong) for each function that treats the stack wrong, and the registers that each call saves.
    Wrong are a call at an RSP that is no multiple of 16, a POP of another register than was pushed, a return at another
    depth than the entry had, and a write to a register that a callee must preserve and that was not saved."""
    out = subprocess.run(['objdump', '-d', '--no-show-raw-insn', '-M', 'intel', *map(str, objs)], capture_output=True, text=True, check=True).stdout
    keep = {n: r for r in ['rbx', 'rbp', 'r12', 'r13', 'r14'] + ['rsi', 'rdi'] * windows
            for n in ([r, f'{r}d', f'{r}w', f'{r}b'] if r[1].isdigit() else [r, 'e' + r[1:], r[1:], 'bl' if r == 'rbx' else r[1:] + 'l'])}
    reads = {'cmp', 'test', 'push', 'call', 'bt', 'mul', 'div', 'idiv', 'cmpxchg'}
    bad, calls = [], {}
    for number, text in enumerate(out.split('file format')[1:]):
        code = [(int(a, 16), op, args.strip()) for a, op, args in re.findall(r'^ *([0-9a-f]+):\s+(\S+)(.*)$', text, re.M)]
        at = {a: k for k, (a, _, _) in enumerate(code)}
        target = [int(m[1], 16) if op[0] in 'jc' and (m := re.match(r'(?:0x)?([0-9a-f]+)\b', args)) else None for _, op, args in code]
        # A call of the next instruction still waits for its relocation.
        starts = {int(a, 16) for a in re.findall(r'^([0-9a-f]+) <', text, re.M)} | {
            t for t, (_, op, _), (after, _, _) in zip(target, code, code[1:]) if op == 'call' and t != after}
        for start in starts & at.keys():
            seen, todo, saved, written = {}, [(at[start], (), 0)], {'rsp'}, {}
            while todo:
                k, stack, frame = todo.pop()
                while k < len(code):
                    pc, op, args = code[k]
                    if k in seen:
                        if seen[k] != stack:
                            bad.append((number, f'{pc:x} is reached with {seen[k]} and with {stack}'))
                        break
                    seen[k] = stack
                    first = args.split(',')[0]
                    if op == 'push':
                        stack += (first, 8),
                        saved |= {first} - written.keys()
                    elif op in ('pop', 'add') and (op == 'pop' or first == 'rsp'):
                        # Arguments go through the stack to their registers, which are saved below them.
                        moves = op == 'pop' and stack and stack[-1][0] and (first, 8) in stack[:-1]
                        if not stack or not moves and stack[-1] != ((first, 8) if op == 'pop' else ('', int(args.split(',')[1], 0))):
                            bad.append((number, f'{pc:x}: {op} {args} after {stack[-3:]}'))
                            break
                        stack = stack[:-1]
                    elif op == 'sub' and first == 'rsp':
                        stack += ('', int(args.split(',')[1], 0)),
                    elif args == 'rbp,rsp':
                        frame = len(stack)
                    elif op == 'leave':
                        stack = stack[:frame - 1]
                    elif op == 'call':
                        calls.setdefault(number, []).append([r for r, _ in stack if r and r not in keep])
                        if sum(n for _, n in stack) % 16 != 8:
                            bad.append((number, f'{pc:x}: call with {stack}'))
                    elif op == 'ret' and stack:
                        bad.append((number, f'{pc:x}: return with {stack}'))
                    elif op == 'mov' and (m := re.match(r'QWORD PTR \[rsp\S*\],(\w+)$', args)):
                        saved |= {m[1]} - written.keys()
                    elif op not in reads and op[0] != 'j':
                        for r in args.split(',')[:1 + (op == 'xchg')]:
                            written.setdefault(keep.get(r), pc)
                        if windows and re.match(r'[xy]mm([6-9]|1[0-5])\b', args) and not op.startswith(('movups', 'movaps', 'movdq')):
                            bad.append((number, f'{pc:x}: {op} {args}'))
                    if op[0] == 'j' and target[k] in at:
                        todo.append((at[target[k]], stack, frame))
                    if op in ('jmp', 'ret', 'ud2', 'hlt'):
                        break
                    k += 1
            bad += [(number, f'{pc:x}: writes {r}, which is not saved') for r, pc in written.items() if r and r not in saved]
    return bad, calls


def passes(firec, work, variant, names):
    """Whether the compiler did what makes these programs fast."""
    if variant[2] != '--lib':
        return None
    form = [f'--{variant[1]}', '--lib', 'k']
    for name in names:
        if f'{name} by hand' in names:
            a, b = (masks.compile_obj(firec, work, 'pair', PROGRAMS[n][0], form).read_bytes() for n in (name, f'{name} by hand'))
            if a != b:
                return f'{name}: the arms are not turned round'
    if 'bound_registers' in names and variant[1] == 'linux-arm64':
        code = masks.compile_obj(firec, work, 'bounds', PROGRAMS['bound_registers'][0], form).read_bytes()
        found = sum(int.from_bytes(code[k:k + 4], 'little') & 0xFFFFFC00 == 0xD1002000 for k in range(0, len(code) - 3, 4))
        return f'bound_registers: {found} times SUB of 8' if found else None
    return None


def trouble(firec, work, variant, sources, want, names, limit=None):
    """What is wrong with the programs when they are compiled for this variant, or None."""
    cmd = build(firec, work, variant, sources)
    bad = difference(cmd, want, names, limit) or passes(firec, work, variant, names)
    if bad or sys.platform != 'linux' or not variant[1].startswith(('linux-x64', 'windows-x64')) or variant[2] != '--lib' or not shutil.which('objdump'):
        return bad
    frames, calls = check_frames([work / f'{variant[0].split()[0]}{variant[1]}-{k}.o' for k in range(len(names))], variant[1] == 'windows-x64')
    if frames:
        return f'{names[frames[0][0]]}: {frames[0][1]}'
    if 'call_saves_live' in names and variant[1] != 'windows-x64':  # which has no calls in register loops
        saved = sorted(len(regs) for regs in calls[names.index('call_saves_live')] if regs)  # in far, and in go
        return None if saved == [1, 4] else f'call_saves_live: the calls save {saved} registers'
    return None


WORDWISE = 'linux-x64-v3', 'native macos-arm64'  # what scans the bits of a word at once
# (file, text, text without the fix, variant that must fail, program that shows it)
MUTATIONS = [
    ('loop.fire', ';let v:=if ce(229)<16 then 16 else ce(229);if z=32', ';let v:=1;if z=32', 'linux-arm64', 'mask_parked'),
    ('loop.fire', ';let v:=if ce(229)<16 then 16 else ce(229);if z=32', ';let v:=0;if z=32', 'linux-arm64', 'mask_in_float_index'),
    ('loop.fire', '5)else 0;let l:=if ce(185)=g+1 then Cl', '5)else 0;let l:=if(!c||w!=8)&&ce(185)=g+1 then Cl', 'linux-arm64', 'store_after_load'),
    ('loop.fire', 'else if q!=0&&eD(o)=qG(q)then(let', 'else if false then(let', 'linux-arm64', 'scaled_let_bound'),
    ('loop.fire', ' if q!=0&&eD(o)=qG(q)then(let', ' if q!=0 then(let', 'linux-arm64', 'scaled_let_hoisted'),
    # An earlier `i > (byteLen(s) - 8) / 8` taken as an answer to the test of o.
    ('loop.fire', '168)))||loopSZ(e', '168)))||(let a:=lOb(e);let q:=if a=0 then 0 else lRB(a);q!=0&&ce(166)=qG(q)+1)||loopSZ(e', 'linux-arm64', 'scaled_let_other_bound'),
    ('loop.fire', 'ce(i)!=5||lRr(e3(e),e)then 0 else', 'ce(i)!=5 then 0 else', 'linux-arm64', 'scaled_let_read'),
    ('loop.fire', '=let a:=if r>=19&&r=ce(184)+1 then Cl(216)+On(268)else 0;if r>=', '=let a:=0;if r>=', 'linux-arm64', 'row_pointer_temporary'),
    ('loop.fire', 'if ce(188)!=0&&ce(189)=b+1 then', 'if ce(189)=b+1 then', 'linux-arm64', 'row_pointer_word'),
    ('loop.fire', 'let pk:=(h=16||h=17)&&ce(277)=1;if g=11', 'let pk:=h=16||h=17;if g=11', 'linux-arm64', 'index_in_temporary'),
    ('loop.fire', 'lSb2(e,d,8,pc(),0)then ', 'lSb2(e,d,8,b,0)then ', 'linux-arm64', 'saved_once'),
    ('loop.fire', ' 0;if ce(215)=e then r else ', ' 0;if ce(215)!=0 then r else ', 'linux-arm64', 'store_in_value'),
    ('loop.fire', ' 0;if ce(215)=e then r else ', ' 0;if ce(215)!=0 then r else ', 'linux-arm64', 'store_in_index'),
    ('loop.fire', 'loKP(v)+(if ce(192)=v+1 then Cl(192)else 0)+(if ce', 'loKP(v)+(0)+(if ce', 'linux-arm64', 'tested_then_replaced'),
    ('loop.fire', 'b):=let a:=if ce(189)=b+1 then Cl(188)else 0;let c:=if ce', 'b):=let c:=if ce', 'linux-arm64', 'address_of_replaced'),
    ('loop.fire', ' 0 else Cl(188);let c:=', ' 0 else 0;let c:=', 'linux-arm64', 'address_after_or'),
    ('loop.fire', ';let c:=if lGe(s+7,216,2)then 0 else Cl(216);AB(190', ';let c:=0;AB(190', 'linux-arm64', 'second_address_after_or'),
    ('loop.fire', '(185,5)+Cl(216)+Cl(217)+lIx(0)', '(185,5)+lIx(0)', 'linux-arm64', 'inlined_over_addresses'),
    ('loop.fire', 'else 0)+(if ce(166)=v+1 then Cl(166)else 0)', 'else 0)+(0)', 'linux-arm64', 'step_of_replaced'),
    ('xloop.fire', '248);let b:=Cl(248);if!xlET(u', '248);let b:=0;if!xlET(u', 'native', 'count_given_up_not_and'),
    ('xloop.fire', '248);let b:=Cl(248);if!xlET(e2', '248);let b:=0;if!xlET(e2', 'native', 'count_given_up_exit'),
    ('xloop.fire', ';let a:=Cl(248);if xlET', ';let a:=0;if xlET', 'native', 'count_given_up_exit'),
    ('loop.fire', ';let z:=Cl(286);if w||!', ';let z:=0;if w||!', 'linux-arm64', 'constant_of_loop_before'),
    ('bytebuf.fire', 'ce(d)=8||lFt(d))then 32', 'ce(d)=8||ce(d)=127)then 32', 'linux-arm64', 'compare_in_float_index'),
    ('xloop.fire', ';let Q:=xD(o);let B:', ';let Q:=ce(259);let B:', 'native', 'buffer_value_if'),
    ('loop.fire', 'e2(e);if e!=e6(d)||ce(c)!', 'e2(e);if r>=16||ce(c)!', 'linux-arm64', 'bit_scan_guard'),
    ('loop.fire', 'c)!=20||e2(lUf(e2(c)))!=j||(ce(l)!=', 'c)!=20||(ce(l)!=', 'linux-arm64', 'bit_scan_bound'),
    ('loop.fire', 'Le(tu,p)&&Le(su,p)then lBa', 'Le(su,p)then lBa', 'arm64', 'bit_scan_xor'),
    ('loop.fire', 'if cR>=8||cR=v then', 'if cR>=8 then', 'arm64', 'bit_scan_moving'),
    ('xloop.fire', 'if ce(c)=5&&e7(c)=p then XA', 'if ce(c)=138||ce(c)=5&&e7(c)=p then XA', 'linux-x64-v3', 'bit_scan_xor'),
    ('xloop.fire', 'v<16&&v!=p&&xlBt', 'v<16&&xlBt', 'linux-x64-v3', 'bit_scan_moving'),
    ('loop.fire', 'then(if lInc(ya,p)&&lInc(na,p)then lBa', 'then(if true then lBa', 'linux-arm64', 'bit_scan_step'),
    ('xloop.fire', '=5 then e7(e)!=r', '=5 then k=1||e7(e)!=r', 'native', 'bit_byte'),
    ('xloop.fire', 'loSP(j,f)&&loSP(xlS3(e5(e2(g))),f)then j else', 'loSP(j,f)then j else', 'native', 'bit_set_from'),
    ('xloop.fire', ' let a:=xa(aT(p,i),i);if a', ' let a:=aT(p,i);if a', 'native', 'moved_mod'),
    ('xloop.fire', '(let a:=xa(aT(loLo(e2(p)),i),i);if ', '(let a:=aT(loLo(e2(p)),i);if ', 'native', 'moved_mod_sum'),
    ('xloop.fire', ')),xN(i,a),1);if b=32 then', ')),xN(i,a),0);if b=32 then', 'native', 'moved_mod_sum'),
    ('xloop.fire', 'ce(q)=5&&xL(q)<16&&s!=32 then', 'ce(q)=5&&s!=32 then', 'native', 'moved_mod_once'),
    # A call in an arm: argument order, saved registers, parked products, Float registers, facts.
    ('loop.fire', ' a:=if v<i then aE', ' a:=if v>99 then aE', 'linux-arm64', 'call_swaps'),
    ('loop.fire', '|(i>7&&i<r)||(j=', '|(i>7&&i+2<r)||(j=', 'linux-arm64', 'call_between'),
    ('loop.fire', ' a:=if i<ce(262)', ' a:=if i+2<ce(262)', 'linux-arm64', 'call_swaps'),
    ('loop.fire', '>7&&i<r)||(j=8&&ce(226)+ce(190)!=0)then eI', '>7&&i<r)then eI', 'linux-arm64', 'call_keeps_product'),
    ('loop.fire', ' d:=if r%2=1&&r<18 then aH', ' d:=if r=99 then aH', 'linux-arm64', 'call_between'),
    ('loop.fire', ')+lpIz()+(if ce(194)=1 then fmIm(4,ce(193))else 0);r', ')+lpIz();r', 'linux-arm64', 'call_keeps_constant'),
    ('loop.fire', '280)!=0||ce(229)!=16||!lCx(a,r', '280)!=0||!lCx(a,r', 'linux-arm64', 'call_keeps_float'),
    ('bytebuf.fire', 'e)=127||(ce(e)=6&&e7(e)!=0)||lFt(e5(e', 'e)=127||lFt(e5(e', 'linux-arm64', 'call_in_float_index'),
    # x64: the search for a call in a loop ends at the first name, so a loop with a call is written in its place.
    ('xloop.fire', ':=ce(e);(c<6||(c!=6||e7(e)=0&&a4())&&xlNE(e2(e))&&xlNE(e3(e))&&xlNE(e4(e)))&&xlNE', ':=ce(e);c<6||(c!=6||e7(e)=0&&a4())&&xlNE(e2(e))&&xlNE(e3(e))&&xlNE(e4(e))&&xlNE', 'native', 'calls_in'),
    # x64: one register less is saved (rax, rcx, rdi, r8, r10, r11), then each kind of value that needs one.
    ('xloop.fire', '&&r<6)||!xlNd(r)', '&&r<6)||r=0||!xlNd(r)', 'native', 'calls_'),
    ('xloop.fire', '&&r<6)||!xlNd(r)', '&&r<6)||r=1||!xlNd(r)', 'native', 'calls_'),
    ('xloop.fire', '&&r<6)||!xlNd(r)', '&&r<6)||r=7||!xlNd(r)', 'native', 'calls_'),
    ('xloop.fire', '&&r<6)||!xlNd(r)', '&&r<6)||r=8||!xlNd(r)', 'native', 'calls_'),
    ('xloop.fire', '&&r<6)||!xlNd(r)', '&&r<6)||r=10||!xlNd(r)', 'native', 'calls_'),
    ('xloop.fire', '&&r<6)||!xlNd(r)', '&&r<6)||r=11||!xlNd(r)', 'native', 'calls_'),
    ('xloop.fire', '):bool:=xlM(r)||r=ce(265', '):bool:=r=ce(265', 'native', 'call_deep'),
    ('xloop.fire', 'r)%2=1&&(xlPR(0,r)||Xi(ce(241),r)))', 'r)%2=1&&Xi(ce(241),r))', 'native', 'call_swaps'),
    ('xloop.fire', 'r)%2=1&&(xlPR(0,r)||Xi(ce(241),r)))', 'r)%2=1&&xlPR(0,r))', 'native', 'call_many'),
    # A register that need not be saved, and a call at the wrong RSP.
    # A let before the test whose call reads memory without a parameter: it is not the same in every round.
    ('xloop.fire', '),e2(d))&&A7(e2(e),d,0,99)||(ce(246', '),e2(d))||(ce(246', 'system', 'host'),
    # Bools: another word than 0 and 1, let in or made, both sides of && at once, and the wrong branch.
    ('slice.fire', 'let e:=a7(1);Z3(a,a9', 'let e:=a7(3);Z3(a,a9', 'native', 'guard'),
    ('xloop.fire', '=2 then 1 else 0', '=2 then 3 else 0', 'native', 'bool_calls'),
    # Arguments: a move over a source, no other name after XCHG, a literal over a source.
    ('xloop.fire', '135,d,s)+xlSw(h,d,s)else aF', '135,d,s)+put(a+13,d)else aF', 'native', 'calls_'),
    # The prologue saves what the loop writes: temporaries, pins, stacked parameters on Windows.
    ('xloop.fire', '(241),r)||Xk(230,r)*0!=0', '(241),r)', 'native', 'calls_'),
    ('xloop.fire', 'xlP(r)%2=1||XK(r))then xlP', 'xlP(r)%2=1)then xlP', 'native', 'call_behind_let'),
    ('xloop.fire', 'xAOf(i))+Xk(230,d);let b:=', 'xAOf(i));let b:=', 'windows-x64', 'calls_'),
    ('xloop.fire', ':=if n>=(if aP()then 6 else 16)then 32 ', ':=if n>=16 then 32 ', 'windows-x64', 'const_pressure'),
    # The general path: where a branch lands, free registers, order, two roundings, old parameters.
    ('scalar.fire', 'if pc()=e||pc()=ce(209)then 0 else', 'if pc()=e then 0 else', 'linux-arm64', 'general_merge'),
    ('frame.fire', 'then aW(e,r)else aB(e,r);let b:', 'then aW(e,8)else aB(e,8);let b:', 'linux-arm64', 'general_many'),
    ('frame.fire', '|(!a&&cgAll(e))then', '|(!a&&cgOK(e))then', 'linux-arm64', 'general_order'),
    ('generate.fire', '32;(if w=(o!=15||!z)then 1627389952', '32;(if w then 1627389952', 'linux-arm64', 'general_tests'),
    ('arm.fire', 'wordAt(a):=if a>=pc()then 0 else let f:=ce', 'wordAt(a):=let f:=ce', 'linux-arm64', 'first_branch'),
    ('frame.fire', ';let b:=cD(n,h);let c:=', ';let b:=false;let c:=', 'linux-arm64', 'general_rotate'),
    ('frame.fire', 'ce(e)=5&&(b6(e)=h||cD(loSO(e,8),h)))||cD', 'ce(e)=5&&b6(e)=h)||cD', 'linux-arm64', 'general_scaled'),
    ('frame.fire', 'else h);let d:=cgTail(e2(p),n,i+1);if b&&!k then cgMo(h,cgArg(i))else 0', 'else h);if b&&!k then cgMo(h,cgArg(i))+cgTail(e2(p),n,i+1)else cgTail(e2(p),n,i+1)', 'linux-arm64', 'general_rotate'),
    ('frame.fire', 'if b then cgArg(i)else h);let d:=cgTail(e2(p),n,i+1);if b&&!k then cgMo(h,cgArg(i))else 0',
     'if b then 16384+i else h);let d:=cgTail(e2(p),n,i+1);if b&&!k then aH(i,h)else 0', 'arm64', 'general_tail_'),
    # Constants: the fields of a mask, equal halves, operands that change places, and registers of their own.
    ('arm.fire', 's*2048)+(s-r)%s*65536+k', 's*2048)+r*65536+k', 'linux-arm64', 'const_masks'),
    ('arm.fire', '65536-s*2048)+(s-r)%', '65536-s*1024)+(s-r)%', 'linux-arm64', 'const_masks'),
    ('arm.fire', ':=if s>2&&a%p=a/p then maskSize', ':=if s>2 then maskSize', 'linux-arm64', 'const_masks'),
    ('arm.fire', 'd=4&&e>3&&g=a/4294967296 then(let', 'd=4&&e>3 then(let', 'linux-arm64', 'const_registers'),
    ('loop.fire', '<139||op=142||op=144)&&ce(a0', '<139||op>141)&&ce(a0', 'linux-arm64', 'const_masks'),
    ('loop.fire', 'else 28)+lKz(ce(286)))else if', 'else 28))else if', 'linux-arm64', 'const_registers'),
    ('loop.fire', 'put(b+3,r+1);lKy(r+', 'put(b+3,r);lKy(r+', 'linux-arm64', 'const_pressure'),
    ('loop.fire', ',bb,10+(t-17)/2)&', ',bb,10+(h-17)/2)&', 'linux-arm64', 'const_call'),
    # Bounds: each length has its own, SUB comes before the loop, and only for a slice that stays.
    ('loop.fire', ' ce(n)=v&&e4(n)=b then(let', ' ce(n)=v then(let', 'linux-arm64', 'bound_registers'),
    ('loop.fire', 'let b:=if r=0||e4(n)=0 then 0 ', 'let b:=if true then 0 ', 'linux-arm64', 'bound_widths'),
    ('loop.fire', '&&c<8&&lPk(e6(d),d,c)&&AC(e6(d)', '&&c<8&&AC(e6(d)', 'linux-arm64', 'bound_moves'),
    ('loop.fire', '288)=0||(b=0&&(maskImm', '288)=0||b!=0||(b=0&&(maskImm', 'linux-arm64', 'bound_registers'),
    # Arms that change places: opposites of comparisons, && for ||, whole conditions only, both architectures.
    ('fold.fire', '31 else 37)-o)else', '31 else 36)-o)else', 'native', 'turned_'),
    ('fold.fire', '17 then 31 else 37', '17 then 32 else 37', 'native', 'turned_'),
    ('fold.fire', '20 then 43 else if', '20 then o+o else if', 'native', 'turned_'),
    ('fold.fire', 'c,false)&&swI(c,true)then put', 'c,false)then put', 'native', 'turned_'),
    ('fold.fire', 'true)then put(e+3,b)+put(e+4,a)else 0;swL', 'true)then 0 else 0;swL', 'native', 'turned_'),
    ('fold.fire', '(b,d)&&(swG(c)||(swM(a', '(b,d)&&(false||(swM(a', 'native', 'turned_'),
    ('fold.fire', 'swG(c)||(swM(a,d)&&!swM(b', 'swG(c)||(false&&!swM(b', 'native', 'turned_'),
    ('fold.fire', '31 else 37)-o)else', '31 else 36)-o)else', 'linux-arm64', 'turned_'),
    ('fold.fire', '17 then 31 else 37', '17 then 32 else 37', 'linux-arm64', 'turned_'),
    ('fold.fire', '20 then 43 else if', '20 then o+o else if', 'linux-arm64', 'turned_'),
    ('fold.fire', 'c,false)&&swI(c,true)then put', 'c,false)then put', 'linux-arm64', 'turned_'),
    ('fold.fire', 'true)then put(e+3,b)+put(e+4,a)else 0;swL', 'true)then 0 else 0;swL', 'linux-arm64', 'turned_'),
    ('fold.fire', '(b,d)&&(swG(c)||(swM(a', '(b,d)&&(false||(swM(a', 'linux-arm64', 'turned_'),
    ('fold.fire', 'swG(c)||(swM(a,d)&&!swM(b', 'swG(c)||(false&&!swM(b', 'linux-arm64', 'turned_'),
    # Two instructions as one: conditions after a compare with zero, fields, and amounts modulo 64.
    ('arm.fire', 'if c%16=1||c%16=8 then 3036676096', 'if c%16=1 then 3036676096', 'linux-arm64', 'fuse_branches'),
    ('arm.fire', '1409286160&&c%8<2&&w/1024=3948544', '1409286160&&w/1024=3948544', 'linux-arm64', 'fuse_branches'),
    ('loop.fire', '*65536+(if s+g>63 then 63 else s+g-1)*1024+ar', '*65536+(s+g-1)%64*1024+ar', 'linux-arm64', 'fuse_fields'),
    ('loop.fire', 'e2(b)))!=63 then b ', 'e2(b)))!=31 then b ', 'linux-arm64', 'fuse_fields'),
    # A slot that is still in a register: not behind a label, a write to that register or a call.
    ('object.fire', 'An(a,b):=let l:=put(209,pc());if a>=pc', 'An(a,b):=if a>=pc', 'linux-arm64', 'general_merge'),
    ('arm.fire', 'a<3 then(let r:=slotReg(p-1,s,k-1);if r=t then 32 else r)else 32', 'a<3 then slotReg(p-1,s,k-1)else 32', 'linux-arm64', 'general_many'),
    ('arm.fire', 'if w=0||((a=84||', 'if w=0||w/67108864=37||((a=84||', 'linux-arm64', 'general_order'),
    ('arm.fire', '4177593312||q/32%32!=0 then 65536', '4177593312 then 65536', 'linux-arm64', 'buffer_stat'),
    ('arm.fire', '32768 then c/1024%32 else if', '32768 then t else if', 'linux-arm64', 'buffer_args'),
    # An operand stays in the register that holds its slot, and the next register lies above it.
    ('frame.fire', ';aZ(if k&&q<r then r-1 else if k then q else r)', ';aZ(if k then r-1 else r)', 'linux-arm64', 'general_many'),
    # The buffer, the index and the value of a ByteBuf store in registers of their own, and its header words.
    ('loop.fire', ';let t:=aU(r,s);if s=32', ';let t:=r;if s=32', 'linux-arm64', 'buffer_words'),
    ('loop.fire', 'aB(e5(b),if k<4096 then t else aU(t,i));if x=32', 'aB(e5(b),t);if x=32', 'linux-arm64', 'buffer_bytes'),
    ('loop.fire', '(e)else op-85)*1024+s', '(e)else 1)*1024+s', 'linux-arm64', 'buffer_header'),
    # A block that is still in vector registers: same slice, index and registers, and nothing in between that writes them.
    ('loop.fire', ');if p<q||p<ce(209)then false', ');if p<q then false', 'linux-arm64', 'block_merged'),
    ('loop.fire', 'else(k=0||(k=1&&t!=ce(n)%32&&t!=ce(n)/32)||(k=2&&', 'else(k=0||k=1||(k=2&&', 'linux-arm64', 'block_index'),
    ('loop.fire', '5&&ce(n)=s+i*32&&e1(n)=', '5&&ce(n)/32=i&&e1(n)=', 'linux-arm64', 'block_shared'),
    ('loop.fire', 'let lb:=lTop();let jl', 'let lb:=pc();let jl', 'linux-arm64', 'block_inner'),
    ('arm.fire', '4194304%4=1)||(a%64', '4194304%4<2)||(a%64', 'linux-arm64', 'block_stored'),
    ('arm.fire', 'if w=0||((a=84||', 'if w=0||w/67108864=37||((a=84||', 'linux-arm64', 'block_call'),
    ('xloop.fire', '=12 then xlId(e5(o),b,o)else 0', '=12 then b else 0', 'native', 'bit_store_byte'),
    ('xloop.fire', '&&loSP(xlS3(e5(e2(g))),f)then j', 'then j', 'native', 'bit_set_from'),
    ('xloop.fire', 'xlDivMod(e,i,true))else let a:=xa(aT(p,i),i);', 'xlDivMod(e,i,true))else let a:=aT(p,i);', 'native', 'moved_mod'),
    ('xloop.fire', 'let a:=xa(aT(loLo(e2(p)),i),i);', 'let a:=aT(loLo(e2(p)),i);', 'native', 'moved_mod_sum'),
    ('xloop.fire', 'loLo(e3(p)),xN(i,a),1)', 'loLo(e3(p)),xN(i,a),0)', 'native', 'moved_mod_sum'),
    ('xloop.fire', 'if n>=(if aP()then 6 else 16)then', 'if n>=16 then', 'windows-x64', 'const_pressure'),
    ('xloop.fire', 'if g>=16||xlFd(g)then 32', 'if g>=16||xlM(g)||xlPR(0,g)||ce(283)/xlP(g)%2=1 then 32', 'native', 'let_in_pinned_register'),
    ('xloop.fire', 'ce(282)=0&&W0=e&&xlBW(e,d)', 'ce(282)=0&&xlBW(e,d)', 'linux-x64-v3', 'bit_scan'),
    ('xloop.fire', 'if lNx(c,p)&&lNx(d,p)then', 'if true then', 'linux-x64-v3', 'bit_scan_step'),
    ('loop.fire', '||!loSP(e2(b),j)', '', 'linux-arm64', 'bit_scan_shift'),
    ('loop.fire', '||e2(lUf(ce(e2(g)+5)))!=j', '', 'linux-arm64', 'bit_scan_index'),
    ('loop.fire', '||e2(lUf(e2(c)))!=j', '', 'linux-arm64', 'bit_scan_bound'),
    ('xloop.fire', 'let ov:=aF(g,i);', '', 'linux-x64-v3', 'bit_scan_end'),
    ('loop.fire', '(lCi(e)&&lCe(e,ce(168)))||', '(lCi(e)&&ce(168)!=0)||(let a:=lOb(e);let q:=if a=0 then 0 else lRB(a);q!=0&&ce(166)=lRf(q)+1)||', 'linux-arm64', 'scaled_let_other_bound'),
    ('bytebuf.fire', '||lFt(d))then 32', '||ce(d)=127)then 32', 'linux-arm64', 'compare_in_float_index'),
    ('bytebuf.fire', 'let g:=loSO(d,8);let h:=aB(if g!=0 then g else d,aU(r,c));if h=32 then 32 else let f:=loPt(b,c);', 'let g:=loSO(d,8);let f:=loPt(b,c);let h:=aB(if g!=0 then g else d,aU(r,c));if h=32 then 32 else ', 'linux-arm64', 'mask_in_compared_load'),
    ('xloop.fire', 'if!(foQu(c,true)&&foQu(d,true))then', 'if false then', 'native', 'compare_order'),
]


# A compiler with either of these clears removed has the other one. Test the two
# single removals as controls before requiring the pair to expose the stale pointer.
ENTRY = ('loop.fire', '+Cl(213)+Cl(226)', '+Cl(226)')
EXIT = ('loop.fire', 'let h:=Cl(213);ok)', 'ok)')


def check_pointer_clears(firec, work, files, target):
    src, expected = PROGRAMS['overflow_slice']
    cmd = build(firec, work, None, [expected])
    lines = subprocess.run(cmd, capture_output=True, text=True, check=True).stdout.splitlines()
    assert len(lines) == 48
    file, old, new = ENTRY
    both = files | {file: files[file].replace(old, new)}
    for sources, change in [(files, ENTRY), (files, EXIT), (both, EXIT)]:
        mutant = masks.mutant(firec, work, sources, *change)
        bad = trouble(mutant, work, target, [src], lines, ['overflow_slice'], 20)
        if sources is both:
            assert bad, 'cell 213 survived two missing clears unnoticed'
            print(f'CAUGHT {target[0]} cell 213 survives into next: {bad}', flush=True)
        else:
            assert not bad, f'cell 213 needs {change[1]} even with the other clear: {bad}'


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--firec', type=Path, default=masks.DEFAULT_FIREC)
    parser.add_argument('--mutations', action='store_true', help='also check that each fix is needed')
    parser.add_argument('--first', type=int, default=0, help='number of the first mutation to run')
    args = parser.parse_args()
    firec = args.firec.resolve()
    masks.check_mutations([*MUTATIONS, ENTRY, EXIT])
    (ROOT / '.fire-build').mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT / '.fire-build', prefix='fire-loop-registers-') as td:
        work = Path(td)
        todo = list(masks.variants())
        systems = [v for v in todo if v[2] == '--system']
        todo = [v for v in todo if v[2] != '--system']
        host = todo[0][1]
        guarded = [v for v in todo if v[1].startswith(host.split('-')[0]) and v[2].startswith('--lib')]
        sets = {'programs': ({n: s for n, (s, _) in PROGRAMS.items()}, None)}
        # Only x64 has a reference without register loops.
        reference = next(v for v in todo if v[0].startswith('reference'))
        if host.endswith('x64'):
            sets |= {'shapes': (shapes(), reference), 'calls': (calls(), reference)}
        else:
            print('SKIP shapes and calls (need an x64 host for the reference)')
        want = {}
        for kind, (programs, ref) in sets.items():
            sources = [c for _, c in PROGRAMS.values()] if ref is None else list(programs.values())
            lines = subprocess.run(build(firec, work, ref, sources), capture_output=True, text=True, check=True).stdout.splitlines()
            assert len(lines) == 48 * len(programs), kind
            want[kind] = lines
            for v in todo:
                if v is not ref:
                    bad = trouble(firec, work, v, list(programs.values()), lines, list(programs))
                    assert bad is None, f'{v[0]}: {bad}'
                    print(f'PASS {v[0]}: {len(programs)} {kind}, {len(lines)} calls', flush=True)
        for v in systems:
            bad = host_calls(firec, work, v)
            assert bad is None, f'{v[0]}: {bad}'
            print(f'PASS {v[0]}: calls of the host in a loop', flush=True)
        for v in guarded:
            bad = host_calls(firec, work, v, 'guard')
            assert bad is None, f'{v[0]}: {bad}'
            print(f'PASS {v[0]}: only 0 and 1 are bools at the entry', flush=True)
        if args.mutations:
            files = {p.name: p.read_text() for p in sorted((ROOT / 'bootstrap').glob('*.fire'))}
            for v in todo:
                if v[2] == '--lib' and v[1].endswith('arm64'):
                    check_pointer_clears(firec, work, files, v)
            missed = 0
            for file, old, new, where, name in MUTATIONS[args.first:]:
                if name in ('host', 'guard'):
                    broken = masks.mutant(firec, work, files, file, old, new)
                    for v in (systems if name == 'host' else [v for v in guarded if v[1].endswith('x64')]) if host.endswith('x64') else []:
                        bad = host_calls(broken, work, v, name)
                        missed += not bad
                        print(f'{"CAUGHT" if bad else "NOT CAUGHT"} {v[0]} {file}: {old!r} -> {new!r}: {bad}', flush=True)
                    continue
                kind = next((k for k, (programs, _) in sets.items() if any(n.startswith(name) for n in programs)), 'shapes')
                # Match the code generator, independent of the runner label.
                # Linux ARM64 may be native or under qemu. The 'native'
                # cases exercise the x64 generator and its shape oracle.
                if where == 'arm64':
                    run = [v for v in todo if v[2] == '--lib' and v[1].endswith('arm64')]
                elif where == 'native':
                    run = [v for v in todo if v[2] == '--lib' and v[1] == host and host.endswith('x64')]
                else:
                    run = [v for v in todo if v[2] == '--lib' and v[1] == where]
                if not run or kind not in sets:
                    print(f'SKIP mutation in {file} ({where} cannot run here)')
                    continue
                if run[0][1] == 'linux-x64':  # linux-x64-v3 has other scans, masks and ctz in the same loops
                    run = run[:1] + [v for v in todo if v[1] == 'linux-x64-v3' and v[2] == '--lib']
                broken = masks.mutant(firec, work, files, file, old, new)
                picked = [k for k, n in enumerate(sets[kind][0]) if n.startswith(name)]
                assert picked, f'no program is called {name}'
                names, sources = list(sets[kind][0]), list(sets[kind][0].values())
                lines = [' '.join([str(picked.index(int(x.split()[0]))), *x.split()[1:]]) for x in want[kind] if int(x.split()[0]) in picked]
                for v in run:
                    try:
                        bad = trouble(broken, work, v, [sources[k] for k in picked], lines, [names[k] for k in picked], 20)
                    except masks.CompilerCrash as e:
                        bad = str(e)
                    missed += not bad
                    print(f'{"CAUGHT" if bad else "NOT CAUGHT"} {v[0]} {file}: {old!r} -> {new!r}: {bad}', flush=True)
            assert not missed, f'{missed} mutations went unnoticed'
    print('OK live values in register loops')
    return 0


if __name__ == '__main__':
    sys.exit(main())
