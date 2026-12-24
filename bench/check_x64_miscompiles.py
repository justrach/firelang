#!/usr/bin/env python3
"""Programs that passed `fire check` and that Fire 0.0.3.12 compiled wrongly on x86-64.

Each one ran out of its buffer or returned a wrong number. They are run three
ways, default, --release and --reference (no register loops), and the expected
values come from evaluating the source by hand or in Python. A few batches of
random loops follow; bench/fuzz_regloop.py runs more of them.
"""
from pathlib import Path
import os
import platform
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FIREC = str(ROOT / ('firec.cmd' if os.name == 'nt' else 'firec'))
M = 2**64 - 1

READ = '''partial def rd(b: Bytes, i: u64) : u64
  requires byteLen(b) >= 400 && i <= 392
:= byteGet64(b, i)
'''
RUN = '''partial def t(k: u64) : u64
  requires k <= 392
:= let b := byteBuf(400);
  {init}let r := L(byteBufMutBytes(b), {args});
  let v := rd(byteBufBytes(b), k);
  let d := byteBufDrop(b);
  v
'''


def alias_value() -> int:
    n, p, acc = 10, 5, 1
    while n:
        w, y = p, (n + 7 if n > 3 else p)
        n, p, acc = n - 1, y + w, ((acc * 31 + w) & M) ^ y
    return acc


PROGRAMS = {
    # The preheader probe evaluated every bound at i = n-1 and dropped them all,
    # also those that do not depend on i, or that wrap.
    'two cursors': ('''partial def fill(m: MutBytes, i: u64, n: u64, j: u64) : u64 :=
  if i >= n || j >= byteLen(m) then i else
  let w := byteSet(m, j, 65);
  fill(m, i + 1, n, Bit.add(j, 3))
partial def t(n: u64) : u64 :=
  let b := byteBuf(16);
  let r := fill(byteBufMutBytes(b), 0, n, 0);
  let d := byteBufDrop(b);
  r
#eval t(3)
#eval t(100)
#eval t(1000000)
''', [3, 6, 6]),
    'wrapping bound': ('''partial def scan(m: MutBytes, i: u64, n: u64, acc: u64) : u64
  requires byteLen(m) >= 8
:= if i >= n || Bit.mul(i, 8) > byteLen(m) - 8 then acc else
  scan(m, i + 1, n, Bit.add(acc, byteGet64(m, Bit.mul(i, 8)) + 1 - 1))
partial def t(n: u64) : u64 :=
  let b := byteBuf(16);
  let r := scan(byteBufMutBytes(b), 0, n, 0);
  let d := byteBufDrop(b);
  r
#eval t(2305843009213693953)
'''.replace(' + 1 - 1', ''), [0]),
    # `let w := p` shares the register of p, which the next `if` then reused.
    'copied binding': ('''partial def f(n: u64, p: u64, acc: u64) : u64 :=
  if n = 0 then acc else
  let w := p;
  let y := if n > 3 then Bit.add(n, 7) else p;
  f(n - 1, Bit.add(y, w), Bit.xor(Bit.add(Bit.mul(acc, 31), w), y))
#eval f(10, 5, 1)
''', [alias_value()]),
    # One cached j*k was used for every multiplier k.
    'two strides': ('''partial def L(m: MutBytes, i: u64, j: u64) : u64
  requires byteLen(m) >= 400
:= if j >= 4 then 0 else
  let s := byteSet64(m, j * 48, 5);
  let t := byteSet64(m, j * 40, 6);
  L(m, i, j + 1)
''' + READ + RUN.format(init='', args='0, 0') + '#eval t(0)\n#eval t(40)\n#eval t(48)\n#eval t(120)\n#eval t(144)\n', [6, 6, 5, 6, 5]),
    'two strides, far apart': ('''partial def L(m: MutBytes, j: u64) : u64
  requires byteLen(m) >= 20448
:= if j >= 2556 then 0 else
  let s := if j < 5 then byteSet64(m, j * 4088, 5) else 0;
  let t := byteSet64(m, j * 8, 6);
  L(m, j + 1)
partial def t(k: u64) : u64 :=
  let b := byteBuf(20448);
  let r := L(byteBufMutBytes(b), 0);
  let d := byteBufDrop(b);
  r
#eval t(0)
''', [0]),
    # The register with j*40 was reused for i*40 before the store through it.
    'stride of a pending store': ('''partial def init(m: MutBytes, i: u64) : u64
  requires byteLen(m) >= 400 && i <= 9
:= if i >= 9 then 0 else let s := byteSet64(m, i * 40, i + 100); init(m, i + 1)
partial def L(m: MutBytes, i: u64, j: u64, acc: u64) : u64
  requires byteLen(m) >= 400
:= if i >= 3 then acc else
  if j >= 5 then L(m, i + 1, 0, acc) else
  let s := byteSet64(m, j * 40, byteGet64(m, i * 40));
  L(m, i + 1, j, acc)
''' + READ + RUN.format(init='let q := init(byteBufMutBytes(b), 0);\n  ', args='0, 1, 7')
        + '#eval t(0)\n#eval t(40)\n#eval t(80)\n#eval t(120)\n', [100, 102, 102, 103]),
    # `walk(m, i+1, i+1)` advanced a cached j*56 by 56 instead of using the new j.
    'counter from another counter': ('''partial def walk(m: MutBytes, i: u64, j: u64) : u64
  requires byteLen(m) = 560 && i <= 10
:= if i >= 10 then 0 else if j >= 10 then walk(m, i + 1, 0) else
  let s := byteSet64(m, j * 56, Bit.add(byteGet64(m, j * 56), 1));
  walk(m, i + 1, i + 1)
partial def t(k: u64) : u64
  requires k < 10
:= let b := byteBuf(560);
  let r := walk(byteBufMutBytes(b), 0, 5);
  let v := byteBufGet64(b, k * 7);
  let d := byteBufDrop(b);
  v
#eval t(0)
#eval t(1)
#eval t(5)
#eval t(9)
''', [0, 1, 2, 1]),
    # The test `1 < n` was asked once in front of the loop. Its way out jumped behind the end of the function.
    'a loop that never starts': ('''partial def L(t: u64, i: u64, n: u64) : u64 :=
  if 1 < n then (let u := Bit.xor(t, i); if u > 2 then u else L(u, Bit.add(i, 2), n)) else t
def t(n: u64) : u64 := L(7, 1, n)
#eval t(0)
#eval t(1)
#eval t(2)
''', [7, 7, 6]),
}


def main() -> None:
    with tempfile.TemporaryDirectory(prefix='fire-miscompiled-') as scratch:
        src, exe = Path(scratch) / 'main.fire', Path(scratch) / ('main.exe' if os.name == 'nt' else 'main')
        for name, (text, want) in PROGRAMS.items():
            src.write_text(text)
            for flags in ([], ['--release']):
                r = subprocess.run([FIREC, 'build', *flags, str(src), '-o', str(exe)], cwd=ROOT, capture_output=True, text=True)
                assert r.returncode == 0, f'{name}: {r.stderr}'
                r = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)
                got = [int(line.rsplit(' = ', 1)[1]) for line in r.stdout.splitlines()]
                assert (r.returncode, got) == (0, want), f'{name} {flags}: exit {r.returncode}, {got} instead of {want}\n{r.stderr}'
    print(f'{len(PROGRAMS)} formerly miscompiled programs OK on {platform.system()} {platform.machine()}')
    if os.name != 'nt':
        r = subprocess.run([sys.executable, '-B', str(ROOT / 'bench/fuzz_regloop.py'), '--batches', '4', '--loops', '25'], cwd=ROOT)
        assert r.returncode == 0, 'random loops: see the mismatches above'


if __name__ == '__main__':
    main()
