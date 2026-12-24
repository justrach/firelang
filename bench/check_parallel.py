#!/usr/bin/env python3
"""Check parRows, parSum and the shared values of parFor workers: programs that must be
rejected, facts that must stay unproved, mutations of accepted programs, and exact results
for every number of shared values against a Python model.

usage: check_parallel.py [--firec PATH] [--arm64] [--windows]
"""
import argparse
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
M = 2**64
WINE = ['env', '-i', 'PATH=/usr/bin:/bin', 'WINEDEBUG=-all', 'HOME=/tmp']

ROW = 'def w(i: u64, row: MutBytes) : u64 requires byteLen(row) = 8 := let s := byteSet(row, 0, i % 256); 0\n'
ID = 'def id(i: u64) : u64 := i\n'
G = 'partial def g() : u64 := '
SHAPE = 'a parallel worker takes'
BOUND = "cannot prove the worker's requirement for every index"
POST = 'cannot prove postcondition'
SHARED = 'while shared reads are live'

# (what, program, message)
REJECTED = [
    ('rows longer than the buffer', ROW + G + 'let b := parRows(byteBuf(63), 8, 8, w); byteBufLen(b)',
     'cannot prove count * width <= byteBufLen(bytes)'),
    ('count * width wraps to 0', ROW + G + 'let b := parRows(byteBuf(64), 2305843009213693952, 8, w); byteBufLen(b)',
     'cannot prove multiplication fits u64'),
    ('rows of another width', ROW + G + 'let b := parRows(byteBuf(64), 4, 16, w); byteBufLen(b)', BOUND),
    ('rows that are empty', 'def w(i: u64, row: MutBytes) : u64 requires 0 < byteLen(row) := let s := byteSet(row, 0, 1); 0\n'
     + G + 'let b := parRows(byteBuf(64), 8, 0, w); byteBufLen(b)', BOUND),
    ('an index beyond the requirement', 'def w(i: u64, row: MutBytes) : u64 requires i < 4 := 0\n'
     + G + 'let b := parRows(byteBuf(64), 8, 8, w); byteBufLen(b)', BOUND),
    ('a requirement on a shared value', 'def w(i: u64, a: Bytes) : u64 requires i < byteLen(a) := byteGet(a, i)\n'
     + G + 'let b := byteBuf(64); parSum(65, w, byteBufBytes(b))', BOUND),
    ('a write outside the row', 'def w(i: u64, row: MutBytes) : u64 requires byteLen(row) = 8 := let s := byteSet(row, 8, 1); 0',
     'cannot prove byte slice index < length'),
    ('a worker that reads what others write',
     'def w(i: u64, row: MutBytes, a: Bytes) : u64 := byteLen(a)\n'
     + G + 'let b := byteBuf(64); let c := parRows(b, 8, 8, w, byteBufBytes(b)); byteBufLen(c)', SHARED),
    ('the same through a name', 'def w(i: u64, row: MutBytes, a: Bytes) : u64 := byteLen(a)\n'
     + G + 'let b := byteBuf(64); let v := byteBufBytes(b); let c := parRows(b, 8, 8, w, v); byteBufLen(c)', SHARED),
    ('the same with words', 'def w(i: u64, m: Atomics, v: View) : u64 := 0\n'
     'partial def g() : u64 uses [Atomic] := let b := buffer(4); let c := parFor(b, 4, w, borrow(b)); len(c)', SHARED),
    ('writable bytes for all workers', 'def w(i: u64, row: MutBytes, o: MutBytes) : u64 := 0\n'
     + G + 'let c := byteBuf(8); let b := parRows(byteBuf(64), 8, 8, w, byteBufMut(c)); byteBufLen(b)', SHAPE),
    ('the buffer after it was given away', ROW + G + 'let b := byteBuf(64); let c := parRows(b, 8, 8, w); byteBufLen(b)',
     'use of moved ByteBuf'),
    ('a missing shared value', 'def w(i: u64, row: MutBytes, k: u64) : u64 := 0\n'
     + G + 'let b := parRows(byteBuf(64), 8, 8, w); byteBufLen(b)', 'too few arguments'),
    ('a shared value too many', ROW + G + 'let b := parRows(byteBuf(64), 8, 8, w, 3); byteBufLen(b)', 'too many arguments'),
    ('five shared values', 'def w(i: u64, a: u64, b: u64, c: u64, d: u64, e: u64) : u64 := i\n' + G + 'parSum(8, w, 1, 2, 3, 4, 5)', SHAPE),
    ('a shared value of another type', 'def w(i: u64, a: Bytes) : u64 := i\n' + G + 'parSum(8, w, 1)', 'expected Bytes'),
    ('a worker without a row', ID + G + 'let b := parRows(byteBuf(64), 8, 8, id); byteBufLen(b)', SHAPE),
    ('a worker that returns bool', 'def w(i: u64) : bool := i = 0\n' + G + 'parSum(8, w)', SHAPE),
    ('a worker that prints', 'partial def w(i: u64) : u64 uses [Console.Write] := printWord(i)\n'
     'partial def g() : u64 uses [Console.Write] := parSum(8, w)', SHAPE),
    ('an effect the caller does not name', 'def w(i: u64, m: Atomics) : u64 uses [Atomic] requires len(m) = 1 := atomicAdd(m, 0, i)\n'
     'def g() : Buffer := parFor(buffer(1), 4, w)', 'atomic operations require uses [Atomic]'),
    ('a theorem about a def with a partial worker', 'partial def w(i: u64) : u64 := i\ndef f(n: u64) : u64 := parSum(n, w)\n'
     'theorem t(n: u64) : f(n) < 9 := by decide', 'a theorem, a contract or a package cannot call `f`'),
    ('a contract about a def with a partial worker', 'partial def w(i: u64) : u64 := i\ndef f(n: u64) : u64 := parSum(n, w)\n'
     'def g(n: u64) : u64 requires f(n) = 1 := 1', 'a theorem, a contract or a package cannot call `f`'),
    ('no worker', G + 'parSum(8)', 'expected parFor(owner, count, worker, ...)'),
    ('a loop in a contract', ID + 'def f(n: u64) : u64 requires parSum(n, id) < 5 := n', 'cannot appear in contracts or theorems'),
    # What the workers computed is unknown.
    ('bytes as they were before', ROW + 'partial def g() : u64 ensures result = 5 :=\n'
     '  let b := parRows(byteBufFill(64, 5), 8, 8, w); let x := byteBufGet(b, 0); x', POST),
    ('two sums that differ', ID + 'partial def g() : u64 ensures result = 0 :=\n'
     '  let a := parSum(3, id); let b := parSum(4, id); Bit.sub(a, b)', POST),
    ('one function that sums for two counts', ID + 'def f(n: u64) : u64 := parSum(n, id)\n'
     'def g() : u64 ensures result = 0 := let a := f(1); let b := f(2); Bit.sub(a, b)', POST),
    ('a theorem about a sum', ID + 'def f(n: u64) : u64 := parSum(n, id)\n'
     'theorem t(a: u64, b: u64) : f(a) = f(b) := by decide', 'the proof does not know the value of this function'),
    ('false after the rows', ROW + 'partial def g() : u64 ensures false := let b := parRows(byteBuf(64), 8, 8, w); byteBufLen(b)', POST),
    ('false after a sum', ID + 'partial def g(a: u64) : u64 ensures false := parSum(a, id)', POST),
]

ACCEPTED = [
    ('the length stays', ROW + 'partial def g() : u64 ensures result = 64 := let b := parRows(byteBuf(64), 8, 8, w); byteBufLen(b)'),
    ('fewer rows than fit', ROW + 'partial def g(n: u64) : u64 requires n <= 8 := let b := parRows(byteBuf(71), n, 8, w); byteBufLen(b)'),
    ('requirements on shared values', 'def w(i: u64, v: Bytes, k: u64) : u64 requires i < byteLen(v) && k = 3 := byteGet(v, i)\n'
     'partial def g(v: Bytes) : u64 requires byteLen(v) = 10 := parSum(10, w, v, 3)'),
    ('a total definition', ID + 'def f(n: u64) : u64 := parSum(n, id)'),
]

SHAPES = """def sum7(i: u64, a: u64, b: u64, c: u64, d: u64) : u64 := Bit.add(Bit.mul(i, a), Bit.xor(b, Bit.add(Bit.mul(c, 3), Bit.mul(d, 5))))

def tally(i: u64, m: Atomics, v: View, k: u64) : u64 uses [Atomic]
  requires len(m) = 2 && i < len(v)
:= let a := atomicAdd(m, 0, Bit.mul(get(v, i), k)); atomicAdd(m, 1, 1)

def tally4(i: u64, m: Atomics, v: View, k: u64, j: u64, w: View) : u64 uses [Atomic]
  requires len(m) = 2 && i < len(v) && i < len(w)
:= let a := atomicAdd(m, 0, Bit.add(Bit.mul(get(v, i), k), Bit.mul(get(w, i), j))); atomicAdd(m, 1, 1)

def bump(i: u64, m: Atomics) : u64 uses [Atomic] requires len(m) = 2 := atomicAdd(m, 0, i)

partial def put8(row: MutBytes, x: u64, j: u64) : u64 requires j <= 8 && byteLen(row) = 8
:= if j = 8 then 0 else let s := byteSet(row, j, x % 256); put8(row, x / 256, j + 1)

partial def row4(i: u64, row: MutBytes, v: View, a: Bytes, k: u64, j: u64) : u64
  requires byteLen(row) = 8 && i < len(v) && i < byteLen(a)
:= put8(row, Bit.add(Bit.mul(get(v, i), k), Bit.add(byteGet(a, i), j)), 0)

partial def fold(b: Bytes, i: u64, acc: u64) : u64 requires i <= byteLen(b)
:= if i = byteLen(b) then acc else fold(b, i + 1, Bit.add(Bit.mul(acc, 1099511628211), byteGet(b, i)))

partial def again(n: u64, k: u64, acc: u64) : u64
:= if n = 0 then acc else again(n - 1, Bit.add(k, 1), Bit.add(acc, parSum(n, sum7, k, n, acc, 9)))

def sq(i: u64) : u64 := Bit.mul(i, i)
def outer(i: u64) : u64 := parSum(i, sq)

partial def main() : u64 uses [Console.Write, Atomic] :=
  let v := parMapInPlace(buffer(5000), sq);
  let w := set(set(buffer(5000), 17, 99), 4999, 12345);
  let v1 := set(set(v, 3, 77), 4998, 1234567);
  let t := parFor(buffer(2), 5000, tally, borrow(v1), 7);
  let p := printWord(get(t, 0)); let p1 := printWord(get(t, 1));
  let u := parFor(t, 5000, tally4, borrow(v1), 11, 13, borrow(w));
  let q := printWord(get(u, 0)); let q1 := printWord(get(u, 1));
  let x := parFor(u, 100000, bump);
  let r := printWord(get(x, 0));
  let s := printWord(parSum(200000, sum7, 3, 5, 7, 11));
  let a := byteBufFill(5000, 200);
  let b := parRows(byteBuf(40000), 5000, 8, row4, borrow(v1), byteBufBytes(a), 1000003, 41);
  let y := printWord(fold(byteBufBytes(b), 0, 0));
  let z := printWord(again(50, 1, 0));
  let n := printWord(parSum(300, outer));
  let e := printWord(parSum(0, sq));
  0
"""

PICTURE = """partial def fillRow(row: MutBytes, y: u64, j: u64) : u64
  requires y < 100000 && j <= byteLen(row)
:= if j >= byteLen(row) then 0 else let s := byteSet(row, j, Bit.xor(y, j) % 256); fillRow(row, y, j + 1)

partial def pattern(y: u64, row: MutBytes) : u64
  requires y < 100000 && byteLen(row) = 640
:= fillRow(row, y, 0)

partial def addFrom(row: MutBytes, a: Bytes, b: Bytes, k: u64, o: u64, j: u64) : u64
  requires byteLen(a) = 307200 && byteLen(b) = 307200 && o <= 306560 && j <= 640 && byteLen(row) = 640
:= if j = 640 then 0 else let s := byteSet(row, j, Bit.add(byteGet(a, o + j), Bit.mul(byteGet(b, o + j), k)) % 256); addFrom(row, a, b, k, o, j + 1)

partial def addRow(y: u64, row: MutBytes, a: Bytes, b: Bytes, k: u64) : u64
  requires y < 480 && byteLen(row) = 640 && byteLen(a) = 307200 && byteLen(b) = 307200
:= addFrom(row, a, b, k, y * 640, 0)

def square(i: u64) : u64 := Bit.mul(i, i)

partial def total(b: Bytes, i: u64, n: u64, acc: u64) : u64
  requires i <= n && n <= byteLen(b)
:= if i = n then acc else total(b, i + 1, n, Bit.add(Bit.mul(acc, 31), byteGet(b, i)))

def at(i: u64, b: Bytes, k: u64) : u64 := if i < byteLen(b) then Bit.mul(byteGet(b, i), k) else 0

partial def main() : u64 uses [Console.Write] :=
  let a := parRows(byteBuf(307200), 480, 640, pattern);
  let b := parRows(byteBuf(307200), 480, 640, pattern);
  let c := parRows(byteBuf(307200), 480, 640, addRow, byteBufBytes(a), byteBufBytes(b), 3);
  let p := printWord(total(byteBufBytes(c), 0, 307200, 0));
  let q := printWord(parSum(1000000, square));
  let r := printWord(parSum(byteBufLen(c), at, byteBufBytes(c), 7));
  0
"""


def shapes():
    v, w = [0] * 5000, [0] * 5000
    v[3], v[4998], w[17], w[4999] = 77, 1234567, 99, 12345

    def s7(i, a, b, c, d):
        return (i * a % M + (b ^ ((c * 3 + d * 5) % M))) % M

    total = sum(x * 7 for x in v)
    out = [total, 5000]
    total += sum(x * 11 + y * 13 for x, y in zip(v, w))
    out += [total, 10000, total + sum(range(100000)), sum(s7(i, 3, 5, 7, 11) for i in range(200000)) % M]
    h = 0
    for x in v:
        for c in ((x * 1000003 + 241) % M).to_bytes(8, 'little'):
            h = (h * 1099511628211 + c) % M
    acc = 0
    for k, n in enumerate(range(50, 0, -1), 1):
        acc = (acc + sum(s7(i, k, n, acc, 9) for i in range(n))) % M
    return out + [h, acc, sum(sum(j * j for j in range(i)) for i in range(300)), 0]


def picture():
    b = [(x + 3 * x) % 256 for x in ((y ^ j) % 256 for y in range(480) for j in range(640))]
    h = 0
    for x in b:
        h = (h * 31 + x) % M
    return [h, sum(i * i for i in range(10**6)) % M, sum(b) * 7]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--firec', type=Path, default=ROOT / '.fire-build/firec')
    ap.add_argument('--arm64', action='store_true', help='also run the Linux ARM64 code under qemu-aarch64')
    ap.add_argument('--windows', action='store_true', help='also run the Windows x64 code under wine')
    a = ap.parse_args()
    bad = 0

    def check(source):
        p = subprocess.run([a.firec, '--check'], input=source.encode(), capture_output=True, timeout=300)
        return p.returncode, p.stderr.decode(errors='replace')

    empty = '\npartial def main() : u64 := 0\n'
    for name, source, message in REJECTED:
        code, err = check(source + empty)
        if code == 0 or message not in err:
            bad += 1
            print(f'NOT REJECTED as expected: {name}\n  want: {message}\n  got ({code}): {err[:300]}')
    for name, source in ACCEPTED:
        code, err = check(source + empty)
        if code:
            bad += 1
            print(f'REJECTED: {name}\n  {err[:300]}')
    for source in (SHAPES, PICTURE):
        code, err = check(source)
        if code:
            bad += 1
            print(f'REJECTED: {err[:300]}')
    # Weakening one line of an accepted program must be noticed.
    mutations = [
        (PICTURE, 'b := parRows(byteBuf(307200), 480, 640, pattern)', 'b := parRows(byteBuf(307199), 480, 640, pattern)'),
        (PICTURE, '480, 640, addRow', '481, 640, addRow'),
        (PICTURE, '480, 640, addRow', '240, 1280, addRow'),
        (PICTURE, 'let a := parRows(byteBuf(307200)', 'let a := parRows(byteBuf(307201)'),
        (PICTURE, 'if j = 640 then 0', 'if j = 641 then 0'),
        (PICTURE, 'y * 640, 0)', 'y * 641, 0)'),
        (SHAPES, 'parFor(buffer(2), 5000, tally,', 'parFor(buffer(2), 5001, tally,'),
        (SHAPES, 'parFor(buffer(2), 5000, tally,', 'parFor(buffer(3), 5000, tally,'),
        (SHAPES, 'let a := byteBufFill(5000, 200)', 'let a := byteBufFill(4999, 200)'),
    ]
    for source, old, new in mutations:
        assert source.count(old) == 1, old
        if check(source.replace(old, new))[0] == 0:
            bad += 1
            print(f'MUTATION NOT NOTICED: {old} -> {new}')

    link = {
        'native': ([], None, []),
        'arm64': (['--linux-arm64'], ['aarch64-linux-gnu-gcc', '-static'], ['qemu-aarch64']),
        'windows': (['--windows-x64'], ['x86_64-w64-mingw32-gcc'], None)}
    ran = []
    with tempfile.TemporaryDirectory(prefix='fire-parallel-') as tmp:
        for target in ['native'] + ['arm64'] * a.arm64 + ['windows'] * a.windows:
            flags, cc, runner = link[target]
            runner = [*WINE, f'WINEPREFIX={tmp}/wine', 'wine'] if runner is None else runner
            for name, source, want in (('shapes', SHAPES, shapes()), ('picture', PICTURE, picture())):
                obj, exe = Path(tmp) / f'{name}.o', Path(tmp) / f'{name}.exe'
                p = subprocess.run([a.firec, *flags], input=source.encode(), capture_output=True, check=True)
                obj.write_bytes(p.stdout)
                if cc is None:
                    subprocess.run(['sh', ROOT / 'bootstrap/link.sh', 'program', obj, exe], check=True)
                else:
                    shims = ('os_win' if target == 'windows' else 'os', 'heap', 'float')
                    subprocess.run([*cc, '-O2', '-w', '-o', exe, obj, *(ROOT / f'runtime/{s}.c' for s in shims), '-lm', '-pthread'], check=True)
                # Threads take the blocks in another order each time; one processor starts none.
                runs = [runner] * 20
                if target == 'native' and shutil.which('taskset'):
                    runs += [['taskset', '-c', '0']]
                for r in runs[:3] if target == 'windows' else runs:
                    got = subprocess.run([*r, exe], capture_output=True, text=True, timeout=300)
                    if got.returncode or list(map(int, got.stdout.split())) != want:
                        bad += 1
                        print(f'WRONG RESULT: {name} on {target}: {got.stdout.split()} {got.stderr[:200]}, want {want}')
                        break
            ran.append(platform.machine() if target == 'native' else target)
    if bad:
        raise SystemExit(f'{bad} parallel checks failed')
    print(f'PASS parallel: {len(REJECTED)} rejected, {len(mutations)} mutations noticed, exact results on {", ".join(ran)}')


if __name__ == '__main__':
    main()
