#!/usr/bin/env python3
"""Postconditions on partial definitions (loops): accepted, rejected and executed.

`ensures` on a `partial def` means: if the call returns, the property holds. Each
return path has to prove it, and may use it for the recursive calls on that path.
Every rejected program below is a one-edit mutation of an accepted one.
"""
from pathlib import Path
import os
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FIREC = str(ROOT / ('firec.cmd' if os.name == 'nt' else 'firec'))

COUNT = '''partial def count(b: Bytes, i: u64, acc: u64) : u64
  requires i <= byteLen(b) && acc <= i
  ensures result <= byteLen(b)
:= if i >= byteLen(b) then acc else count(b, i + 1, if byteGet(b, i) = 10 then acc + 1 else acc)
'''
FIND = '''partial def find(b: Bytes, i: u64, c: u64) : u64
  requires i <= byteLen(b)
  ensures i <= result && result <= byteLen(b)
  ensures result = byteLen(b) || byteGet(b, result) = c
:= if i = byteLen(b) then i else if byteGet(b, i) = c then i else find(b, i + 1, c)
'''
USE = '''partial def use(b: Bytes) : u64 :=
  let i := find(b, 0, 58);
  if i < byteLen(b) then byteGet(b, i) else 0
'''
PUSH = '''partial def pushAll(b: ByteBuf, i: u64) : ByteBuf
  requires byteBufLen(b) = i && i <= 100
  ensures byteBufLen(result) = 100
:= if i = 100 then b else pushAll(byteBufPush(b, i), i + 1)
partial def last() : u64 :=
  let b := pushAll(byteBuf(0), 0);
  let r := byteBufGet(b, 99);
  let d := byteBufDrop(b);
  r
'''
GCD = '''partial def gcd(a: u64, b: u64) : u64
  requires a > 0 || b > 0
  ensures result > 0
:= if b = 0 then a else gcd(b, a % b)
partial def ratio(a: u64, b: u64) : u64
  requires b > 0
:= a / gcd(a, b)
'''
SPIN = '''partial def spin(x: u64) : u64
  ensures false
:= if x = 1 then spin(x) else spin(x)
'''
DEAD = SPIN + '''partial def after(b: Bytes) : u64 :=
  let unused := spin(0);
  byteGet(b, 1000000)
partial def main() : u64 :=
  let b := byteBuf(1);
  let r := after(byteBufBytes(b));
  let d := byteBufDrop(b);
  r
'''
ACCEPT = {
    'count': COUNT, 'find': FIND + USE, 'push': PUSH, 'gcd': GCD, 'diverges': SPIN,
    'let tail': '''partial def f(x: u64) : u64
  ensures result = 0
:= let y := x / 2; if y = 0 then 0 else let z := y - 1; f(z)
''',
    'nested call': '''partial def f(x: u64) : u64
  ensures result <= 1
:= if x < 2 then x else f(f(x - 1))
''',
    'constant product': '''partial def f(n: u64, x: u64) : u64
  requires n <= 1000 && x <= n * 255
  ensures result <= n * 255
:= if x < 7 then x else f(n, x - 7)
''',
}
POST = 'cannot prove postcondition'
REJECT = {
    'off by one bound': (COUNT.replace('result <= byteLen', 'result < byteLen'), POST),
    'wrong base value': (COUNT.replace('then acc else', 'then acc + 1 else'), POST),
    'one bad return': (FIND.replace('= c then i else', '= c then 0 else'), POST),
    'wrong byte': (FIND.replace('byteGet(b, i) = c', 'byteGet(b, i) != c'), POST),
    'unproved caller': (FIND.replace('  ensures i <= result && result <= byteLen(b)\n', '') + '''partial def use(b: Bytes) : u64 :=
  byteGet(b, find(b, 0, 58))
''', None),
    'dropped promise': (PUSH.replace('  ensures byteBufLen(result) = 100\n', ''), None),
    'short loop': (PUSH.replace('if i = 100', 'if i = 99'), POST),
    'zero': (GCD.replace('then a else', 'then 0 else'), POST),
    'missing promise': (GCD.replace('  ensures result > 0\n', ''), 'divisor is nonzero'),
    'broken recursive requirement': ('''partial def f(x: u64) : u64
  requires x > 0
  ensures result = 1
:= if x = 1 then 1 else f(x - 2)
''', 'cannot prove call requirement'),
    # The fact from the call in one branch must not reach the other branch or the code after it.
    'branch leak': (SPIN + '''partial def f(x: u64, b: Bytes) : u64 :=
  let y := if x = 0 then spin(1) else 0;
  byteGet(b, y)
''', None),
    'short-circuit leak': (SPIN + '''partial def f(x: u64, b: Bytes) : u64 :=
  if x = 0 && spin(1) = 0 then 0 else byteGet(b, 0)
''', None),
    'order': (SPIN + '''partial def f(b: Bytes) : u64 :=
  let y := byteGet(b, 0);
  let z := spin(1);
  y
''', None),
    'partial call in a contract': (SPIN + '''def f(x: u64) : u64
  ensures result = spin(x)
:= x
''', None),
    'partial call in a theorem': (SPIN + '''theorem t(x: u64) : spin(x) = x := by decide
''', None),
    'mutable buffer contents': ('''partial def f(m: MutBytes) : u64
  requires byteLen(m) > 0
  ensures byteGet(m, 0) = 1
:= let w := byteSet(m, 0, 1); 0
''', 'cannot be used in contracts'),
    'growing buffer': ('''partial def f(m: MutByteBuf, x: u64) : u64
  ensures result = 0
:= 0
''', 'cannot promise postconditions'),
}
RUN = PUSH + GCD + FIND + USE + '''partial def text() : u64 :=
  let b := byteBufAppend(byteBuf(0), lit("ab:c"));
  let r := use(byteBufBytes(b));
  let d := byteBufDrop(b);
  r
#eval last()
#eval gcd(12, 18)
#eval ratio(12, 18)
#eval text()
'''


def check(path: Path, text: str) -> subprocess.CompletedProcess:
    path.write_text(text)
    return subprocess.run([FIREC, 'check', str(path)], cwd=ROOT, capture_output=True, text=True, timeout=300)


def main() -> None:
    with tempfile.TemporaryDirectory(prefix='fire-posts-') as scratch:
        src = Path(scratch) / 'main.fire'
        for name, text in ACCEPT.items():
            r = check(src, text)
            assert r.returncode == 0, f'{name}: {r.stdout}{r.stderr}'
        for name, (text, message) in REJECT.items():
            r = check(src, text)
            out = r.stdout + r.stderr
            assert r.returncode != 0, f'{name}: accepted'
            assert 'inconclusive' not in out, f'{name}: {out}'
            assert message is None or message in out, f'{name}: {out}'
        exe = Path(scratch) / ('main.exe' if os.name == 'nt' else 'main')
        src.write_text(RUN)
        r = subprocess.run([FIREC, 'build', str(src), '-o', str(exe)], cwd=ROOT, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        r = subprocess.run([str(exe)], capture_output=True, text=True, timeout=30)
        assert r.stdout.split('\n')[:4] == ['last() = 99', 'gcd(12, 18) = 6', 'ratio(12, 18) = 2', 'text() = 58'], r.stdout
        # Facts from a call that never returns are safe only if the call itself is kept, before later loads.
        for flags in ([], ['--release']):
            src.write_text(DEAD)
            r = subprocess.run([FIREC, 'build', *flags, str(src), '-o', str(exe)], cwd=ROOT, capture_output=True, text=True)
            assert r.returncode == 0, r.stderr
            try:
                r = subprocess.run([str(exe)], capture_output=True, timeout=2)
                raise AssertionError(f'diverging call was dropped: exit {r.returncode}')
            except subprocess.TimeoutExpired:
                pass
    print(f'partial postconditions: {len(ACCEPT)} accepted, {len(REJECT)} rejected, values and divergence OK')


if __name__ == '__main__':
    main()
