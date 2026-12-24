"""Checked helper inlining on ARM64 and x64, adapted from Fire PR #9.

Regression for a self-tail loop that called a four-instruction helper and was
compiled on the stack-frame path: the call survived and every loop variable
lived in memory. Run from the checkout root on macOS or Linux:

    python3 -B bench/check_inline.py
    python3 -B bench/check_inline.py --x64  # Rosetta on Apple Silicon

Linux on x64 also checks ARM64 code if a cross compiler and QEMU are installed.
"""
import argparse
import json
import math
from pathlib import Path
import platform
import re
import shutil
import subprocess as sp
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FIREC = ROOT/'.fire-build/firec'
RUNTIME = [ROOT/'runtime/heap.c', ROOT/'runtime/os.c', ROOT/'runtime/float.c']
M = 1 << 32

RING = '''def next(i: u64, n: u64) : u64
  requires i < n
  ensures result < n
:= (i + 1) % n

partial def spin(k: u64, i: u64, n: u64, acc: u64) : u64
  requires i < n && acc < 4294967296
:= if k = 0 then acc else
   let j := next(i, n);
   spin(k - 1, j, n, (acc + j % 4294967296) % 4294967296)
'''
BELOW = '''def below(a: u64, b: u64) : bool := a < b

def pick(a: u64, b: u64) : u64 := if below(a, b) then a else b
'''
# Over the helper node budget (48), so the call must survive.
LARGE = '''def rests(a: u64, b: u64) : u64 := a % 3 + a % 5 + a % 7 + a % 11 + a % 13 + a % 17 + a % 19 + a % 23 + b % 3 + b % 5 + b % 7 + b % 11 + b % 13 + b % 17 + b % 19 + b % 23

def twice(a: u64, b: u64) : u64 := rests(a, b) + rests(b, a) * 1000
'''
# The same with divisions that become a single one, so it is small after all.
FOLDED = '''def halves(a: u64, b: u64) : u64 := a / 2 / 2 / 2 / 2 / 2 / 2 / 2 / 2 / 2 / 2 / 2 / 2 / 2 / 2 / 2 / 2 + b / 2

def both(a: u64, b: u64) : u64 := halves(a, b) / 2 + halves(b, a) / 2
'''
# A compound argument used once is substituted.
COMPOUND = '''def bump(a: u64) : u64
  requires a < 1000
:= a * 3 + 1

def outer(a: u64) : u64
  requires a < 500
:= bump(a + a)
'''
# An argument that branches, holds a let or is used twice is computed once, under a name of its own.
IF_ARG = '''def inc(c: u64) : u64
  requires c < 100
:= c + 1

def pickInc(x: u64) : u64
  requires x < 50
:= inc(if x = 0 then 1 else x)
'''
LET_ARG = '''def inc(c: u64) : u64
  requires c < 100
:= c + 1

def letInc(x: u64) : u64
  requires x < 50
:= inc(let y := x + 1; y)
'''
MULTI_USE = '''def dbl(a: u64) : u64
  requires a < 500
:= a + a

def outer(a: u64) : u64
  requires a < 250
:= dbl(a + 1)
'''
# Arguments with effects: the first is used twice and last, the third never. The
# read must see the byte from before both writes, and both writes must happen.
ORDER = '''def mix(a: u64, b: u64, c: u64) : u64 := bitAdd(b, bitAdd(bitMul(a, 100), bitMul(a, 1000)))

partial def effects(m: MutBytes) : u64
  requires byteLen(m) = 8
:=
  let x := mix(byteGet(m, 0), byteSet(m, 0, 7), byteSet(m, 1, byteGet(m, 0) + 1));
  bitAdd(bitMul(x, 10000), bitAdd(byteGet(m, 0) * 100, byteGet(m, 1)))

partial def order(first: u64) : u64
  requires first < 256
:= let b := byteBufSet64(byteBuf(8), 0, first);
   effects(byteBufMutBytes(b))
'''
# The body stores before it uses the argument, so the read must come first.
STORE_FIRST = '''def replace(m: MutBytes, old: u64) : u64
  requires byteLen(m) = 8
:= let v := byteSet(m, 0, 7); bitAdd(bitMul(old, 10), v)

def exchangeIn(m: MutBytes) : u64
  requires byteLen(m) = 8
:= replace(m, byteGet(m, 0))

partial def exchange(first: u64) : u64
  requires first < 256
:= let b := byteBufSet64(byteBuf(8), 0, first);
   exchangeIn(byteBufMutBytes(b))
'''
# The argument reads the buffer that the helper then receives and writes: the read comes first.
READ_FIRST = '''def shift(old: u64, b: ByteBuf) : ByteBuf
  requires byteBufLen(b) = 8
:= let c := byteBufSet(b, 0, 7);
   if byteBufLen(c) = 8 then byteBufSet(c, 1, old) else c

partial def shifted(first: u64) : u64
  requires first < 256
:= let b := byteBufSet64(byteBuf(8), 0, first);
   let c := if byteBufLen(b) = 8 then shift(byteBufGet(b, 0), b) else b;
   if byteBufLen(c) >= 2 then bitAdd(bitMul(byteBufGet(c, 0), 1000), byteBufGet(c, 1)) else 1
'''
# Inlined single-use slice reads must preserve their index sibling chain.
BYTE_GET_ARG = '''def isA(c: u64) : bool := c = 65

def id(x: u64) : u64 := x

def checkAt(s: Bytes, i: u64) : u64
  requires i < byteLen(s)
:= let t := id(i); if isA(byteGet(s, t)) then 42 else 7

def runByte(i: u64) : u64
  requires i < 2
:= checkAt(lit("BA"), i)
'''
BYTE_GET64_ARG = '''def lo8(x: u64) : u64 := bitAnd(x, 255)

def id(x: u64) : u64 := x

def pickByte(s: Bytes, off: u64) : u64
  requires byteLen(s) >= 8 && off <= byteLen(s) - 8
:= let o := id(off); lo8(byteGet64(s, o))

def runGet64(off: u64) : u64
  requires off <= 8
:= pickByte(lit("01234567A1234567"), off)
'''
# byteCount is a loop of its own and needs a frame. A copy of it would take the loop
# around it off the register loop pass, for a call that costs nothing beside a count.
COUNT = '''partial def commas(s: Bytes, i: u64, stop: u64) : u64 := if i <= stop && stop <= byteLen(s) then byteCount(s, i, stop, 44) else 0
partial def fold(s: Bytes, i: u64, a: u64) : u64 :=
  if i >= byteLen(s) then a else fold(s, i + 1, Bit.add(Bit.mul(a, 3), commas(s, 0, i)))
partial def run(k: u64) : u64 := fold(lit("a,b,,c"), 0, k)
'''
# Loops with helpers of several shapes: an argument that reads memory, a statement that
# may store, a value from a let and a store, and arithmetic on floats behind a branch.
# Copying a helper must not cost its caller the register loop pass: with the call or
# with the copy, none of these loops may keep its variables in a frame.
LOOPS = '''def lower(c: u64) : u64 := if c >= 65 && c <= 90 then c + 32 else c
partial def words(m: MutBytes, i: u64, w: u64) : u64
  requires byteLen(m) = 64
:= if i >= 64 then w else words(m, i + 1, Bit.add(Bit.mul(w, 31), lower(byteGet(m, i))))

partial def put(m: MutBytes, o: u64, v: u64) : u64 := if o < byteLen(m) then byteSet(m, o, Bit.and(v, 255)) else 0
partial def digits(m: MutBytes, o: u64, v: u64) : u64
  requires byteLen(m) = 64
:= if v = 0 then o else
   let z := put(m, o, 48 + v % 10);
   digits(m, Bit.add(o, 1), v / 10)

partial def next(m: MutBytes, i: u64) : u64
  requires byteLen(m) = 64
:= let j := Bit.and(i, 63); if byteGet(m, j) = 0 then byteSet(m, j, 1) else byteGet(m, j)
partial def chain(m: MutBytes, i: u64, n: u64) : u64
  requires byteLen(m) = 64
:= if n = 0 then i else chain(m, Bit.add(Bit.mul(i, 5), next(m, i)), n - 1)

partial def root(n: u64) : u64 := Float.toI64(Float.sqrt(Float.fromU64(n)))
partial def roots(n: u64, w: u64) : u64 := if n = 0 then w else
  if n % 3 = 0 then roots(n - 1, Bit.add(w, 1)) else
  let r := if w % 2 = 0 then w else root(n);
  roots(n - 1, Bit.add(Bit.mul(w, 3), r))

partial def start(k: u64) : u64 :=
  let b := byteBufSet64(byteBuf(64), 0, 5208492444341520724);
  if byteBufLen(b) != 64 then 0 else
  if k = 0 then words(byteBufMutBytes(b), 0, 7) else if k = 1 then digits(byteBufMutBytes(b), 0, 987654321) else
  if k = 2 then chain(byteBufMutBytes(b), 0, 90) else roots(20, 1)
#eval start(0)
#eval start(1)
#eval start(2)
#eval start(3)
'''


def loop_values():
    m = bytearray((5208492444341520724).to_bytes(8, 'little') + bytes(56))
    w, i, r = 7, 0, 1
    for c in m:
        w = (w * 31 + (c + 32 if 65 <= c <= 90 else c)) % 2**64
    for _ in range(90):
        j = i % 64
        m[j] = m[j] or 1
        i = (i * 5 + m[j]) % 2**64
    for n in range(20, 0, -1):
        r = r + 1 if n % 3 == 0 else r * 3 + (r if r % 2 == 0 else math.isqrt(n))
    return [w, 9, i, r]


def spin(k, n, i=0, acc=0):
    for _ in range(k):
        i = (i + 1) % n
        acc = (acc + i) % M
    return acc


def rests(a, b):
    return sum(a % k + b % k for k in (3, 5, 7, 11, 13, 17, 19, 23))


# name, source, calls copied, [(call text, expected value)]
CASES = [
    ('ring', RING, 1, [(f'spin({k}, 0, {n}, 0)', spin(k, n))
                       for k, n in [(0, 1), (1, 1), (9, 1), (7, 8), (8, 8), (1000, 7), (100000, 1000003),
                                    (5, 18446744073709551615)]] + [
        (f'spin(4, {i}, {n}, {M-1})', spin(4, n, i, M-1))
        for i, n in [(M-2, M+3), (2**64-3, 2**64-1)]]),
    ('bool', BELOW, 1, [(f'pick({a}, {b})', min(a, b))
                        for a, b in [(0, 0), (1, 2), (2, 1), (18446744073709551615, 0), (7, 18446744073709551615)]]),
    ('large', LARGE, 0, [(f'twice({a}, {b})', rests(a, b) + rests(b, a) * 1000)
                         for a, b in [(0, 0), (9, 5), (18446744073709551615, 18446744073709551614)]]),
    ('folded', FOLDED, 2, [(f'both({a}, {b})',
                          ((a // (1 << 16) + b // 2) // 2 + (b // (1 << 16) + a // 2) // 2))
                         for a, b in [(0, 0), (9, 5), (18446744073709551615, 18446744073709551615)]]),
    ('compound', COMPOUND, 1, [(f'outer({a})', (a + a) * 3 + 1) for a in [0, 1, 499]]),
    ('if_arg', IF_ARG, 1, [('pickInc(0)', 2), ('pickInc(5)', 6), ('pickInc(49)', 50)]),
    ('let_arg', LET_ARG, 1, [('letInc(0)', 2), ('letInc(5)', 7), ('letInc(48)', 50)]),
    ('multi_use', MULTI_USE, 1, [('outer(0)', 2), ('outer(5)', 12), ('outer(249)', 500)]),
    ('order', ORDER, 1, [('order(3)', 33070708), ('order(9)', 99070708)]),
    ('store_first', STORE_FIRST, 1, [('exchange(3)', 37), ('exchange(9)', 97)]),
    ('read_first', READ_FIRST, 1, [('shifted(3)', 7003), ('shifted(200)', 7200)]),
    ('count', COUNT, 0, [('run(0)', 45), ('run(5)', 3690)]),
    ('byte_get_arg', BYTE_GET_ARG, 1, [('runByte(0)', 7), ('runByte(1)', 42)]),
    ('byte_get64_arg', BYTE_GET64_ARG, 1, [('runGet64(0)', 48), ('runGet64(8)', 65)]),
]


def disassemble(obj):
    tool = ['/usr/bin/otool', '-tv'] if platform.system() == 'Darwin' else ['llvm-objdump', '-d', '--no-show-raw-insn']
    return sp.check_output([*tool, obj], text=True)


def calls(text):
    return len(re.findall(r'\t(?:bl|callq)\t', text))


def frame_loops(text):
    """Backward jumps inside functions that set up a frame."""
    framed, count = False, 0
    for line in text.splitlines():
        found = re.match(r'\s*([0-9a-f]+):?\s+([a-z.]+)\s*(.*)$', line)
        if not found:
            continue
        at, op, args = found.groups()
        if re.fullmatch(r'%rsp, %rbp|x29, sp', args) and op.startswith('mov'):
            framed = True
        elif op in ('ret', 'retq'):
            framed = False
        elif framed and re.match(r'j|b$|b\.|cb|tb', op):
            target = re.search(r'0x([0-9a-f]+)(?: <.*>)?$', args)
            count += bool(target) and int(target[1], 16) <= int(at, 16)
    return count


def variants(x64):
    """Compiler flags, link command and runner."""
    host = 'x64' if x64 or platform.machine() == 'x86_64' else 'arm64'
    if platform.system() == 'Darwin':
        yield host, '--macos-' + host, ['cc', '-arch', 'x86_64' if host == 'x64' else host], []
        return
    if not shutil.which('llvm-objdump'):
        raise SystemExit('check_inline requires llvm-objdump')
    yield host, '--linux-' + host, ['cc'], []
    cross, qemu = shutil.which('aarch64-linux-gnu-gcc'), shutil.which('qemu-aarch64-static') or shutil.which('qemu-aarch64')
    if host == 'x64' and cross and qemu:
        yield 'arm64', '--linux-arm64', [cross, '-static'], [qemu]


def check(tmp, arch, flag, link, runner):
    report = {}
    for name, body, copied, evals in CASES:
        source = (body + ''.join(f'#eval {call}\n' for call, _ in evals)).encode()
        obj, exe = Path(tmp)/'case.o', Path(tmp)/'case'
        obj.write_bytes(sp.check_output([FIREC, flag], input=source, timeout=60))
        sp.run([*link, obj, *RUNTIME, '-pthread', '-lm', '-o', exe], check=True)
        out = sp.check_output([*runner, exe], text=True, timeout=30)
        want = ''.join(f'{call} = {value}\n' for call, value in evals)
        assert out == want, f'{arch} {name}: got {out!r}, want {want!r}'
        text = disassemble(obj)
        obj.write_bytes(sp.check_output([FIREC, flag, '--reference'], input=source, timeout=60))
        optimized, reference = calls(text), calls(disassemble(obj))
        assert reference - optimized == copied, f'{arch} {name}: {reference} reference calls, {optimized} optimized'
        report[name] = dict(evals=len(evals), reference_calls=reference, optimized_calls=optimized)
        if name == 'ring':
            # ARM64 prepends console routines. Inspect the actual back edge,
            # not the first return in the object or the #eval data.
            blocks = re.split(r'\tretq?\n', text)
            back = '\tjne\t' if arch == 'x64' else '\tcbnz\tx0,'
            loop = next(block for block in blocks if back in block and 'sp' not in block)
            assert not re.search(r'\t(?:bl|callq|udiv|divq|pushq)\t', loop), loop
    obj, exe = Path(tmp)/'loops.o', Path(tmp)/'loops'
    obj.write_bytes(sp.check_output([FIREC, flag], input=LOOPS.encode(), timeout=60))
    sp.run([*link, obj, *RUNTIME, '-pthread', '-lm', '-o', exe], check=True)
    out = [int(line.rpartition(' ')[2]) for line in sp.check_output([*runner, exe], text=True, timeout=30).splitlines()]
    assert out == loop_values(), f'{arch} loops: got {out}, want {loop_values()}'
    left = frame_loops(disassemble(obj))
    # Two jumps back of roots: x64 has no register loop with a Float under an if that gives a u64.
    assert left == (2 if arch == 'x64' else 0), f'{arch}: {left} loops of LOOPS keep their variables in a frame'
    report['loops'] = dict(evals=len(out), frame_loops=left)
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--x64', action='store_true')
    with tempfile.TemporaryDirectory() as tmp:
        report = {way[0]: check(tmp, *way) for way in variants(parser.parse_args().x64)}
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
