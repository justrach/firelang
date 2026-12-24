#!/usr/bin/env python3
"""Loops written in other shapes, and small helpers that the compiler inlines (bootstrap/fold.fire).

The register allocators know loops whose self-call is the last else arm. shTail and shNot turn the
other shapes into that one, and foldInline puts small helpers in place of their calls. The programs
print values computed here in Python. Then each rule is broken on purpose, one at a time, and the
programs have to notice (proofs/LoopShape.lean has the rules as theorems, with counterexamples).

usage: check_loop_shape.py [--arm64] [--no-mutations]
"""
import argparse
import os
import platform
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIREC = ROOT / '.fire-build/firec'
RUNTIME = [ROOT / 'runtime' / f'{n}.c' for n in ('os', 'heap', 'float')]
M = (1 << 64) - 1

PROGRAM = '''partial def lt(i: u64, n: u64, s: u64) : u64 := if i < n then lt(i + 1, n, Bit.add(Bit.mul(s, 3), i)) else s
partial def le(i: u64, n: u64, s: u64) : u64 := if i <= n then le(Bit.add(i, 1), n, Bit.add(Bit.mul(s, 3), i)) else s
partial def gt(i: u64, n: u64, s: u64) : u64 := if i > n then gt(i - 1, n, Bit.add(Bit.mul(s, 3), i)) else s
partial def ge(i: u64, n: u64, s: u64) : u64 := if i >= n then (if i = 0 then s else ge(i - 1, n, Bit.add(Bit.mul(s, 3), i))) else s
partial def ne(i: u64, n: u64, s: u64) : u64 := if i != n then ne(Bit.add(i, 1), n, Bit.add(Bit.mul(s, 3), i)) else s
partial def both(i: u64, n: u64, k: u64, s: u64) : u64 := if i < n && s < k then both(i + 1, n, k, Bit.add(s, i)) else Bit.add(Bit.mul(s, 100), i)
partial def either(i: u64, n: u64, k: u64, s: u64) : u64 := if i < n || s < k then either(Bit.add(i, 1), n, k, Bit.add(s, i)) else Bit.add(Bit.mul(s, 100), i)
partial def nested(i: u64, n: u64, s: u64) : u64 :=
  if !(i >= n || !(s != 77)) then
    (let t := Bit.add(s, i); if t % 5 = 3 then nested(i + 1, n, Bit.add(t, 2)) else nested(i + 1, n, t))
  else Bit.add(Bit.mul(s, 100), i)
partial def all(i: u64, n: u64, k: u64) : bool := i >= n || (Bit.mul(i, i) != k && all(i + 1, n, k))
partial def any(i: u64, n: u64, k: u64) : bool := i < n && (Bit.mul(i, i) = k || any(i + 1, n, k))
partial def last(i: u64, n: u64, k: u64) : bool := if i >= n then k > 9 else last(i + 1, n, Bit.mul(k, 3) % 11)
def num(b: bool) : u64 := if b then 1 else 0
partial def truths(n: u64) : u64 :=
  Bit.add(Bit.add(num(all(0, n, 49)), Bit.mul(10, num(any(0, n, 49)))), Bit.mul(100, num(last(0, n, 5))))

def look(m: MutBytes, i: u64) : u64 := if i < byteLen(m) then byteGet(m, i) else 999
def poke(m: MutBytes, i: u64, x: u64) : u64 := if i < byteLen(m) then (let z := byteSet(m, i, 7); x) else 0
def twice(x: u64) : u64 := let d := Bit.add(x, x); Bit.xor(d, Bit.mul(d, x))
partial def walk(m: MutBytes, i: u64, s: u64) : u64 :=
  if i < byteLen(m) then
    (let w := byteSet(m, i, Bit.add(i, 40));
     let old := poke(m, i, look(m, i));
     walk(m, i + 1, Bit.add(Bit.add(Bit.mul(s, 31), old), Bit.add(look(m, i), look(m, Bit.add(i, 60))))))
  else s
partial def helpers(n: u64) : u64 :=
  let b := byteBuf(64);
  let r := walk(byteBufMutBytes(b), 0, 1);
  let d := byteBufDrop(b);
  r
partial def nest(i: u64, d: u64, s: u64) : u64 := if i < 20 then nest(i + 1, twice(Bit.add(d, i)), Bit.add(twice(twice(s)), d)) else Bit.xor(s, d)
'''


# A copy of a helper needs stack slots of its own, and a function has 510 of them.
# The call to deep keeps `large` in a stack frame, which the copies would make too large.
LARGE = '''def mix(z: u64) : u64 :=
  let a := Bit.mul(Bit.xor(z, Bit.shr(z, 30)), 13787848793156543929);
  let b := Bit.mul(Bit.xor(a, Bit.shr(a, 27)), 10723151780598845931);
  Bit.xor(b, Bit.shr(b, 31))
partial def deep(x: u64, k: u64) : u64 := if k = 0 then x else Bit.add(deep(x, k - 1), k)
partial def large(x0: u64) : u64 :=
''' + ''.join(f'  let x{i + 1} := Bit.add(mix(x{i}), {i});\n' for i in range(150)) + '''  let y := deep(x150, 3);
  Bit.xor(x150, y)
'''


def expected():
    def step(i, n, s, more, by):
        while more(i, n):
            i, s = i + by & M, s * 3 + i & M
        return s
    out = []
    for a, n in ((0, 9), (9, 9), (12, 9)):
        out += [(f'lt({a}, {n}, 1)', step(a, n, 1, lambda i, n: i < n, 1)), (f'le({a}, {n}, 1)', step(a, n, 1, lambda i, n: i <= n, 1))]
    for a, n in ((12, 5), (5, 5), (2, 5)):
        out += [(f'gt({a}, {n}, 1)', step(a, n, 1, lambda i, n: i > n, -1)), (f'ge({a}, {n}, 1)', step(a, n, 1, lambda i, n: i >= n, -1))]
    out += [('ne(3, 9, 1)', step(3, 9, 1, lambda i, n: i != n, 1)), ('ne(9, 9, 1)', 1)]
    for n, k in ((30, 100), (5, 100), (30, 0)):
        for name, op in (('both', lambda a, b: a and b), ('either', lambda a, b: a or b)):
            i = s = 0
            while op(i < n, s < k):
                i, s = i + 1, s + i
            out.append((f'{name}(0, {n}, {k}, 0)', s * 100 + i))
    for n in (40, 6):
        i = s = 0
        while not (i >= n or s == 77):
            t = s + i
            i, s = i + 1, t + 2 if t % 5 == 3 else t
        out.append((f'nested(0, {n}, 0)', s * 100 + i))
    for n in (5, 8):
        k = 5
        for _ in range(n):
            k = k * 3 % 11
        out.append((f'truths({n})', int(all(i * i != 49 for i in range(n))) + 10 * any(i * i == 49 for i in range(n)) + 100 * (k > 9)))
    s = 1
    for i in range(64):
        s = s * 31 + (i + 40) + 7 + (0 if i + 60 < 64 else 999) & M
    out.append(('helpers(0)', s))
    twice = lambda x: (2 * x ^ 2 * x * x) & M if x < 1 << 63 else ((2 * x & M) ^ (2 * x & M) * x & M) & M
    d, s = 1, 1
    for i in range(20):
        d, s = twice(d + i & M), twice(twice(s)) + d & M
    out.append(('nest(0, 1, 1)', s ^ d))
    return out


def large():
    x = 1
    for i in range(150):
        a = (x ^ x >> 30) * 13787848793156543929 & M
        b = (a ^ a >> 27) * 10723151780598845931 & M
        x = (b ^ b >> 31) + i & M
    return x ^ (x + 6 & M)


def run(firec, arm64, work, program, want):
    src = program + ''.join(f'#eval {call}\n' for call, _ in want)
    r = subprocess.run([firec, *(['--linux-arm64'] if arm64 else [])], input=src.encode(), capture_output=True)
    if r.returncode:
        return 'rejected: ' + r.stderr.decode(errors='replace')[:300]
    (work / 'a.o').write_bytes(r.stdout)
    cross = arm64 and platform.machine() not in ('arm64', 'aarch64')
    cc = ['aarch64-linux-gnu-gcc', '-static'] if cross else ['cc']
    subprocess.run([*cc, work / 'a.o', *RUNTIME, '-lm', '-pthread', '-o', work / 'a'], check=True, capture_output=True)
    try:
        r = subprocess.run((['qemu-aarch64'] if cross else []) + [work / 'a'], capture_output=True, text=True, timeout=20)
    except subprocess.TimeoutExpired:
        return 'does not end'
    got = [line.rsplit(' = ', 1)[-1] for line in r.stdout.splitlines()]
    wrong = [f'{call} = {g} instead of {w}' for (call, w), g in zip(want, got) if str(w) != g]
    return wrong[0] if wrong else '' if len(got) == len(want) else f'exit status {r.returncode}'


def both(firec, arm64, work):
    got = run(firec, arm64, work, PROGRAM, expected()) or run(firec, arm64, work, LARGE, [('large(1)', large())])
    # 150 calls of `mix` stay calls: as copies they are 300 multiplications and three times the code.
    size = (work / 'a.o').stat().st_size
    return got or (f'{size} bytes for `large`' if size > 14000 else '')


BROKEN = [
    ('< becomes > instead of >=', 'else if a<21 then 37-a else 43-a', 'else if a<21 then(if a=17 then 19 else 37-a)else 43-a'),
    ('&& stays && when negated', 'else if a<21 then 37-a else 43-a', 'else if a<21 then 37-a else a'),
    ('arms swapped, test not negated', '+put(e+4,y)+put(e+2,shNot(e2(e)))', '+put(e+4,y)'),
    ('&& treated as ||', 'if a=21 then y else k,if a=21 then k else y', 'if a=21 then k else y,if a=21 then y else k'),
    ('true answers 0', 'shWord(t,3-a)', 'shWord(t,a-2)'),
    ('a read moves behind a write', '(g&&(y3(c)||y0(b,p)<2)&&(foQu(b,true)||foQu(c,false)))', '(y3(c)||y0(b,p)<2)'),
    ('no limit for the copies', '+foldSize(b)<=430', '+foldSize(b)<=25000'),
    ('the copy keeps the old names', 'if b!=0&&ce(b)=7&&ce(b+9)!=0 then ce(b+9)else e7(j)', 'e7(j)'),
]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--arm64', action='store_true', help='run the Linux ARM64 code (under qemu-aarch64 elsewhere)')
    ap.add_argument('--no-mutations', action='store_true')
    a = ap.parse_args()
    with tempfile.TemporaryDirectory(prefix='fire-shape-') as d:
        work = Path(d)
        got = both(FIREC, a.arm64, work)
        assert not got, got
        print(f'{len(expected()) + 1} calls OK on {"Linux arm64" if a.arm64 else platform.system() + " " + platform.machine()}')
        if a.no_mutations:
            return
        parts = sorted((ROOT / 'bootstrap').glob('*.fire'), key=lambda p: p.name.encode())
        source = ''.join(l for p in parts for l in p.read_text().splitlines(True) if not l.lstrip(' \t').startswith('--'))
        for name, old, new in BROKEN:
            assert source.count(old) == 1, f'{name}: the rule is not where this test expects it'
            (work / 'c.fire').write_text(source.replace(old, new))
            with open(work / 'c.fire') as i, open(work / 'c.o', 'wb') as o:
                subprocess.run([FIREC, '--system'], stdin=i, stdout=o, check=True)
            subprocess.run(['/bin/sh', ROOT / 'bootstrap/link.sh', 'compiler', work / 'c.o', work / 'firec'], check=True, cwd=ROOT)
            got = both(work / 'firec', a.arm64, work)
            assert got, f'{name}: not noticed'
            print(f'  noticed: {name} ({got})')


if __name__ == '__main__':
    main()
