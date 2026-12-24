#!/usr/bin/env python3
"""Byte scans, byte masks and byte counts against byte-by-byte C.

One C driver holds the reference and calls the same Fire kernels compiled as
  native       --lib            (x64 SSE2 or ARM64 NEON)
  linux-x64-v3 --lib            (AVX2, when the CPU has it; also --system)
  reference    --lib-reference  (no vector loops)
  system       --system and --system-scalar (rtByte scans; that dialect has no slices)
  linux-arm64  --lib, run by qemu when the host has it
  windows-x64  --lib, called with ms_abi on an x64 Linux host (needs objcopy)
Slices end right before a guard page or start right after one, take every
length 0..300 and every alignment 0..63, and the bytes around them are hits, so
a read outside the slice faults or changes the answer. After every call of a v3
kernel the driver also reads XINUSE: the upper halves of the vector registers must be
clean, or the SSE code that follows would run many times slower.

The chain kernels hold several scans, masks and counts in one program, in functions that
follow each other and are called one after the other: an OR scan before and after each
other kind, two OR scans with different literals, and a chain of ten.

The mask kernels cover byteEqMask and byteLtMask in functions without a loop, in
register loops with a byte from a parameter, from a literal and from a load, with
several slices, with live words and floats around them, and the usual loop that
stores the position of every set bit. The count kernels run byteCount over every range
of short slices and over slices of up to 40,000 hits, where a byte lane would wrap
after 255. REJECT and ACCEPT are programs for the
prover: every block and range needs a bounds proof, a count is at most the length of
its range, and neither can stand in a contract.

Random loops mix masks, ctz, Bit operations, loads and conditions with up to four
state words and four lets. Half of them also count, call functions that scan or count,
and use Float values. They must give the same words as --lib-reference.

--mutations also builds compilers with one guard broken each and requires that
the driver fails on them.
"""
from pathlib import Path
import argparse
import platform
import random
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_FIREC = ROOT / '.fire-build/firec'

# name -> (kind in the driver, source). Kinds share one argument list there.
KERNELS = {
    'find': ('S1', '''
partial def scan(b: Bytes, i: u64, stop: u64, c: u64) : u64 :=
  if i >= stop || i >= byteLen(b) then stop else
  if byteGet(b, i) = c then i else scan(b, i + 1, stop, c)
partial def main(b: Bytes, i: u64, stop: u64, c: u64) : u64 := scan(b, i, stop, c)
'''),
    'find_len': ('S1L', '''
partial def scan(b: Bytes, i: u64, c: u64) : u64 :=
  if i >= byteLen(b) then byteLen(b) else
  let x := byteGet(b, i);
  if x = c then i else scan(b, i + 1, c)
partial def main(b: Bytes, i: u64, c: u64) : u64 := scan(b, i, c)
'''),
    'find_order': ('S1M', '''
partial def scan(c: u64, stop: u64, b: Bytes, i: u64) : u64 :=
  if i >= stop || i >= byteLen(b) then 18446744073709551615 else
  if byteGet(b, i) = c then i else scan(c, stop, b, i + 1)
partial def main(b: Bytes, i: u64, stop: u64, c: u64) : u64 := scan(c, stop, b, i)
'''),
    'find_bool': ('S1B', '''
partial def scan(b: Bytes, i: u64, stop: u64, c: u64) : bool :=
  if i >= stop || i >= byteLen(b) then false else
  if byteGet(b, i) = c then true else scan(b, i + 1, stop, c)
partial def main(b: Bytes, i: u64, stop: u64, c: u64) : u64 := if scan(b, i, stop, c) then 1 else 0
'''),
    'either': ('S2', '''
partial def scan(b: Bytes, i: u64, stop: u64, c: u64, d: u64) : u64 :=
  if i >= stop || i >= byteLen(b) then stop else
  if byteGet(b, i) = c || byteGet(b, i) = d then i else scan(b, i + 1, stop, c, d)
partial def main(b: Bytes, i: u64, stop: u64, c: u64, d: u64) : u64 := scan(b, i, stop, c, d)
'''),
    'either_len': ('S2L', '''
partial def scan(b: Bytes, i: u64, c: u64, d: u64) : u64 :=
  if i >= byteLen(b) then byteLen(b) else
  let x := byteGet(b, i);
  if x = c || x = d then i else scan(b, i + 1, c, d)
partial def main(b: Bytes, i: u64, c: u64, d: u64) : u64 := scan(b, i, c, d)
'''),
    'find2': ('S3', '''
partial def scan(b: Bytes, i: u64, stop: u64, delta: u64, c: u64, d: u64) : u64 :=
  if i >= stop || i >= byteLen(b) || delta >= byteLen(b) - i then stop else
  if byteGet(b, i) = c && byteGet(b, i + delta) = d then i else scan(b, i + 1, stop, delta, c, d)
partial def main(b: Bytes, i: u64, stop: u64, delta: u64, c: u64, d: u64) : u64 :=
  scan(b, i, stop, delta, c, d)
'''),
    'find2_len': ('S3L', '''
partial def scan(b: Bytes, i: u64, delta: u64, c: u64, d: u64) : u64 :=
  if i >= byteLen(b) || delta >= byteLen(b) - i then byteLen(b) else
  if byteGet(b, i) = c && byteGet(b, i + delta) = d then i else scan(b, i + 1, delta, c, d)
partial def main(b: Bytes, i: u64, delta: u64, c: u64, d: u64) : u64 := scan(b, i, delta, c, d)
'''),
}
# The pair scan with bits that are set in both bytes first, as (first, second); None is a side without them.
# Different masks have no vector form. 255 turns every byte into 255.
ORS = {'or': (32, 32), 'or_low': (8, 8), 'or_all': (255, 255), 'or_top': (128, 128), 'or_two': (32, 8), 'or_first': (32, None), 'or_second': (None, 32)}
for name, masks in ORS.items():
    left, right = (x if m is None else f'Bit.or({x}, {m})' for x, m in zip(('byteGet(b, i)', 'byteGet(b, i + delta)'), masks))
    # the first one is asked for bytes with these bits, the others for any
    c, d = (f'Bit.or({x}, 32)' if name == 'or' else x for x in 'cd')
    KERNELS[f'find2_{name}'] = (f'S3{name}', f'''
partial def scan(b: Bytes, i: u64, stop: u64, delta: u64, c: u64, d: u64) : u64 :=
  if i >= stop || i >= byteLen(b) || delta >= byteLen(b) - i then stop else
  if {left} = c && {right} = d then i else scan(b, i + 1, stop, delta, c, d)
partial def main(b: Bytes, i: u64, stop: u64, delta: u64, c: u64, d: u64) : u64 := scan(b, i, stop, delta, {c}, {d})
''')
KERNELS['find2_or_len'] = ('S3or_len', '''
partial def scan(b: Bytes, i: u64, delta: u64, c: u64, d: u64) : u64 :=
  if i >= byteLen(b) || delta >= byteLen(b) - i then byteLen(b) else
  if Bit.or(byteGet(b, i), 32) = c && Bit.or(byteGet(b, i + delta), 32) = d then i else scan(b, i + 1, delta, c, d)
partial def main(b: Bytes, i: u64, delta: u64, c: u64, d: u64) : u64 := scan(b, i, delta, Bit.or(c, 32), Bit.or(d, 32))
''')

def pair_scan(name, m):
    x, y = (f if m is None else f'Bit.or({f}, {m})' for f in ('byteGet(b, i)', 'byteGet(b, i + delta)'))
    return f'''
partial def {name}(b: Bytes, i: u64, stop: u64, delta: u64, c: u64, d: u64) : u64 :=
  if i >= stop || i >= byteLen(b) || delta >= byteLen(b) - i then stop else
  if {x} = c && {y} = d then i else {name}(b, i + 1, stop, delta, c, d)'''


# Several scans in one program: what one of them sets, in the compiler or in a register, must not reach the next.
# name -> (source of a function, a call that starts at I, the reference)
STEPS = {
    'pair': (pair_scan('pair', None), 'pair(b, I, stop, delta, c, d)', 'ref_scan(s, I, stop, 3, c, d, delta, stop)'),
    'or32': (pair_scan('or32', 32), 'or32(b, I, stop, delta, Bit.or(c, 32), Bit.or(d, 32))', 'ref_or(s, I, stop, c | 32, d | 32, delta, 32, 32, stop)'),
    'or1': (pair_scan('or1', 1), 'or1(b, I, stop, delta, Bit.or(c, 1), Bit.or(d, 1))', 'ref_or(s, I, stop, c | 1, d | 1, delta, 1, 1, stop)'),
    'one': ('''
partial def one(b: Bytes, i: u64, stop: u64, c: u64) : u64 :=
  if i >= stop || i >= byteLen(b) then stop else
  if byteGet(b, i) = c then i else one(b, i + 1, stop, c)''', 'one(b, I, stop, c)', 'ref_scan(s, I, stop, 1, c, 0, 0, stop)'),
    'either': ('''
partial def either(b: Bytes, i: u64, stop: u64, c: u64, d: u64) : u64 :=
  if i >= stop || i >= byteLen(b) then stop else
  if byteGet(b, i) = c || byteGet(b, i) = d then i else either(b, i + 1, stop, c, d)''', 'either(b, I, stop, c, d)', 'ref_scan(s, I, stop, 2, c, d, 0, stop)'),
    'mask': ('''
def mask(b: Bytes, i: u64, c: u64) : u64 :=
  if byteLen(b) < 64 || i > byteLen(b) - 64 then 7 else Bit.xor(byteEqMask(b, i, c), byteLtMask(b, i, 88))''', 'mask(b, I, c)', 'ref_step_mask(s, I, c)'),
    'loop': ('''
partial def loop(b: Bytes, i: u64, c: u64, a: u64) : u64 :=
  if byteLen(b) < 64 || i > byteLen(b) - 64 then a else
  loop(b, i + 64, c, Bit.add(Bit.mul(a, 31), Bit.xor(byteEqMask(b, i, 88), byteEqMask(b, i, c))))''', 'loop(b, I, c, 1)', 'ref_step_loop(s, I, c)'),
    'count': ('''
def count(b: Bytes, i: u64, stop: u64, c: u64) : u64 :=
  if i <= stop && stop <= byteLen(b) then byteCount(b, i, stop, c) else 7''', 'count(b, I, stop, c)', 'ref_step_count(s, I, stop, c)'),
}
CHAINS = [('or32', x) for x in STEPS if x != 'or32'] + [(x, 'or32') for x in ('pair', 'one', 'loop')] + [
    ('or1', 'or32'), ('one', 'or1', 'loop', 'pair', 'or32', 'either', 'count', 'or1', 'mask', 'pair')]
CHAIN_REFS = {}
for chain in CHAINS:
    name = '_then_'.join(chain) if len(chain) == 2 else 'chain'
    # A step that comes twice is two functions. The calls run in the order of the functions and then back, and the last
    # ones start where the first scan stopped.
    parts = [[t.replace(f'{x}(', f'{x}_{k}(') for t in STEPS[x][:2]] + [STEPS[x][2]] for k, x in enumerate(chain)]
    runs = [(k, 'i') for k in range(len(chain))] + [(k, 'v0') for k in reversed(range(len(chain)))]
    lets = [f'  let v{n} := {parts[k][1].replace("I", at)};\n' for n, (k, at) in enumerate(runs)]
    total = 'v0'
    for n in range(1, len(runs)):
        total = f'Bit.add(Bit.mul({total}, 31), v{n})'
    KERNELS[name] = (f'Q{name}', ''.join(x[0] for x in parts) + f'''
partial def main(b: Bytes, i: u64, stop: u64, delta: u64, c: u64, d: u64) : u64 :=
{"".join(lets)}  {total}
''')
    CHAIN_REFS[f'Q{name}'] = '({ u64 v0 = ' + parts[0][2].replace('I', 'i') + ', t = v0; ' + ' '.join(
        f't = t * 31 + {parts[k][2].replace("I", at)};' for k, at in runs[1:]) + ' t; })'

HAS_BLOCK = 'requires byteLen(b) >= 64 && i <= byteLen(b) - 64'
DONE = 'byteLen(b) < 64 || i > byteLen(b) - 64'
WIDE = (0, 1, 10, 32, 127, 128, 255, 256, 511, 2**63, 2**64 - 1)


def fold(b, c):
    return f'Bit.xor(byteEqMask({b}, i, {c}), Bit.mul(byteLtMask({b}, i, {c}), 3))'


# name -> (C parameters after the slice, arguments, ok, reference, source)
MASKS = {
    'eq': ('u64,u64', 'i, c', 'has(s, i)', 'ref_mask(s, i, 0, c)',
           f'def main(b: Bytes, i: u64, c: u64) : u64 {HAS_BLOCK} := byteEqMask(b, i, c)\n'),
    'lt': ('u64,u64', 'i, c', 'has(s, i)', 'ref_mask(s, i, 1, c)',
           f'def main(b: Bytes, i: u64, c: u64) : u64 {HAS_BLOCK} := byteLtMask(b, i, c)\n'),
    'eq_mut': ('u64,u64', 'i, c', 'has(s, i)', 'ref_mask(s, i, 0, c)',
               f'def main(b: MutBytes, i: u64, c: u64) : u64 {HAS_BLOCK} := byteEqMask(b, i, c)\n'),
    'lt_mut': ('u64,u64', 'i, c', 'has(s, i)', 'ref_mask(s, i, 1, c)',
               f'def main(b: MutBytes, i: u64, c: u64) : u64 {HAS_BLOCK} := byteLtMask(b, i, c)\n'),
    'lit_flat': ('u64', 'i', 'has(s, i)', 'ref_mask(s, i, 0, 10) ^ 3 * ref_mask(s, i, 1, 300)',
                 f'def main(b: Bytes, i: u64) : u64 {HAS_BLOCK} :=\n'
                 '  Bit.xor(byteEqMask(b, i, 10), Bit.mul(byteLtMask(b, i, 300), 3))\n'),
    'fold': ('u64', 'c', '1', 'ref_fold(s, 64, c)', f'''
partial def go(b: Bytes, i: u64, c: u64, a: u64) : u64 :=
  if {DONE} then a else
  go(b, i + 64, c, Bit.add(Bit.mul(a, 31), {fold('b', 'c')}))
partial def main(b: Bytes, c: u64) : u64 := go(b, 0, c, 0)
'''),
    # Any index, and the slice is not the first parameter.
    'fold_each': ('u64', 'c', '1', 'ref_fold(s, 17, c)', f'''
partial def go(c: u64, a: u64, i: u64, b: MutBytes) : u64 :=
  if {DONE} then a else
  go(c, Bit.add(Bit.mul(a, 31), {fold('b', 'c')}), i + 17, b)
partial def main(b: MutBytes, c: u64) : u64 := go(c, 0, 0, b)
'''),
    'three': ('u64', 'c', '1', 'ref_three(s, c)', f'''
partial def go(x: Bytes, y: Bytes, b: Bytes, i: u64, c: u64, a: u64) : u64 :=
  if byteLen(x) < 64 || i > byteLen(x) - 64 || byteLen(y) < 64 || i > byteLen(y) - 64 || {DONE} then a else
  let p := byteEqMask(x, i, c);
  let q := byteLtMask(y, i, c);
  go(x, y, b, i + 64, c, Bit.add(Bit.mul(a, 31), Bit.xor(p, Bit.xor(Bit.mul(q, 3), Bit.mul(byteEqMask(b, i, 88), 5)))))
partial def main(b: Bytes, c: u64) : u64 := go(b, b, b, 0, c, 0)
'''),
    # Index and byte are computed, so they need registers of their own.
    'computed': ('u64', 'c', '1', 'ref_computed(s, c)', f'''
partial def go(b: Bytes, i: u64, c: u64, a: u64) : u64 :=
  if {DONE} then a else
  go(b, i + 17, c, Bit.add(Bit.mul(a, 31), Bit.xor(byteEqMask(b, Bit.and(i, {2**64 - 16}), Bit.add(c, 1)),
    Bit.xor(Bit.mul(byteLtMask(b, Bit.and(i, {2**64 - 8}), Bit.xor(c, 1)), 3), Bit.mul(byteEqMask(b, Bit.and(i, {2**64 - 4}), 88), 5)))))
partial def main(b: Bytes, c: u64) : u64 := go(b, 0, c, 0)
'''),
    # Words and floats stay live across the masks; one byte comes from a mask.
    'pressure': ('u64,u64', 'c, d', '1', 'ref_pressure(s, c, d)', f'''
partial def go(b: Bytes, i: u64, c: u64, d: u64, a: u64, x: u64) : u64 :=
  if {DONE} then Bit.xor(a, x) else
  let p := byteEqMask(b, i, c);
  let q := byteLtMask(b, i, d);
  let r := byteEqMask(b, i, 88);
  let t := byteGet(b, i + 63);
  let y := Float.add(Float.mul(x, 4602678819172646912), 4607182418800017408);
  let z := byteLtMask(b, i, Bit.and(p, 255));
  go(b, i + 64, c, d, Bit.add(Bit.mul(a, 31), Bit.xor(Bit.xor(p, Bit.mul(q, 3)),
    Bit.xor(Bit.mul(r, 5), Bit.add(Bit.mul(z, 7), t)))), y)
partial def main(b: Bytes, c: u64, d: u64) : u64 := go(b, 0, c, d, 0, 0)
'''),
    # ctz of masks, 64 for an empty one, and of every shift of a word down to 0.
    'ctz': ('u64,u64', 'c, d', '1', 'ref_ctz(s, c, d)', f'''
partial def go(b: Bytes, i: u64, c: u64, a: u64) : u64 :=
  if {DONE} then a else go(b, i + 17, c, Bit.add(Bit.mul(a, 65), ctz(byteEqMask(b, i, c))))
partial def shifts(w: u64, n: u64, a: u64) : u64 :=
  if n = 0 then a else shifts(Bit.add(w, w), n - 1, Bit.add(Bit.mul(a, 65), ctz(w)))
partial def main(b: Bytes, c: u64, d: u64) : u64 := Bit.xor(go(b, 0, c, 0), shifts(d, 66, 0))
'''),
    # ctz and a shift by a variable, which needs rcx, in a function that stays in registers without a
    # loop and is too large to be copied. rcx holds x for the System V ABI and p for the Windows one.
    'ctz_call': ('u64,u64', 'c, d', '1', 'ref_ctz_call(c, d)', '''
def low(p: u64, q: u64, r: u64, x: u64) : u64 := ''' + 'Bit.add(' * 9 + 'Bit.shr(x, Bit.and(q, 63))' + ''.join(
    f', {t})' for t in ['ctz(x)', 'Bit.shl(p, Bit.and(r, 63))', 'ctz(p)', *(f'ctz(Bit.shl(x, {k}))' for k in range(1, 5)), 'p', 'x']) + '''
partial def main(b: Bytes, c: u64, d: u64) : u64 := low(c, d, c, Bit.shl(d, 61))
'''),
    # A mask that needs the register of t, which an earlier argument already names.
    'spill': ('u64,u64', 'c, d', '1', 'ref_spill(s, c, d)', f'''
partial def go(x: u64, z: u64, n: u64, i: u64, b: Bytes, w: u64, y: u64) : u64 :=
  if n = 0 || {DONE} then w else
  let t := 255;
  if 8 < z then go(i + 14, x, n - 1, i + 64, b, i + 18, n) else
  go(9, w, n - 1, i + 64, b, t, Bit.shl(Bit.sub(t, 1), Bit.and(byteEqMask(b, i, 4294967295), 63)))
partial def main(b: Bytes, c: u64, d: u64) : u64 := go(d, 7, 99, 0, b, c, Bit.xor(c, d))
'''),
    # 1 << k where only one register is left for the result and for k.
    'one_shl': ('u64,u64', 'c, d', '1', 'ref_one_shl(s, c, d)', f'''
partial def go(b: Bytes, z: u64, w: u64, x: u64, i: u64, n: u64, y: u64) : u64 :=
  if n = 0 || {DONE} then x else
  let t := y;
  let v := x;
  go(b, w, 127, t, i + 1, n - 1, Bit.shl(1, 16))
partial def main(b: Bytes, c: u64, d: u64) : u64 := go(b, 7, c, d, 0, 99, Bit.xor(c, d))
'''),
    # The set bits of each mask, counted as docs/language.md shows.
    'count': ('u64', 'c', '1', 'ref_count(s, c)', f'''
partial def go(b: Bytes, i: u64, c: u64, n: u64) : u64 :=
  if {DONE} then n else
  let m := byteEqMask(b, i, c);
  let p := Bit.sub(m, Bit.and(Bit.shr(m, 1), {0x5555555555555555}));
  let q := Bit.add(Bit.and(p, {0x3333333333333333}), Bit.and(Bit.shr(p, 2), {0x3333333333333333}));
  let r := Bit.and(Bit.add(q, Bit.shr(q, 4)), {0x0F0F0F0F0F0F0F0F});
  go(b, i + 64, c, Bit.add(n, Bit.shr(Bit.mul(r, {0x0101010101010101}), 56)))
partial def main(b: Bytes, c: u64) : u64 := go(b, 0, c, 0)
'''),
    'first': ('u64', 'c', '1', 'ref_first(s, c)', f'''
partial def go(b: Bytes, i: u64, c: u64) : u64 :=
  if {DONE} then byteLen(b) else
  let m := byteEqMask(b, i, c);
  if m = 0 then go(b, i + 64, c) else i + ctz(m)
partial def main(b: Bytes, c: u64) : u64 := go(b, 0, c)
'''),
    'collect': ('u64,u64,const Slice *', 'c, d, new_out()', '1', 'ref_collect(s, c, d, r.v)', f'''
partial def go(b: Bytes, i: u64, m: u64, c: u64, d: u64, out: MutBytes, n: u64) : u64 :=
  if m = 0 then
    if {DONE} then n else
    go(b, i + 64, Bit.or(byteEqMask(b, i, c), byteEqMask(b, i, d)), c, d, out, n)
  else if byteLen(out) < 8 || n > byteLen(out) - 8 then n else
  let w := byteSet64(out, n, Bit.add(Bit.sub(i, 64), ctz(m)));
  go(b, i, Bit.and(m, Bit.sub(m, 1)), c, d, out, Bit.add(n, 8))
partial def main(b: Bytes, c: u64, d: u64, out: MutBytes) : u64 := go(b, 0, 0, c, d, out, 0)
'''),
    # The same with literals and a second function for the bits of one block.
    'collect_two': ('const Slice *', 'new_out()', '1', 'ref_collect(s, 88, 89, r.v)', f'''
partial def bits(m: u64, at: u64, out: MutBytes, n: u64) : u64 :=
  if m = 0 then n else
  if byteLen(out) < 8 || n > byteLen(out) - 8 then n else
  let w := byteSet64(out, n, Bit.add(at, ctz(m)));
  bits(Bit.and(m, Bit.sub(m, 1)), at, out, Bit.add(n, 8))
partial def blocks(b: Bytes, i: u64, out: MutBytes, n: u64) : u64 :=
  if {DONE} then n else
  blocks(b, i + 64, out, bits(Bit.or(byteEqMask(b, i, 88), byteEqMask(b, i, 89)), i, out, n))
partial def main(b: Bytes, out: MutBytes) : u64 := blocks(b, 0, out, 0)
'''),
    # An owned buffer that grows in the loop: its length and data are registers too.
    'push': ('u64', 'c', '1', 'ref_push(s, c)', f'''
partial def go(out: ByteBuf, b: Bytes, i: u64, c: u64) : ByteBuf :=
  if byteLen(b) < 64 || byteLen(b) + 8 > byteBufCap(out) then out else
  if byteBufLen(out) > byteLen(b) || i > byteLen(b) - 64 then out else
  let w := Bit.xor(byteEqMask(b, i, c), Bit.mul(byteLtMask(b, i, 88), 3));
  let o := byteBufPush64(out, w);
  go(o, b, i + 17, c)
partial def sum(b: Bytes, i: u64, a: u64) : u64 :=
  if byteLen(b) < 8 || i > byteLen(b) - 8 then a else sum(b, i + 8, Bit.add(Bit.mul(a, 31), byteGet64(b, i)))
partial def main(b: Bytes, c: u64) : u64 :=
  let o := go(byteBufReserve(byteBuf(16), 512), b, 0, c);
  sum(byteBufBytes(o), 0, 0)
'''),
}
for wide in WIDE:
    MASKS[f'lit_{wide}'] = ('', '', '1', f'ref_fold(s, 64, {wide}ull)', f'''
partial def go(b: Bytes, i: u64, a: u64) : u64 :=
  if {DONE} then a else go(b, i + 64, Bit.add(Bit.mul(a, 31), {fold('b', wide)}))
partial def main(b: Bytes) : u64 := go(b, 0, 0)
''')

RANGE = 'requires i <= stop && stop <= byteLen(b)'
# name -> (C parameters after the slice, arguments, ok, reference, source), like MASKS
COUNTS = {
    'count_b': ('u64,u64,u64', 'i, stop, c', 'i <= stop && stop <= s->n', 'ref_bytes(s, i, stop, c)',
                f'def main(b: Bytes, i: u64, stop: u64, c: u64) : u64 {RANGE} := byteCount(b, i, stop, c)\n'),
    'count_mut': ('u64,u64,u64', 'i, stop, c', 'i <= stop && stop <= s->n', 'ref_bytes(s, i, stop, c)',
                  f'def main(b: MutBytes, i: u64, stop: u64, c: u64) : u64 {RANGE} := byteCount(b, i, stop, c)\n'),
    'count_lit': ('u64,u64', 'i, stop', 'i <= stop && stop <= s->n', '31 * ref_bytes(s, i, stop, 88)',
                  f'def main(b: Bytes, i: u64, stop: u64) : u64 {RANGE} :=\n'
                  '  Bit.add(Bit.mul(byteCount(b, i, stop, 88), 31), byteCount(b, i, stop, 344))\n'),
    # Counts as operands of each other, with the parameters used again afterwards.
    'count_live': ('u64,u64,u64', 'i, stop, c', 'i <= stop && stop <= s->n',
                   '(31 * ref_bytes(s, i, stop, c) ^ ref_bytes(s, i, stop, c ^ 1)) + 3 * i + 5 * stop + ref_bytes(s, 0, ref_bytes(s, i, stop, c), 97)',
                   f'''def main(b: Bytes, i: u64, stop: u64, c: u64) : u64 {RANGE} :=
  let x := Bit.add(Bit.mul(i, 3), Bit.mul(stop, 5));
  let y := Bit.xor(Bit.mul(byteCount(b, i, stop, c), 31), byteCount(b, i, stop, Bit.xor(c, 1)));
  Bit.add(Bit.add(y, x), byteCount(b, 0, byteCount(b, i, stop, c), 97))
'''),
    # Pieces of 101 bytes, inside a self-tail loop.
    'count_loop': ('u64', 'c', '1', 'ref_pieces(s, c)', '''
partial def go(b: Bytes, i: u64, c: u64, a: u64) : u64 :=
  if i >= byteLen(b) then a else
  let stop := if byteLen(b) - i > 101 then i + 101 else byteLen(b);
  go(b, stop, c, Bit.add(Bit.mul(a, 31), byteCount(b, i, stop, c)))
partial def main(b: Bytes, c: u64) : u64 := go(b, 0, c, 0)
'''),
}

# Programs the checker must refuse, with a part of the message, and must accept.
COUNT = f'def count(b: Bytes, i: u64, stop: u64, c: u64) : u64 {RANGE} := byteCount(b, i, stop, c)\n'
SPAN = 'cannot prove byteCount range i <= stop <= byteLen'
CALL = f'def mask(b: Bytes, i: u64, c: u64) : u64 {HAS_BLOCK} := byteEqMask(b, i, c)\n'
BOUNDS = 'cannot prove byte slice 64-byte block in bounds'
REJECT = {
    'index only below the length': (BOUNDS, 'def main(b: Bytes, i: u64) : u64 requires i < byteLen(b) := byteEqMask(b, i, 1)'),
    'no minimum length': (BOUNDS, 'def main(b: Bytes, i: u64) : u64 requires i <= Bit.sub(byteLen(b), 64) := byteLtMask(b, i, 1)'),
    'one byte short': (BOUNDS, 'def main(b: MutBytes, i: u64) : u64 requires byteLen(b) >= 64 && i <= byteLen(b) - 63 := byteEqMask(b, i, 1)'),
    'contract': ('byte masks and counts cannot be used in contracts or theorems',
                 'def main(b: Bytes) : u64 requires byteLen(b) >= 64 && byteEqMask(b, 0, 1) = 0 := 0'),
    'promise': ('byte masks and counts cannot be used in contracts or theorems',
                'def main(b: Bytes) : u64 requires byteLen(b) >= 64 ensures result = byteLtMask(b, 0, 1) := 0'),
    'theorem': ('byte masks and counts cannot be used in contracts or theorems',
                'theorem t(b: Bytes) : byteLen(b) >= 64 → byteEqMask(b, 0, 1) = byteEqMask(b, 0, 1) := by decide'),
    'words': ('byte masks and counts require Bytes or MutBytes', 'def main(w: Words) : u64 := byteEqMask(w, 0, 1)'),
    # A total def is a function to the prover. Two indices, bytes or masks must
    # not be one unknown word there, or these false statements would be proved.
    'two indices': ('cannot prove', CALL + 'theorem t(b: Bytes, c: u64) : byteLen(b) >= 128 → mask(b, 0, c) = mask(b, 64, c) := by decide'),
    'two bytes': ('cannot prove', CALL + 'theorem t(b: Bytes, c: u64) : byteLen(b) >= 64 → mask(b, 0, c) = mask(b, 0, 7) := by decide'),
    'two slices': ('cannot prove', CALL + 'theorem t(b: Bytes, d: Bytes) : byteLen(b) >= 64 && byteLen(d) >= 64 → mask(b, 0, 7) = mask(d, 0, 7) := by decide'),
    'two masks': ('cannot prove', 'def main(b: Bytes) : u64 requires byteLen(b) >= 64 ensures result = 0 := Bit.xor(byteEqMask(b, 0, 1), byteLtMask(b, 0, 1))'),
    # A store between two masks can change them, so they are two unknown words.
    'store between': ('cannot prove', '''def main(b: MutBytes) : u64 requires byteLen(b) >= 64 ensures result = 0 :=
  let x := byteEqMask(b, 0, 1);
  let w := byteSet(b, 0, Bit.xor(byteGet(b, 0), 1));
  Bit.xor(x, byteEqMask(b, 0, 1))'''),
    'count past the end': (SPAN, 'def main(b: Bytes, i: u64, stop: u64) : u64 requires i <= stop := byteCount(b, i, stop, 1)'),
    'count one past the end': (SPAN, 'def main(b: MutBytes) : u64 requires byteLen(b) < 9 := byteCount(b, 0, byteLen(b) + 1, 1)'),
    'count from behind': (SPAN, 'def main(b: Bytes, i: u64, stop: u64) : u64 requires stop <= byteLen(b) := byteCount(b, i, stop, 1)'),
    'count as an index at the end': ('cannot prove byte slice index < length', 'def main(b: Bytes) : u64 requires byteLen(b) >= 1 := byteGet(b, byteCount(b, 0, byteLen(b), 1))'),
    'count to a stop that wraps': (SPAN, 'def main(b: Bytes, i: u64) : u64 := byteCount(b, Bit.sub(i, 1), i, 1)'),
    'count in a contract': ('byte masks and counts cannot be used in contracts or theorems',
                            'def main(b: Bytes) : u64 ensures result = byteCount(b, 0, byteLen(b), 1) := 0'),
    'count in words': ('byte masks and counts require Bytes or MutBytes', 'def main(w: Words) : u64 := byteCount(w, 0, 0, 1)'),
    'count below the length': ('cannot prove', f'def main(b: Bytes, i: u64, stop: u64) : u64 {RANGE} && i < stop ensures result < stop - i := byteCount(b, i, stop, 1)'),
    'count is not 0': ('cannot prove', f'def main(b: Bytes, i: u64, stop: u64) : u64 {RANGE} ensures result = 0 := byteCount(b, i, stop, 1)'),
    # The lengths of these ranges allow both counts to be 1, so only the ranges tell them apart.
    'two ranges': ('cannot prove', COUNT + 'theorem t(b: Bytes, c: u64) : byteLen(b) >= 9 && count(b, 0, 8, c) = 1 → count(b, 0, 9, c) = 1 := by decide'),
    'two starts': ('cannot prove', COUNT + 'theorem t(b: Bytes, c: u64) : byteLen(b) >= 9 && count(b, 1, 9, c) = 1 → count(b, 0, 9, c) = 1 := by decide'),
    'two counted bytes': ('cannot prove', COUNT + 'theorem t(b: Bytes, c: u64) : byteLen(b) >= 9 → count(b, 0, 9, c) = count(b, 0, 9, 7) := by decide'),
    'store between counts': ('cannot prove', '''def main(b: MutBytes) : u64 requires byteLen(b) >= 64 ensures result = 0 :=
  let x := byteCount(b, 0, 9, 1);
  let w := byteSet(b, 0, Bit.xor(byteGet(b, 0), 1));
  Bit.xor(x, byteCount(b, 0, 9, 1))'''),
}
ACCEPT = {
    'the same call': CALL + 'theorem t(b: Bytes, c: u64) : byteLen(b) >= 64 → mask(b, 0, c) = mask(b, 0, c) := by decide',
    'hit in bounds': f'''partial def go(b: Bytes, i: u64) : u64 :=
  if {DONE} then 0 else
  let m := byteEqMask(b, i, 1);
  if m = 0 then go(b, i + 64) else byteGet(b, i + ctz(m))
partial def main(b: Bytes) : u64 := go(b, 0)''',
    'the same count': COUNT + 'theorem t(b: Bytes, c: u64) : byteLen(b) >= 9 → count(b, 0, 9, c) = count(b, 0, 9, c) := by decide',
    'count at most the length': f'def main(b: Bytes, i: u64, stop: u64, c: u64) : u64 {RANGE} ensures result <= stop - i := byteCount(b, i, stop, c)',
    'count of mutable bytes': f'def main(b: MutBytes, i: u64, stop: u64, c: u64) : u64 {RANGE} ensures result <= stop - i := byteCount(b, i, stop, c)',
    'count as an index': 'def main(b: Bytes) : u64 requires byteLen(b) >= 1 := byteGet(b, byteCount(b, 0, byteLen(b) - 1, 1))',
    'own count': 'def byteCount(a: u64, b: u64) : u64 := Bit.xor(a, b)\ntheorem t(a: u64) : byteCount(a, a) = 0 := by decide',
    'own function of that name': 'def byteEqMask(a: u64, b: u64) : u64 := Bit.xor(a, b)\ntheorem t(a: u64) : byteEqMask(a, a) = 0 := by decide',
}

# Trusted system dialect: no slices, so the same scan over rtByte.
SYSTEM = '''
partial def scan(p: u64, i: u64, stop: u64, c: u64) : u64 :=
  if i >= stop then stop else
  if rtByte(p + i) = c then i else scan(p, i + 1, stop, c)
partial def main(p: u64, i: u64, stop: u64, c: u64) : u64 := scan(p, i, stop, c)
'''

DRIVER = r'''
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>
#ifdef __x86_64__
#include <cpuid.h>
#include <immintrin.h>
#endif
typedef uint64_t u64;
typedef struct { const uint8_t *p; u64 n; } Slice;
typedef struct { u64 v, ok; } Res;
#define MAX ((u64)-1)
static const char *kernel = "none";
static u64 now[8], calls;
static Slice cur;
static void dump(void) {
  fprintf(stderr, " %s(len=%llu align=%llu", kernel, (unsigned long long)cur.n, (unsigned long long)((uintptr_t)cur.p % 64));
  for (int k = 0; k < 6; k++) fprintf(stderr, ", %llu", (unsigned long long)now[k]);
  fprintf(stderr, ")\n");
}
static void fault(int s) { fprintf(stderr, "signal %d in", s); dump(); _exit(3); }
static void bad(u64 got, u64 want) {
  fprintf(stderr, "got %llu want %llu in", (unsigned long long)got, (unsigned long long)want); dump(); _exit(2);
}
/* Is the upper half of a vector register in use (bit 2 of XINUSE)? watch: the CPU can tell. */
static int watch;
#ifdef __x86_64__
__attribute__((target("xsave"))) static int upper(void) { return watch && (_xgetbv(1) & 4); }
__attribute__((target("avx,xsave"))) static void look(void) {
  unsigned a = 0, b = 0, c = 0, d = 0;
  if (!__get_cpuid(1, &a, &b, &c, &d) || !(c >> 27 & c >> 28 & 1)) return;
  if (!__get_cpuid_count(13, 1, &a, &b, &c, &d) || !(a >> 2 & 1)) return;
  watch = 1; _mm256_zeroupper(); watch = !upper();
}
#else
static int upper(void) { return 0; }
static void look(void) {}
#endif
static void clean(void) {
  if (upper()) { fprintf(stderr, "upper halves in use after"); dump(); _exit(2); }
}
/* Two data areas: hi ends at a guard page, lo starts after one. Short slices use ROOM bytes. */
enum { ROOM = 8192, LONG = 45056 };
static uint8_t *lo, *hi_end;
static void setup(void) {
  long page = sysconf(_SC_PAGESIZE); size_t n = (LONG + page - 1) / page * page;
  uint8_t *a = mmap(0, 2 * n + 3 * page, PROT_NONE, MAP_PRIVATE | MAP_ANON, -1, 0);
  if (a == MAP_FAILED) _exit(9);
  lo = a + page; hi_end = a + page + n + page + n;
  if (mprotect(lo, n, PROT_READ | PROT_WRITE) || mprotect(hi_end - n, n, PROT_READ | PROT_WRITE)) _exit(9);
  signal(SIGSEGV, fault); signal(SIGBUS, fault); signal(SIGILL, fault);
}
/* place 0: ends at the guard; 1: starts after one; 2: any alignment, inside. */
static uint8_t *place(int how, u64 len, u64 align) {
  u64 room = len + 640 > ROOM ? LONG : ROOM;
  uint8_t *base = how == 0 ? hi_end - room : lo;
  memset(base, 'X', room);
  return how == 0 ? hi_end - len : how == 1 ? lo : lo + 512 + align;
}
static u64 seed = 88172645463325252ull;
static u64 rnd(void) { seed ^= seed << 13; seed ^= seed >> 7; return seed ^= seed << 17; }

static int hits(const Slice *s, u64 i, int m, u64 c, u64 d, u64 delta) {
  u64 x = s->p[i];
  return m == 1 ? x == c : m == 2 ? x == c || x == d : x == c && s->p[i + delta] == d;
}
/* First i < stop that hits, or none. */
static u64 ref_scan(const Slice *s, u64 i, u64 stop, int m, u64 c, u64 d, u64 delta, u64 none) {
  for (; i < stop && i < s->n && !(m == 3 && delta >= s->n - i); i++) if (hits(s, i, m, c, d, delta)) return i;
  return none;
}
static u64 ref_or(const Slice *s, u64 i, u64 stop, u64 c, u64 d, u64 delta, u64 m, u64 k, u64 none) {
  for (; i < stop && i < s->n && delta < s->n - i; i++) if ((s->p[i] | m) == c && (s->p[i + delta] | k) == d) return i;
  return none;
}
static u64 ref_step_mask(const Slice *s, u64 i, u64 c) {
  u64 m = 0;
  if (s->n < 64 || i > s->n - 64) return 7;
  for (int k = 0; k < 64; k++) m |= (u64)((s->p[i + k] == c) ^ (s->p[i + k] < 88)) << k;
  return m;
}
static u64 ref_step_loop(const Slice *s, u64 i, u64 c) {
  u64 a = 1;
  for (; s->n >= 64 && i <= s->n - 64; i += 64) {
    u64 m = 0;
    for (int k = 0; k < 64; k++) m |= (u64)((s->p[i + k] == 88) ^ (s->p[i + k] == c)) << k;
    a = a * 31 + m;
  }
  return a;
}
static u64 ref_step_count(const Slice *s, u64 i, u64 stop, u64 c) {
  u64 n = 0;
  if (i > stop || stop > s->n) return 7;
  for (; i < stop; i++) n += s->p[i] == c;
  return n;
}
@EXTERN@
static u64 turn;
static void scans(const Slice *s, u64 i, u64 stop, u64 c, u64 d, u64 delta) {
  cur = *s; now[0] = i; now[1] = stop; now[2] = c; now[3] = d; now[4] = delta;
  u64 got, want; turn++;
@SCANS@
}
static void scan_family(int step) {
  static const u64 odd[] = {0, 127, 128, 255, 256, 256 + 'X', MAX, MAX - 255 + 'X'};
  static const u64 deltas[] = {0, 1, 2, 15, 16, 17, 63, 64, 65, MAX, MAX - 1};
  for (int how = 0; how < 2; how++)
    for (u64 len = 0; len <= 300; len += step) {
      uint8_t *p = place(how, len, 0); Slice s = {p, len};
      memset(p, 'a', len);
      for (u64 h = 0; h <= len; h++) {
        if (h < len) p[h] = 'X';
        u64 is[] = {0, h / 2, h, h + 1, len, MAX, MAX - 15}, stops[] = {len, h, h + 1, MAX, 0};
        for (unsigned a = 0; a < 7; a++) for (unsigned b = 0; b < 5; b++) scans(&s, is[a], stops[b], 'X', 'Y', rnd() % 4 ? rnd() % (len + 2) : deltas[rnd() % 11]);
        scans(&s, 0, len, 'Y', 'X', 0);
        if (h < len) p[h] = 'a';
      }
    }
  for (u64 align = 0; align < 64; align++)
    for (u64 len = align % step; len <= 300; len += step) {
      uint8_t *p = place(2, len, align); Slice s = {p, len};
      memset(p, 'a', len);
      for (int k = 0; k < 6; k++) {
        u64 h = len ? rnd() % len : 0;
        if (len && k) p[h] = k & 1 ? 'X' : 'Y';
        for (int t = 0; t < 11; t++) scans(&s, rnd() % (len + 2), t & 1 ? len : rnd() % (len + 80), 'X', 'Y', deltas[t]);
        scans(&s, len > 20 ? len - 1 - rnd() % 20 : 0, len, 'X', 'Y', rnd() % 20);
      }
      for (u64 k = 0; k < len; k++) p[k] = rnd() >> 13;
      for (int t = 0; t < 8; t++) for (int v = 0; v < 8; v++)
        if (t == v || step == 1 || !(rnd() % 4)) scans(&s, rnd() % (len / 4 + 1), len, odd[t], odd[v], rnd() % 9);
      /* the wanted bytes, bytes that differ from them in one bit, and few others */
      for (int t = 0; t < 24; t++) {
        for (u64 k = 0; k < len; k++) { u64 x = rnd() >> 9; p[k] = x % 16 < (u64)t / 3 ? 'X' + (x >> 8 & 1) : ('X' + (x >> 8 & 1)) ^ 1 << (x >> 16) % 8; }
        scans(&s, rnd() % (len / 4 + 1), t & 1 ? len : rnd() % (len + 80), 'X', t & 2 ? 'Y' : 'X', rnd() % 20);
      }
    }
}
static int has(const Slice *s, u64 i) { return s->n >= 64 && i <= s->n - 64; }
static u64 ref_mask(const Slice *s, u64 i, int lt, u64 c) {
  u64 m = 0;
  for (int j = 0; j < 64 && has(s, i); j++) if (lt ? s->p[i + j] < c : s->p[i + j] == c) m |= (u64)1 << j;
  return m;
}
static u64 ref_ct(u64 m) { u64 n = 0; while (n < 64 && !(m >> n & 1)) n++; return n; }
static u64 ref_fold(const Slice *s, u64 step, u64 c) {
  u64 a = 0;
  for (u64 i = 0; has(s, i); i += step) a = a * 31 + (ref_mask(s, i, 0, c) ^ 3 * ref_mask(s, i, 1, c));
  return a;
}
static u64 ref_three(const Slice *s, u64 c) {
  u64 a = 0;
  for (u64 i = 0; has(s, i); i += 64) a = a * 31 + (ref_mask(s, i, 0, c) ^ 3 * ref_mask(s, i, 1, c) ^ 5 * ref_mask(s, i, 0, 88));
  return a;
}
static u64 ref_computed(const Slice *s, u64 c) {
  u64 a = 0;
  for (u64 i = 0; has(s, i); i += 17) a = a * 31 + (ref_mask(s, i & -16, 0, c + 1) ^ 3 * ref_mask(s, i & -8, 1, c ^ 1) ^ 5 * ref_mask(s, i & -4, 0, 88));
  return a;
}
static u64 ref_pressure(const Slice *s, u64 c, u64 d) {
  u64 a = 0, w; double x = 0;
  for (u64 i = 0; has(s, i); i += 64) {
    u64 p = ref_mask(s, i, 0, c), q = ref_mask(s, i, 1, d), r = ref_mask(s, i, 0, 88), z = ref_mask(s, i, 1, p & 255);
    a = a * 31 + (p ^ 3 * q ^ 5 * r ^ (7 * z + s->p[i + 63])); x = x * 0.5 + 1.0;
  }
  memcpy(&w, &x, 8);
  return a ^ w;
}
static u64 ref_push(const Slice *s, u64 c) {
  u64 a = 0;
  for (u64 i = 0; has(s, i); i += 17) a = a * 31 + (ref_mask(s, i, 0, c) ^ 3 * ref_mask(s, i, 1, 88));
  return a;
}
static u64 ref_ctz(const Slice *s, u64 c, u64 d) {
  u64 a = 0, b = 0;
  for (u64 i = 0; has(s, i); i += 17) a = a * 65 + ref_ct(ref_mask(s, i, 0, c));
  for (int k = 0; k < 66; k++, d += d) b = b * 65 + ref_ct(d);
  return a ^ b;
}
static u64 ref_ctz_call(u64 p, u64 q) {
  u64 x = q << 61, n = (x >> (q & 63)) + ref_ct(x) + (p << (p & 63)) + ref_ct(p) + p + x;
  for (int k = 1; k < 5; k++) n += ref_ct(x << k);
  return n;
}
static u64 ref_spill(const Slice *s, u64 c, u64 d) {
  u64 x = d, z = 7, w = c;
  for (u64 i = 0, n = 99; n && has(s, i); i += 64, n--) {
    u64 y = 8 < z; z = y ? x : w; x = y ? i + 14 : 9; w = y ? i + 18 : 255;
  }
  return w;
}
static u64 ref_one_shl(const Slice *s, u64 c, u64 d) {
  u64 x = d, y = c ^ d;
  for (u64 i = 0; has(s, i) && i < 99; i++) { x = y; y = 1 << 16; }
  return x;
}
static u64 ref_count(const Slice *s, u64 c) {
  u64 n = 0;
  for (u64 i = 0; i < s->n / 64 * 64; i++) n += s->p[i] == c;
  return n;
}
static u64 ref_first(const Slice *s, u64 c) {
  for (u64 i = 0; i < s->n / 64 * 64; i++) if (s->p[i] == c) return i;
  return s->n;
}
/* Positions go to out, which can be too small for all of them. */
static u64 outw[320]; static Slice out;
static const Slice *new_out(void) {
  out = (Slice){(uint8_t *)outw, rnd() % 4 ? sizeof outw - 8 : rnd() % 80};
  memset(outw, 0xEE, sizeof outw);
  return &out;
}
static u64 ref_collect(const Slice *s, u64 c, u64 d, u64 got) {
  u64 n = 0;
  for (u64 i = 0; i < s->n / 64 * 64 && out.n >= 8 && n <= out.n - 8; i++)
    if (s->p[i] == c || s->p[i] == d) { if (outw[n / 8] != i) return ~got; n += 8; }
  for (u64 k = n / 8; k < 320; k++) if (outw[k] != 0xEEEEEEEEEEEEEEEEull) return ~got;
  return n;
}
static void masks(const Slice *s, u64 i, u64 c, u64 d) {
  cur = *s; now[0] = i; now[1] = c; now[2] = d; now[3] = now[4] = 0;
@MASKS@
}
static void mask_family(int step) {
  static const u64 odd[] = {0, 1, 10, 88, 127, 128, 254, 255, 256, 257, 256 + 'X', 1ull << 63, MAX, MAX - 255 + 'X'};
  for (u64 k = 0; k < 64 * 6; k++) {
    u64 len = k % 3 ? 64 + rnd() % 237 : k / 3 % 65, align = k % 64;
    uint8_t *p = place(2, len, align); Slice s = {p, len};
    memset(p, 'a', len);
    masks(&s, 0, 'X', 'Y');
    for (u64 h = 0; h < len; h++) {
      p[h] = 'X';
      if (h % step == k % step) masks(&s, h < 64 ? 0 : h - rnd() % 64, h & 1 ? 'X' : 'Y', 'X');
      p[h] = 'a';
    }
  }
  for (int how = 0; how < 3; how++)
    for (u64 len = 0; len <= 300; len += len < 60 ? 7 : 1)
      for (int t = 0; t < 14; t++) {
        if (step > 1 && (len + t) % step) continue;
        uint8_t *p = place(how, len, rnd() % 64); Slice s = {p, len};
        u64 c = odd[t], d = odd[rnd() % 14], e = rnd() % 4;
        for (u64 k = 0; k < len; k++) { u64 x = rnd(); p[k] = x % 8 >= e * 2 ? x >> 20 : c + x / 8 % 3 - 1; }
        u64 is[] = {0, len - 64, len - 63, rnd() % (len + 1), MAX, MAX - 63};
        for (int a = 0; a < 6; a++) masks(&s, is[a], c, a & 1 ? d : rnd() % 256);
      }
}
static u64 ref_bytes(const Slice *s, u64 i, u64 stop, u64 c) {
  u64 n = 0;
  for (; i < stop && i < s->n; i++) n += s->p[i] == c;
  return n;
}
static u64 ref_pieces(const Slice *s, u64 c) {
  u64 a = 0;
  for (u64 i = 0; i < s->n; i += 101) a = a * 31 + ref_bytes(s, i, i + 101 < s->n ? i + 101 : s->n, c);
  return a;
}
static void counts(const Slice *s, u64 i, u64 stop, u64 c) {
  cur = *s; now[0] = i; now[1] = stop; now[2] = c; now[3] = now[4] = 0;
@COUNTS@
}
static void count_family(int step) {
  static const u64 odd[] = {0, 1, 97, 88, 127, 128, 255, 256, 256 + 'X', 1ull << 63, MAX, MAX - 255 + 'X'};
  for (int how = 0; how < 3; how++)
    for (u64 k = 0; k < 420; k += step) {
      /* around 63 and 64 rounds of 64 and of 128 bytes, and several of these blocks */
      u64 len = k < 300 ? k : k < 400 ? (u64[]){4032, 4096, 8064, 8192}[k % 4] - 40 + rnd() % 80 : rnd() % 40000, align = rnd() % 64;
      uint8_t *p = place(how, len, align); Slice s = {p, len};
      for (int fill = 0; fill < 4; fill++) {
        u64 c = fill ? 'X' : odd[rnd() % 12];
        for (u64 j = 0; j < len; j++) p[j] = fill == 1 ? 'X' : fill == 2 ? 'a' : rnd() % 4 ? rnd() >> 20 : c;
        counts(&s, 0, len, c); counts(&s, rnd() % (len + 1), len, c);
        for (int t = 0; t < (k < 300 ? 12 : 3); t++) {
          u64 i = rnd() % (len + 1), stop = i + rnd() % (len - i + 1);
          counts(&s, i, stop, t & 1 ? c : odd[t]);
        }
        counts(&s, len, len, c); counts(&s, len + 1, len + 1, c); counts(&s, 0, len + 1, c); counts(&s, MAX, 0, c);
      }
    }
}
int main(int argc, char **argv) {
  int step = argc > 1 ? atoi(argv[1]) : 1;
  setup(); look();
  scan_family(step);
  mask_family(step);
  count_family(step);
  printf("%llu calls%s\n", (unsigned long long)calls, watch ? ", upper halves watched" : "");
  return 0;
}
'''

# kind -> (extra C parameters, call arguments, reference expression)
SCAN_KINDS = {
    'S1': ('u64,u64,u64', 'i, stop, c', 'ref_scan(s, i, stop, 1, c, 0, 0, stop)'),
    'S1L': ('u64,u64', 'i, c', 'ref_scan(s, i, MAX, 1, c, 0, 0, s->n)'),
    'S1M': ('u64,u64,u64', 'i, stop, c', 'ref_scan(s, i, stop, 1, c, 0, 0, MAX)'),
    'S1B': ('u64,u64,u64', 'i, stop, c', 'ref_scan(s, i, stop, 1, c, 0, 0, MAX) != MAX'),
    'S2': ('u64,u64,u64,u64', 'i, stop, c, d', 'ref_scan(s, i, stop, 2, c, d, 0, stop)'),
    'S2L': ('u64,u64,u64', 'i, c, d', 'ref_scan(s, i, MAX, 2, c, d, 0, s->n)'),
    'S3': ('u64,u64,u64,u64,u64', 'i, stop, delta, c, d', 'ref_scan(s, i, stop, 3, c, d, delta, stop)'),
    'S3L': ('u64,u64,u64,u64', 'i, delta, c, d', 'ref_scan(s, i, MAX, 3, c, d, delta, s->n)'),
    'S3or_len': ('u64,u64,u64,u64', 'i, delta, c, d', 'ref_or(s, i, MAX, c | 32, d | 32, delta, 32, 32, s->n)'),
}
for name, (m, k) in ORS.items():
    c, d = ('c | 32', 'd | 32') if name == 'or' else ('c', 'd')
    SCAN_KINDS[f'S3{name}'] = ('u64,u64,u64,u64,u64', 'i, stop, delta, c, d', f'ref_or(s, i, stop, {c}, {d}, delta, {m or 0}, {k or 0}, stop)')


for kind, want in CHAIN_REFS.items():
    SCAN_KINDS[kind] = ('u64,u64,u64,u64,u64', 'i, stop, delta, c, d', want)


def driver_source(names, system, ms_abi):
    ext, body, tables = [], [], {'@MASKS@': [], '@COUNTS@': []}
    ext.append(f'#define ABI {"__attribute__((ms_abi))" if ms_abi else ""}')
    if system:
        for name in names:
            ext.append(f'extern u64 {name}(u64, u64, u64, u64);')
            # The dialect trusts stop, so keep it inside the slice.
            body.append(f'  kernel = "{name}"; u64 st_{name} = stop < s->n ? stop : s->n; now[1] = st_{name};\n'
                        f'  got = {name}((u64)s->p, i, st_{name}, c); want = ref_scan(s, i, st_{name}, 1, c, 0, 0, st_{name});\n'
                        f'  calls++; clean(); if (got != want) bad(got, want);')
    else:
        for name in names:
            kind = KERNELS[name][0]
            params, args, want = SCAN_KINDS[kind]
            when = f'if (turn % {len(CHAINS)} == {list(CHAIN_REFS).index(kind)}) ' if kind in CHAIN_REFS else ''  # one of them each time
            ext.append(f'extern Res ABI k_{name}(const Slice *, {params});')
            body.append(f'  kernel = "{name}"; {when}{{ Res r = k_{name}(s, {args}); got = r.v; want = {want};\n'
                        f'  calls++; clean(); if (!r.ok || got != want) bad(got, want); }}')
        for mark, kernels in (('@MASKS@', MASKS), ('@COUNTS@', COUNTS)):
            for name, (params, args, ok, want, _) in kernels.items():
                if ms_abi and name == 'push':
                    continue  # runtime/os.c would need that ABI as well
                ext.append(f'extern Res ABI k_{name}({", ".join(filter(None, ["const Slice *", params]))});')
                tables[mark].append(f'  kernel = "{name}"; {{ Res r = k_{name}({", ".join(filter(None, ["s", args]))}); u64 ok = {ok}, want = ok ? {want} : 0;\n'
                                    f'  calls++; clean(); if (r.ok != ok || r.v != want) bad(r.v, want); }}')
    source = DRIVER.replace('@EXTERN@', '\n'.join(ext)).replace('@SCANS@', '\n'.join(body))
    for mark, lines in tables.items():
        source = source.replace(mark, '\n'.join(lines))
    return source


class CompilerCrash(AssertionError):
    """The compiler died from a signal: an answer that no program may get, so it also counts as catching a mutation."""


def compile_obj(firec, work, name, src, args):
    res = subprocess.run([str(firec), *args], input=src.encode(), capture_output=True, timeout=600)
    if res.returncode < 0:
        raise CompilerCrash(f'{name} {" ".join(args)}: the compiler died from signal {-res.returncode}')
    if res.returncode:
        raise AssertionError(f'{name} {" ".join(args)}: {res.stderr.decode().strip()}')
    obj = work / f'{name}.o'
    obj.write_bytes(res.stdout)
    return obj


def variants():
    """(name, target flag, --lib form, C compiler, launcher, length step)."""
    system, machine = platform.system(), platform.machine()
    host = {('Linux', 'x86_64'): 'linux-x64', ('Linux', 'aarch64'): 'linux-arm64',
            ('Darwin', 'arm64'): 'macos-arm64', ('Darwin', 'x86_64'): 'macos-x64'}[system, machine]
    yield 'native ' + host, host, '--lib', ['cc'], [], 1
    yield 'reference ' + host, host, '--lib-reference', ['cc'], [], 3
    yield 'system ' + host, host, '--system', ['cc'], [], 1
    if host == 'linux-x64':
        flags = set(re.search(r'^flags\s*:(.*)', Path('/proc/cpuinfo').read_text(), re.M)[1].split())
        if {'avx2', 'bmi1', 'bmi2', 'popcnt', 'abm'} <= flags:
            yield 'linux-x64-v3', 'linux-x64-v3', '--lib', ['cc'], [], 1
            yield 'linux-x64-v3 system', 'linux-x64-v3', '--system', ['cc'], [], 1
        else:
            print('SKIP linux-x64-v3 (this CPU lacks AVX2, BMI or POPCNT)')
    cross, qemu = shutil.which('aarch64-linux-gnu-gcc'), shutil.which('qemu-aarch64-static') or shutil.which('qemu-aarch64')
    if host == 'linux-x64' and cross and qemu:
        yield 'linux-arm64 (qemu)', 'linux-arm64', '--lib', [cross, '-static'], [qemu], 3
        yield 'linux-arm64 reference (qemu)', 'linux-arm64', '--lib-reference', [cross, '-static'], [qemu], 37
    elif host == 'linux-x64':
        print('SKIP linux-arm64 (needs qemu-aarch64 and aarch64-linux-gnu-gcc)')
    if host == 'linux-x64' and shutil.which('objcopy'):
        yield 'windows-x64 (ms_abi)', 'windows-x64', '--lib', ['cc'], [], 5


class WideError(AssertionError):
    pass


def check_wide(obj):
    """On no path does an SSE instruction, a call or a return follow a 32-byte instruction without VZEROUPPER between.
    A CPU that saves and restores all upper halves there loses about 70 cycles each time."""
    objdump = shutil.which('objdump') or shutil.which('llvm-objdump')
    if not objdump:
        return
    text = subprocess.run([objdump, '-d', '--no-show-raw-insn', str(obj)], capture_output=True, text=True, check=True).stdout
    code = [(int(a, 16), op, args) for a, op, args in re.findall(r'^ *([0-9a-f]+):\s+(\S+)(.*)$', text, re.M)]
    at, seen = {a: k for k, (a, _, _) in enumerate(code)}, set()
    target = [int(m[1], 16) if (m := re.match(r'\s*(?:0x)?([0-9a-f]+)\b', args)) and op[0] in 'jc' else None for _, op, args in code]
    # Functions start at 0, at a symbol and where a call goes.
    starts = {0, *(int(a, 16) for a in re.findall(r'^([0-9a-f]+) <', text, re.M)),
              *(t for t, (_, op, _) in zip(target, code) if op.startswith('call') and t is not None)}
    todo = [(at[a], False) for a in starts if a in at]
    while todo:
        k, wide = todo.pop()
        while k < len(code) and (k, wide) not in seen:
            seen.add((k, wide))
            _, op, args = code[k]
            if op == 'vzeroupper':
                wide = False
            elif 'ymm' in args:
                wide = True
            elif wide and ('xmm' in args and op[0] != 'v' or op.startswith(('ret', 'call'))):
                raise WideError(f'{obj.name}: {op}{args} before vzeroupper')
            if op.startswith('ret'):
                break
            if op[0] == 'j':
                todo.append((at[target[k]], wide))
            if op.startswith('jmp'):
                break
            k += 1


def build(firec, work, variant, names):
    label, target, form, cc, launch, step = variant
    tag = label.replace(' ', '-').replace('(', '').replace(')', '')
    if form == '--system':
        names = ['sys_vector', 'sys_scalar']
        objs = [compile_obj(firec, work, f'{tag}-v', SYSTEM, [f'--{target}', '--system', 'sys_vector']),
                compile_obj(firec, work, f'{tag}-s', SYSTEM, [f'--{target}', '--system-scalar'])]
        objcopy = shutil.which('objcopy') or shutil.which('llvm-objcopy')
        if not objcopy:
            print('SKIP --system-scalar (needs objcopy)')
            names.pop(), objs.pop()
        else:
            u = '_' if target.startswith('macos') else ''  # Mach-O names start with an underscore
            subprocess.run([objcopy, '--redefine-sym', f'{u}main={u}sys_scalar', str(objs[1])], check=True)
    else:
        sources = {n: KERNELS[n][1] for n in names} | {n: m[4] for n, m in (MASKS | COUNTS).items() if (target, n) != ('windows-x64', 'push')}
        objs = [compile_obj(firec, work, f'{tag}-{n}', src, [f'--{target}', form, f'k_{n}']) for n, src in sources.items()]
        for obj in objs if target == 'windows-x64' else []:
            subprocess.run(['objcopy', '-I', 'pe-x86-64', '-O', 'elf64-x86-64', str(obj)], check=True)
    if target.endswith('-v3'):
        for obj in objs:
            check_wide(obj)
    c, exe = work / f'{tag}.c', work / tag
    c.write_text(driver_source(names, form == '--system', target == 'windows-x64'))
    if target == 'windows-x64':
        cc = [*cc, '-Wl,-z,noexecstack']  # COFF objects have no stack note
    elif form != '--system':
        cc = [*cc, str(ROOT / 'runtime/os.c'), str(ROOT / 'runtime/heap.c')]  # for the owned buffer
    subprocess.run([*cc, '-std=gnu11', '-O2', '-Wall', '-Wno-unused-function', str(c), *map(str, objs), '-o', str(exe)], check=True)
    return [*launch, str(exe), str(step)]


# (file, guard, broken guard, variant that must fail)
MUTATIONS = [
    ('xbytes.fire', 'let a:=aX(15,10,w);let i', 'let a:=aX(15,10,w-1);let i', 'native'),
    ('xbytes.fire', 'xbAd(w,w);let j', 'xbAd(w,w-1);let j', 'native'),
    ('xbytes.fire', 'xbAd(w,4*w)', 'xbAd(w,4*w-1)', 'native'),
    ('xbytes.fire', 'xbAd(4*w,4*w)', 'xbAd(4*w,4*w-1)', 'native'),
    ('xbytes.fire', 'xlSh(10,224,o)', 'xlSh(10,224,o-1)', 'native'),
    ('xbytes.fire', 'aS(n)+aX(15,10,w)', 'aS(n)+aX(15,10,w-1)', 'native'),
    ('xbytes.fire', 'aX(15,0,255)else aX(15,k,255)', 'aX(15,0,255)else aX(15,k,511)', 'native'),
    ('xbytes.fire', 'aX(15,0,255)else aX(15,k,255)', 'aX(15,0,511)else aX(15,k,255)', 'native'),
    ('xbytes.fire', 'aN(59,e,10)+aN(66,10,e)', 'aN(59,e,10)+aN(67,10,e)', 'native'),
    ('xbytes.fire', 'let x:=aN(43,10,l);a9(130)', 'let x:=aN(59,10,l);a9(130)', 'native'),
    ('xbytes.fire', 'aN(43,10,b);let y:=a9(134)', 'aN(43,10,b);let y:=a9(132)', 'native'),
    ('xbytes.fire', 'let d:=a9(130);let e:=xbCm(2,0,0', 'let d:=a9(128);let e:=xbCm(2,0,0', 'native'),
    ('xbytes.fire', 'a3(193,232,16)', 'a3(193,232,15)', 'native'),
    ('xbytes.fire', 'xSib(7,false,0,11,l,0,0)', 'xSib(7,false,0,11,l,0,1)', 'native'),
    ('xloop.fire', 'true,v,12,13,0,0)', 'true,v,12,13,0,1)', 'native'),
    ('neon_bytes.fire', 'qB(4181721100+h*32,3943432511,0)', 'qB(4181721100+h*32,3942842687,0)', 'linux-arm64'),
    ('neon_bytes.fire', '3406302187,2597004684', '3406301163,2597004684', 'linux-arm64'),
    ('neon_bytes.fire', 'let x:=qA(4043374879,0);let L', 'let x:=qA(4043373855,0);let L', 'linux-arm64'),
    ('neon_bytes.fire', 'let G:=nbCondBr(qA(4043374879,0),L,2)', 'let G:=nbCondBr(qA(4043373855,0),L,2)', 'linux-arm64'),
    ('neon_bytes.fire', 'let z:=qA(4043325727,0);let K', 'let z:=qA(4043324703,0);let K', 'linux-arm64'),
    ('neon_bytes.fire', 'let v:=qA(4043570207+e*32,0)', 'let v:=qA(4044356639+e*32,0)', 'linux-arm64'),
    ('neon_bytes.fire', 'qA(4043570207+f*32,0)', 'qA(4044356639+f*32,0)', 'linux-arm64'),
    ('neon_bytes.fire', 'qA(3942645770+d*65536+10*32,0)', 'qA(3942645791+d*65536+10*32,0)', 'linux-arm64'),
    ('neon_bytes.fire', '2592079882+10*65536+3*4096+b*32', '2592079882+10*65536+2*4096+b*32', 'linux-arm64'),
    # The pair scan with bits set first: each operand, the mask itself, equal masks, the tree for the last bytes.
    ('xbytes.fire', 'aG(235,x,5)+aG(235,4,5)', 'aG(235,x,5)', 'native'),
    ('xbytes.fire', 'aG(235,x,5)+aG(235,4,5)', 'aG(235,4,5)', 'linux-x64-v3'),
    ('xbytes.fire', 'bF(0,cell(12))+xbBB(5,0)', 'bF(0,cell(12)/2)+xbBB(5,0)', 'native'),
    ('xbytes.fire', '&&qC(cell(d+5),n)', '', 'native'),
    ('xbytes.fire', 'let t:=put(p+2,x)+put(q+2,y)', 'let t:=put(p+2,x)', 'native'),
    ('xbytes.fire', 'put(q+2,y)+put(12,0);v', 'put(q+2,y);v', 'native'),
    ('xbytes.fire', 'put(q+2,y)+put(12,0);v', 'put(q+2,y);v', 'linux-x64-v3'),
    ('xbytes.fire', 'put(q+2,y)+put(12,0);v', 'put(q+2,y);v', 'linux-arm64'),
    ('neon_bytes.fire', '+neonQuad(1319115776,16,16,21,1,1,0,a)', '', 'linux-arm64'),
    ('neon_bytes.fire', 'M/32*65536+M%32*32', 'M%32*32', 'linux-arm64'),
    # Byte masks: the lanes, the byte above 255, the literal byte, the registers.
    ('xbytes.fire', 'xbDq(false,y,p,q,f*16)', 'xbDq(false,y,p,q,f*16+1)', 'native'),
    ('xbytes.fire', 'xlSh(t,224,f*16)', 'xlSh(t,224,f*16-1)', 'native'),
    ('xbytes.fire', 'aG(218,y,x)', 'aG(222,y,x)', 'native'),
    ('xbytes.fire', 'aX(15,c,256)', 'aX(15,c,257)', 'native'),
    ('xbytes.fire', 'aX(15,c,256)', 'aX(15,c,255)', 'native'),
    ('xbytes.fire', 'a3(72+h/8,247,208+h%8)', 'a3(72+h/8,247,216+h%8)', 'native'),
    ('xloop.fire', 'let q:=xbBQ(x-16,0)', 'let q:=xlMQ(true,x-16,0)', 'native'),
    ('xloop.fire', 'let s1:=xlHold(I)', 'let s1:=0', 'native'),
    ('xloop.fire', 'let s2:=xlHold(C)', 'let s2:=0', 'native'),
    ('xloop.fire', 'let s4:=xlHold(h)', 'let s4:=0', 'native'),
    ('xloop.fire', 'let b:=xlSpL(cell(241),g,x)', 'let b:=put(e+13,x)', 'native'),
    ('xloop.fire', 'let l:=xlH(h,32,b,i+1,1)', 'let l:=xlAG(aT(b,i+1),i+1)', 'native'),
    ('xbytes.fire', 'aN(188,r,q)+aN(68,r,t)', 'aN(188,r,q)', 'native'),
    ('neon_bytes.fire', '4043309087+261120+c*32', '4043309087+260096+c*32', 'linux-arm64'),
    ('neon_bytes.fire', '4043309087+261120+c*32', '4043309087+262144+c*32', 'linux-arm64'),
    ('neon_bytes.fire', '(if q then 2592079872 else 3665821696)', '2592079872', 'linux-arm64'),
    ('neon_bytes.fire', '1863271524+w,1863205956+w', '1863271524+w,1863271492+w', 'linux-arm64'),
    ('neon_bytes.fire', 'neonQuad(1847604224,v+5,v,v+1', 'neonQuad(1847606272,v+5,v,v+1', 'linux-arm64'),
    ('loop.fire', 'aB(c,aU(aU(r,s),i))', 'aB(c,aU(r,s))', 'linux-arm64'),
    # Vectors of 32 bytes: the byte in both halves, the step to a multiple of 32, the
    # second 64 of 128 positions, the clean upper halves, TZCNT.
    ('xbytes.fire', 'if cell(9)=1 then xbWd(a)else aG(96', 'if cell(9)=9 then xbWd(a)else aG(96', 'linux-x64-v3'),
    ('xbytes.fire', 'put(10,1)+xbWd(x)', 'put(10,1)', 'linux-x64-v3'),
    ('xbytes.fire', 'let w:=if W then 32 else 16', 'let w:=if W then 31 else 16', 'linux-x64-v3'),
    ('xbytes.fire', 'a3(72,131,200)+a7(31)', 'a3(72,131,200)+a7(63)', 'linux-x64-v3'),
    ('xbytes.fire', 'aX(10,11,64)+xbBi', 'aX(10,11,63)+xbBi', 'linux-x64-v3'),
    ('xbytes.fire', 'let a:=a3(197,248,119);put(10,0)', 'put(10,0)', 'linux-x64-v3'),
    # Each VZEROUPPER by itself: behind a mask, a scan and a count.
    ('xbytes.fire', 'if cell(10)=1 then xbVz()else 0', 'if cell(10)=1 then put(10,0)else 0', 'linux-x64-v3'),
    ('xbytes.fire', 'cell(d+2))+xbVz();j)', 'cell(d+2))+put(10,0);j)', 'linux-x64-v3'),
    ('xbytes.fire', 'aS(y)+xbVz()', 'aS(y)+put(10,0)', 'linux-x64-v3'),
    ('xbytes.fire', 'a7(243)+aN(188,r,q)else', 'aN(188,r,q)else', 'linux-x64-v3'),
    # rcx holds a parameter in a small function: the temporary of ctz, the distance of a shift. Only the
    # reference form still compiles such a function this way; the other forms use the register path.
    ('xscalar.fire', 'then xbTz(0,0,2)else', 'then 0 else', 'reference linux-x64'),
    ('xscalar.fire', 'then xbTz(0,0,2)else', 'then xbTz(0,0,1)else', 'reference linux-x64'),
    ('xscalar.fire', 'if d then a3(72,137,209)else 0 else', '0 else', 'reference linux-x64'),
    # byteCount: rounds before a lane wraps, what is left, the first and last sums.
    ('xbytes.fire', 'bF(0,63)', 'bF(0,64)', 'native'),
    ('xbytes.fire', 'bF(0,63)', 'bF(0,64)', 'linux-x64-v3'),
    ('xbytes.fire', 'let a:=aX(15,10,w);let z', 'let a:=aX(15,10,w-1);let z', 'native'),
    ('xbytes.fire', 'xbAd(w,w);let h', 'xbAd(w,w-1);let h', 'native'),
    ('xbytes.fire', 'xbCb()+aX(15,10,16)', 'xbCb()+aX(15,10,15)', 'native'),
    ('xbytes.fire', 'xbAd(16,16)+xPatch', 'xbAd(16,15)+xPatch', 'native'),
    ('xbytes.fire', 'aX(15,2,255)', 'aX(15,2,511)', 'native'),
    ('xbytes.fire', 'xbFs()+aS(y)', 'aS(y)', 'native'),
    ('xbytes.fire', 'xbAl()+xbCb()', 'xbCb()', 'linux-x64-v3'),
    ('xbytes.fire', 'a3(57,225,1)', 'a3(57,225,0)', 'linux-x64-v3'),
    ('neon_bytes.fire', '1409286851,3531605998', '1409286851,3531606030', 'linux-arm64'),
    ('neon_bytes.fire', '4043374879,1409286851', '4043373855,1409286851', 'linux-arm64'),
    ('neon_bytes.fire', '3506503944,4043374879)+qH', '3506503944,4043373855)+qH', 'linux-arm64'),
    ('neon_bytes.fire', '4043325727,1409286371', '4043324703,1409286371', 'linux-arm64'),
    ('neon_bytes.fire', '4043325727,1426063202', '4043324703,1426063202', 'linux-arm64'),
    ('neon_bytes.fire', '4043570591,1409287528', '4043832735,1409287528', 'linux-arm64'),
    # What the prover is told.
    ('slice.fire', 'if a>153 then"64"else"4"', 'if a>153 then"63"else"4"', 'prover'),
    ('slice.fire', 'if(b>153||((b=82', 'if(b>255||((b=82', 'prover'),
    ('slice.fire', 'smArg(cell(b+5));let g:=smArg(cell(cell(b+5)+5));a2(")"))else if(a=132', 'smArg(cell(b+5));let g:=smArg(cell(b+5));a2(")"))else if(a=132', 'prover'),
    ('slice.fire', 'smArg(cell(b+5));let g:=smArg(cell(cell(b+5)+5));a2(")"))else if(a=132', 'smArg(cell(cell(b+5)+5));let g:=smArg(cell(cell(b+5)+5));a2(")"))else if(a=132', 'prover'),
    ('slice.fire', 'if a=154 then"(weqm "else"(wltm "', '"(weqm "', 'prover'),
    ('slice.fire', 'a2("(and (bvule")+smArg(q)+smArg(r)', 'a2("(and (bvule")+smArg(q)+smArg(q)', 'prover'),
    ('slice.fire', 'smArg(r)+a2(" (wlen ")', 'smArg(q)+a2(" (wlen ")', 'prover'),
    ('slice.fire', '(ite (bvule n (bvsub', '(ite (bvult n (bvsub', 'prover'),
    ('slice.fire', 'smArg(q)+smArg(r)+smArg(cell(r+5))', 'smArg(q)+smArg(q)+smArg(cell(r+5))', 'prover'),
    ('slice.fire', 'smArg(q)+smArg(r)+smArg(cell(r+5))', 'smArg(r)+smArg(r)+smArg(cell(r+5))', 'prover'),
    ('slice.fire', 'smArg(q)+smArg(r)+smArg(cell(r+5))', 'smArg(q)+smArg(r)+smArg(r)', 'prover'),
]


# Random loops: masks, ctz and Bit operations while many registers are live.
CONSTANTS = [0, 1, 2, 3, 5, 7, 8, 9, 10, 32, 63, 64, 127, 128, 129, 255, 256, 4095, 4096, 2**31 - 1, 2**31,
             2**32 - 1, 2**32, 2**63, 2**64 - 2, 2**64 - 1, 0x5555555555555555]


# Calls that random loops make: each uses vector registers, and scan returns early.
HELPERS = f'''partial def scan(b: Bytes, i: u64, stop: u64, c: u64) : u64 :=
  if i >= stop || i >= byteLen(b) then stop else
  if byteGet(b, i) = c then i else scan(b, i + 1, stop, c)
def block(b: Bytes, i: u64, c: u64) : u64 {HAS_BLOCK} := byteCount(b, i, i + 61, c)
'''


def random_expr(r, names, depth, calls):
    if depth == 0 or r.random() < .15:
        return r.choice(names) if r.random() < .75 else str(r.choice(CONSTANTS))

    def sub():
        return random_expr(r, names, depth - 1, calls)
    kind = r.randrange(17)
    if calls and r.random() < .25:
        x = r.choice(names)
        return r.choice([f'scan(b, {r.choice(["i", "0", x])}, {r.choice(["byteLen(b)", x])}, {sub()})', f'block(b, i, {sub()})',
                         f'byteCount(b, {r.choice(["i, byteLen(b)", "0, i", f"i, i + {r.randrange(65)}"])}, {sub()})',
                         f'Float.add(Float.fromI64(Bit.and({sub()}, 65535)), Float.mul(Float.fromI64(Bit.and({x}, 255)), 4602678819172646912))'])
    if kind < 6:
        op = ['and', 'or', 'xor', 'add', 'sub', 'mul'][kind]
        return f'Bit.{op}({sub()}, {r.choice(CONSTANTS) if r.random() < .4 else sub()})'
    if kind < 9:
        return f'Bit.{r.choice(["shl", "shr"])}({sub()}, {r.randrange(64) if kind < 8 else f"Bit.and({sub()}, 63)"})'
    if kind < 11:
        return f'ctz({sub()})'
    if kind == 11:
        x = r.choice(names)
        return f'Bit.and({x}, Bit.sub({x}, 1))'
    if kind < 14:
        return f'{r.choice(["byteEqMask", "byteLtMask"])}(b, i, {r.choice([0, 10, 97, 98, 255, 256]) if r.random() < .5 else sub()})'
    if kind == 14:
        return f'byteGet(b, i + {r.randrange(64)})'
    if kind == 15:
        return f'byteGet64(b, i + {r.randrange(57)})'
    return f'(if {sub()} {r.choice(["<", "=", ">=", "!="])} {sub()} then {sub()} else {sub()})'


def random_loop(seed):
    r = random.Random(seed)
    calls = r.random() < .5
    state = [f'x{k}' for k in range(r.randrange(1, 5))]
    params = [('b', 'Bytes'), ('i', 'u64'), ('n', 'u64')] + [(x, 'u64') for x in state]
    r.shuffle(params)
    names, lets, step = state + ['i', 'n'], '', r.choice([1, 8, 13, 64])
    for k in range(r.randrange(5)):
        lets += f'  let t{k} := {random_expr(r, names, r.randrange(1, 4), calls)};\n'
        names = names + [f't{k}'] * 2

    def call():
        new = {'b': 'b', 'i': f'i + {step}', 'n': 'n - 1'} | {x: random_expr(r, names, r.randrange(1, 4), calls) for x in state}
        return f'go({", ".join(new[p] for p, _ in params)})'
    body = call()
    if r.random() < .4:
        body = f'if {random_expr(r, names, 2, calls)} {r.choice(["<", "=", "!="])} {random_expr(r, names, 1, calls)} then {body} else {call()}'
    result = state[0]
    for k, x in enumerate(state[1:]):
        result = f'Bit.xor({result}, Bit.mul({x}, {2 * k + 3}))'
    first = {'b': 'b', 'i': '0', 'n': 'n'} | dict(zip(state, ['c', 'd', 'Bit.xor(c, d)', '7']))
    return (HELPERS * calls + f'partial def go({", ".join(f"{p}: {t}" for p, t in params)}) : u64 :=\n'
            f'  if n = 0 || {DONE} then {result} else\n{lets}  {body}\n'
            f'partial def main(b: Bytes, n: u64, c: u64, d: u64) : u64 := go({", ".join(first[p] for p, _ in params)})\n')


RANDOM_DRIVER = """#include <stdint.h>
#include <stdio.h>
typedef uint64_t u64;
typedef struct { const uint8_t *p; u64 n; } Slice;
typedef struct { u64 v, ok; } Res;
@EXTERN@
static Res (*const f[])(const Slice *, u64, u64, u64) = {@LIST@};
int main(void) {
  static uint8_t d[400];
  static const u64 v[] = {0, 1, 64, 255, 1ull << 63, ~0ull, 0x123456789abcdefull}, turns[] = {0, 1, 3, 99};
  u64 x = 88172645463325252ull;
  for (int k = 0; k < 400; k++) { x ^= x << 13; x ^= x >> 7; x ^= x << 17; d[k] = x % 5 ? 96 + x / 8 % 4 : x / 8; }
  for (unsigned k = 0; k < sizeof f / sizeof *f; k++) {
    u64 h = 0;
    for (int l = 0; l < 390; l += l < 70 ? 23 : 131)
      for (int t = 0; t < 4; t++) for (int a = 0; a < 7; a++) for (int c = 0; c < 7; c++) {
        Slice s = {d + a, l};
        Res r = f[k](&s, turns[t], v[a], v[c]);
        h = h * 1000003 + r.v + r.ok;
      }
    printf("%016llx\\n", (unsigned long long)h);
  }
}
"""


def random_loops(firec, work, todo, first, count):
    """The same programs from the scalar reference and from each optimizing target."""
    programs, want = {k: random_loop(k) for k in range(first, first + count)}, None
    source = RANDOM_DRIVER.replace('@EXTERN@', '\n'.join(f'extern Res k_{k}(const Slice *, u64, u64, u64);' for k in programs))
    (work / 'random.c').write_text(source.replace('@LIST@', ', '.join(f'k_{k}' for k in programs)))
    runs = [v for v in todo if v[0].startswith('reference')] + [v for v in todo if v[2] == '--lib' and v[1] != 'windows-x64']
    for label, target, form, cc, launch, _ in runs:
        objs = [compile_obj(firec, work, f'random-{k}', src, [f'--{target}', form, f'k_{k}']) for k, src in programs.items()]
        for obj in objs if target.endswith('-v3') else []:
            check_wide(obj)
        subprocess.run([*cc, '-O1', str(work / 'random.c'), *map(str, objs), '-o', str(work / 'random')], check=True)
        got = subprocess.run([*launch, str(work / 'random')], capture_output=True, text=True, check=True).stdout.split()
        assert len(got) == count, label
        want = want or got
        for k, a, b in zip(programs, want, got):
            assert a == b, f'{label}: random loop {k} differs from the reference\n{programs[k]}'
    print(f'PASS random loops {first} to {first + count - 1}: ' + ', '.join(v[0] for v in runs), flush=True)


def check_proofs(firec):
    for name, (message, src) in REJECT.items():
        res = subprocess.run([str(firec), '--check'], input=src.encode() + b'\n', capture_output=True)
        assert res.returncode and message in res.stderr.decode(), f'{name}: exit {res.returncode}: {res.stderr.decode().strip()}'
    for name, src in ACCEPT.items():
        res = subprocess.run([str(firec), '--check'], input=src.encode() + b'\n', capture_output=True)
        assert res.returncode == 0, f'{name}: {res.stderr.decode().strip()}'
    print(f'PASS prover: {len(REJECT)} programs refused, {len(ACCEPT)} accepted', flush=True)


def check_mutations(mutations):
    """Every mutation finds its text once: one that does not would stop --mutations there, and the rest would never run."""
    sources = {p.name: p.read_text() for p in (ROOT / 'bootstrap').glob('*.fire')}
    stale = [f'{file}: {sources[file].count(old)} copies of {old!r}' for file, old, *_ in mutations if sources[file].count(old) != 1]
    assert not stale, 'mutations out of date:\n' + '\n'.join(stale)


def mutant(firec, work, sources, file, old, new):
    """A compiler built from the sources with one guard replaced."""
    parts = []
    for name, text in sources.items():
        if name == file:
            assert text.count(old) == 1, f'{file}: {text.count(old)} copies of {old!r}'
            text = text.replace(old, new)
        parts += [line for line in text.splitlines() if not line.lstrip().startswith('--')]
    obj, out = work / 'mutant.o', work / 'mutant'
    res = subprocess.run([str(firec), '--system'], input='\n'.join(parts).encode() + b'\n', capture_output=True)
    assert res.returncode == 0, f'mutant does not compile: {res.stderr.decode().strip()}'
    obj.write_bytes(res.stdout)
    subprocess.run(['/bin/sh', str(ROOT / 'bootstrap/link.sh'), 'compiler', str(obj), str(out)], check=True)
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--firec', type=Path, default=DEFAULT_FIREC)
    parser.add_argument('--mutations', action='store_true', help='also check that broken guards are caught')
    parser.add_argument('--first', type=int, default=0, help='number of the first mutation to run')
    parser.add_argument('--random', type=int, default=40, help='number of random loops')
    parser.add_argument('--seed', type=int, default=1, help='number of the first random loop')
    args = parser.parse_args()
    firec = args.firec.resolve()
    check_mutations(MUTATIONS)
    (ROOT / '.fire-build').mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT / '.fire-build', prefix='fire-byte-masks-') as td:
        work = Path(td)
        check_proofs(firec)
        todo = list(variants())
        for v in todo:
            res = subprocess.run(build(firec, work, v, list(KERNELS)), capture_output=True, text=True)
            assert res.returncode == 0, f'{v[0]}: exit {res.returncode}: {res.stderr.strip()}'
            print(f'PASS {v[0]}: {res.stdout.strip()}', flush=True)
        if args.random:
            random_loops(firec, work, todo, args.seed, args.random)
        if args.mutations:
            sources = {p.name: p.read_text() for p in sorted((ROOT / 'bootstrap').glob('*.fire'))}
            for file, old, new, where in MUTATIONS[args.first:]:
                run = [v for v in todo if v[0].startswith(where) and v[2] in ('--lib', '--lib-reference')]
                if not run and where != 'prover':
                    print(f'SKIP mutation in {file} ({where} cannot run here)')
                    continue
                broken = mutant(firec, work, sources, file, old, new)
                if where == 'prover':
                    try:
                        check_proofs(broken)
                    except AssertionError as e:
                        print(f'CAUGHT {file}: {new!r}: {e}', flush=True)
                        continue
                    raise AssertionError(f'NOT CAUGHT in {file}: {old!r} -> {new!r}')
                try:
                    exe = build(broken, work, run[0], list(KERNELS))
                except WideError as e:
                    print(f'CAUGHT {file}: {new!r}: {e}', flush=True)
                    continue
                res = subprocess.run(exe, capture_output=True, text=True)
                assert res.returncode in (2, 3), f'NOT CAUGHT in {file}: {old!r} -> {new!r} (exit {res.returncode})'
                print(f'CAUGHT {file}: {new!r}: {res.stderr.strip()}', flush=True)
    print('OK byte scans, masks and counts')
    return 0


if __name__ == '__main__':
    sys.exit(main())
