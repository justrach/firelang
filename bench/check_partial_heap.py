#!/usr/bin/env python3
"""Check owned storage in partial definitions: a self-tail call may reuse the
frame only when no argument borrows from that frame or from an owner it frees,
and Buffers may be moved, returned and dropped there, and returned by functions
that throw. No program may use more than 400 MB, which one that forgets to free does."""
from pathlib import Path
import os
import platform
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FIREC = ROOT / '.fire-build/firec'
RUNTIME = [str(ROOT / 'runtime' / name) for name in ('heap.c', 'os.c', 'float.c')]

LSTAT = ('try Io.lstat(lit("."), mutStat({0})) catch Io.Missing then 1 catch Io.Denied then 1 '
         'catch Io.Invalid then 1 catch Io.Failure then 1')

# name, source, printed values
RUNS = [
    ('a borrow of the owner that the jump would free', '''
partial def last(n: u64, b: ByteBuf, s: Bytes) : u64 :=
  if n = 0 then (if byteLen(s) > 0 then byteGet(s, 0) else 999) else
  let c := byteBufSet(byteBuf(100000), 0, 7);
  if n = 1 then last(n - 1, c, byteBufBytes(b)) else last(n - 1, c, s)
partial def start(n: u64) : u64 := last(n, byteBufSet(byteBuf(100000), 0, 65), lit("zz"))
#eval start(0)
#eval start(1)
#eval start(3)
''', ['122', '65', '7']),
    ('a Stat slot that the next iteration would clear', f'''
partial def step(n: u64, old: Stat) : u64 uses [Io] :=
  let before := statMode(old);
  let new := statNew();
  let after := statMode(old);
  if n = 0 then (if before = after then 1 else 777) else
  let r := {LSTAT.format('new')};
  step(n - 1, new)
partial def start(n: u64) : u64 uses [Io] :=
  let s := statNew();
  let r := {LSTAT.format('s')};
  step(n, s)
#eval start(3)
''', ['1']),
    ('a slice slot that the next iteration would overwrite', '''
partial def lens(n: u64, b: ByteBuf, s: Bytes, acc: u64) : u64 :=
  if n = 0 then acc else
  if n <= byteBufLen(b) then lens(n - 1, byteBuf(5), byteBufSlice(b, 0, n), Bit.add(Bit.mul(acc, 10), byteLen(s)))
  else lens(n - 1, byteBuf(5), s, acc)
#eval lens(5, byteBuf(5), lit("1234567"), 0)
''', ['75432']),
    ('Buffers moved, borrowed and dropped by partial loops', '''
partial def fillLoop(b: Buffer, i: u64, n: u64) : u64 :=
  if i < n && i < len(b) then fillLoop(set(b, i, Bit.mul(i, i)), i + 1, n)
  else let r := if len(b) > 3 then get(b, 3) else 0; let d := drop(b); r
partial def sumView(v: View, i: u64, acc: u64) : u64 :=
  if i < len(v) then sumView(v, i + 1, Bit.add(acc, get(v, i))) else acc
partial def outer(n: u64, acc: u64) : u64 :=
  if n = 0 then acc else
  let b := buffer(n);
  let c := if n > 1 then set(b, 1, n) else b;
  let s := sumView(borrow(c), 0, 0);
  outer(n - 1, Bit.add(acc, s))
partial def swapOut(n: u64, b: Buffer) : u64 :=
  if n = 0 then (if 0 < len(b) then get(b, 0) else 999) else
  swapOut(n - 1, set(buffer(4), 0, n))
partial def esc(n: u64, b: Buffer, v: View) : u64 :=
  if n = 0 then (if 0 < len(v) then get(v, 0) else 999) else
  let c := set(buffer(100000), 0, 7);
  if n = 1 then esc(n - 1, c, borrow(b)) else esc(n - 1, c, borrow(v))
partial def escMain(n: u64) : u64 := let a := set(buffer(9), 0, 1); esc(n, set(buffer(100000), 0, 65), borrow(a))
#eval fillLoop(buffer(10), 0, 9)
#eval outer(10, 0)
#eval swapOut(5, buffer(1))
#eval escMain(3)
''', ['9', '54', '1', '7']),
    ('Buffers returned by partial loops', '''
partial def fill(b: Buffer, i: u64, n: u64) : Buffer :=
  if i < n && i < len(b) then fill(set(b, i, Bit.mul(i, i)), i + 1, n) else b
partial def fresh(n: u64, b: Buffer) : Buffer :=
  if n = 0 then b else let d := drop(b); fresh(n - 1, set(buffer(3), 0, n))
partial def pick(n: u64, a: Buffer, b: Buffer) : Buffer :=
  if n = 0 then (let d := drop(b); a) else pick(n - 1, b, a)
partial def sum(v: View, i: u64, acc: u64) : u64 := if i < len(v) then sum(v, i + 1, Bit.add(acc, get(v, i))) else acc
partial def go(n: u64) : u64 :=
  let a := fill(buffer(n), 0, n); let s := sum(borrow(a), 0, 0);
  let f := fresh(3, a); let t := sum(borrow(f), 0, 0);
  let p := pick(n, f, set(buffer(2), 1, 50)); Bit.add(Bit.mul(1000000, s), Bit.add(Bit.mul(1000, t), sum(borrow(p), 0, 0)))
#eval go(10)
#eval go(11)
''', ['285001001', '385001050']),
    ('a ByteBuf that a loop moves into a let, which frees it', '''
partial def last(b: ByteBuf, n: u64) : u64 := if n < 2 then (let c := b; byteBufLen(c)) else last(b, n - 1)
partial def once(b: ByteBuf, n: u64) : u64 := let c := b; if n < 2 then n else byteBufLen(c)
partial def many(k: u64, acc: u64) : u64 :=
  if k = 0 then acc else many(k - 1, Bit.add(acc, Bit.add(last(byteBufFill(200000, 7), 3), once(byteBufFill(200000, 7), 5))))
#eval many(3000, 0)
''', ['1200000000']),
    ('a Buffer or an error from a function that throws', '''
def make(n: u64) : Buffer throws [Empty] := if n = 0 then throw Empty else buffer(n)
def size(n: u64) : u64 := let b := try make(n) catch Empty then return 77; len(b)
#eval size(0)
#eval size(3)
''', ['77', '3']),
]


def variants():
    """Every way this host can run one checked program."""
    cc = shutil.which('clang') or shutil.which('gcc')
    yield 'native', [], [cc], []
    yield 'reference', ['--reference'], [cc], []
    cross, qemu = shutil.which('aarch64-linux-gnu-gcc'), shutil.which('qemu-aarch64-static') or shutil.which('qemu-aarch64')
    if platform.machine() == 'x86_64' and cross and qemu:
        yield 'linux-arm64', ['--linux-arm64'], [cross, '-static'], [qemu]


def run_program(work, src):
    for name, flags, cc, prefix in variants():
        compiled = subprocess.run([str(FIREC), *flags], input=src.encode(), capture_output=True)
        assert compiled.returncode == 0, f'{name}: {compiled.stderr.decode().strip()}\n{src}'
        obj, exe = work / 'program.o', work / 'program'
        obj.write_bytes(compiled.stdout)
        subprocess.run([*cc, '-O1', str(obj), *RUNTIME, '-pthread', '-lm', '-o', str(exe)], check=True)
        with (work / 'out').open('w+') as out:
            run = subprocess.Popen([*prefix, str(exe)], stdout=out, stderr=subprocess.STDOUT, cwd=work)
            _, status, used = os.wait4(run.pid, 0)
            run.returncode = status
            out.seek(0)
            text = out.read()
        assert status == 0, f'{name}: status {status}\n{text}\n{src}'
        peak = used.ru_maxrss // (1 << 20 if sys.platform == 'darwin' else 1 << 10)
        assert peak < 400, f'{name}: {peak} MB in use, so something was not freed\n{src}'
        yield name, [line.split(' = ')[-1] for line in text.splitlines()]


def main():
    names = [v[0] for v in variants()]
    with tempfile.TemporaryDirectory(prefix='fire-partial-heap-') as td:
        for what, src, want in RUNS:
            for name, got in run_program(Path(td), src):
                assert got == want, f'{what} ({name}): got {got}, want {want}'
    print(f'PASS: {len(RUNS)} cases on {", ".join(names)}')


if __name__ == '__main__':
    main()
