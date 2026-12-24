#!/usr/bin/env python3
"""Rotations: `Bit.or(Bit.shr(x, k), Bit.shl(x, 64 - k))` and the 32-bit form are one instruction.

The rule (yRo in bootstrap/loop.fire) is proved for a model in proofs/Rotate.lean. Here random
expressions that are rotations, or nearly are, run against a Python model. Then the rule is broken in a
copy of the compiler, and the same expressions must notice.

usage: check_rotate.py [--arm64] [--seed N] [--programs N]
"""
import argparse
import platform
import random
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIREC = ROOT / '.fire-build/firec'
W, L = 2**64, 2**32
# Names a loop step can use, and what they are. The first four may be 2^32 or more.
CLEAN = [('p', 'x', lambda x, y: x), ('q', 'Bit.add(y, 1)', lambda x, y: (y + 1) % W), ('r', 'Bit.shr(x, 31)', lambda x, y: x >> 31),
         ('s', 'Bit.or(x % 4294967296, y)', lambda x, y: x % L | y),
         ('a', 'x % 4294967296', lambda x, y: x % L), ('b', 'Bit.and(y, 4294967295)', lambda x, y: y % L), ('c', 'Bit.shr(y, 32)', lambda x, y: y >> 32),
         ('d', 'Bit.and(Bit.shr(x, 5), 65535)', lambda x, y: x >> 5 & 65535), ('e', 'Bit.xor(a, b)', lambda x, y: (x ^ y) % L),
         ('f', 'Bit.and(e, y)', lambda x, y: (x ^ y) % L & y)]
OPS = {'or': lambda a, b: a | b, 'xor': lambda a, b: a ^ b, 'add': lambda a, b: (a + b) % W}

# (name, code, broken code)
BROKEN = [
    ('any x counts as below 2^32', 'k+m=32&&y32(x,8)then', 'k+m=32 then'),
    ('or with a value below 2^32 counts as below 2^32', 'o=137||o=138 then y32(a,n-1)&&y32(v,n-1)', 'o=137||o=138 then y32(a,n-1)||y32(v,n-1)'),
    ('the shifts may add up to anything', 'w=0&&v=0&&k+m=64 then', 'w=0&&v=0 then'),
    ('the sum of 32-bit shifts is not reduced', 'w+v!=0&&k+m=32&&', 'k+m=32&&'),
    ('two different names', 'k=0||m=0||!pureSame(x,e2(l))then', 'k=0||m=0 then'),
    ('a shift by 31 leaves 32 bits', 'a5(v)<64&&a5(v)>31', 'a5(v)<64&&a5(v)>30'),
]
FIXED = '''def ror(x: u64, n: u64) : u64
  requires x <= 4294967295 && n > 0 && n < 32
:= Bit.or(Bit.shr(x, n), Bit.shl(x, Bit.sub(32, n))) % 4294967296
partial def f(x: u64, h: u64, i: u64) : u64 := if i = 0 then h else
  let a := x % 4294967296;
  let b := Bit.and(Bit.xor(Bit.shl(a, 25), Bit.shr(a, 7)), 4294967295);
  let c := Bit.or(Bit.shr(b, 18), Bit.shl(b, 14) % 4294967296);
  let d := (ror(c, 8) + a) % 4294967296;
  f(Bit.add(Bit.shl(x, 13), Bit.shr(x, 51)), Bit.add(h, d), i - 1)
#eval f(1, 0, 3)
'''


def rotation(r):
    """Source text and value of something like a rotation."""
    k = r.choice([1, 7, 8, 16, 25, 31, r.randrange(1, 64), r.randrange(1, 32)])
    bits = r.choice([32, 32, 32, 64])
    m = bits - k if r.random() < .85 and k < bits else r.choice([k, 32, 1, r.randrange(1, 64), abs(bits - k - 1) or 1])
    n1 = r.choice(CLEAN[4:] if bits == 32 and r.random() < .7 else CLEAN)
    n2 = n1 if r.random() < .93 else r.choice(CLEAN)
    op, masks = r.choice(list(OPS)), r.choice(['', 'whole', 'whole', 'left', 'left', 'both', 'right']) if bits == 32 or r.random() < .2 else ''
    mask = r.choice(['({} % 4294967296)', 'Bit.and({}, 4294967295)'])
    right, left = f'Bit.shr({n1[0]}, {k})', f'Bit.shl({n2[0]}, {m})'
    v = lambda x, y: n1[2](x, y) >> k
    u = lambda x, y: (n2[2](x, y) << m) % W
    if masks in ('left', 'both'):
        left, u = mask.format(left), (lambda u: lambda x, y: u(x, y) % L)(u)
    if masks == 'right':
        right, v = mask.format(right), (lambda v: lambda x, y: v(x, y) % L)(v)
    e = f'Bit.{op}({left}, {right})' if r.random() < .5 else f'Bit.{op}({right}, {left})'
    val = lambda x, y: OPS[op](u(x, y), v(x, y))
    if masks in ('whole', 'both'):
        e, val = mask.format(e), (lambda w: lambda x, y: w(x, y) % L)(val)
    if r.random() < .3:  # used in a sum of 32 bits, or directly in another operation
        z, w = r.choice(CLEAN), val
        if r.random() < .5:
            return f'({e} % 4294967296 + {z[0]} % 4294967296) % 4294967296', lambda x, y: (w(x, y) + z[2](x, y)) % L
        return f'Bit.xor({e}, {z[0]})', lambda x, y: w(x, y) ^ z[2](x, y)
    return e, val


def program(r):
    exprs = [rotation(r) for _ in range(r.randrange(1, 7))]
    out = 'partial def go(x: u64, y: u64, i: u64, h: u64) : u64 := if i = 0 then h else\n'
    out += ''.join(f'  let {n} := {t};\n' for n, t, _ in CLEAN)
    total = 'h'
    for q, (e, _) in enumerate(exprs):
        out += f'  let v{q} := {e};\n'
        total = f'Bit.add(Bit.mul({total}, 31), v{q})'
    x, y = r.randrange(W), r.randrange(W)
    out += f'  go(Bit.add(Bit.mul(x, 6364136223846793005), 1442695040888963407), Bit.xor(y, Bit.mul(x, 5)), i - 1, {total})\n#eval go({x}, {y}, 20, 0)\n'
    h = 0
    for _ in range(20):
        for _, v in exprs:
            h = (h * 31 + v(x, y)) % W
        x, y = (x * 6364136223846793005 + 1442695040888963407) % W, y ^ x * 5 % W
    return out, h


def build(firec, source, work, arm64):
    with open(work / 'm.o', 'wb') as o:
        subprocess.run([firec, *(['--linux-arm64'] if arm64 else [])], input=source.encode(), stdout=o, check=True)
    if arm64:
        runtime = [ROOT / f'runtime/{x}.c' for x in ('os', 'heap', 'float')]
        subprocess.run(['aarch64-linux-gnu-gcc', '-static', '-w', work / 'm.o', *runtime, '-lm', '-pthread', '-o', work / 'm'], check=True)
        return ['qemu-aarch64', work / 'm']
    subprocess.run(['/bin/sh', ROOT / 'bootstrap/link.sh', 'program', work / 'm.o', work / 'm'], check=True, cwd=ROOT)
    return [work / 'm']


def wrong(firec, seed, count, work, arm64=False):
    """The number of the first program with a wrong result, and the program."""
    r = random.Random(seed)
    for n in range(count):
        source, want = program(r)
        got = subprocess.run(build(firec, source, work, arm64), capture_output=True, text=True, timeout=30).stdout
        if not got.endswith(f' = {want}\n'):
            return n, f'{source}\nprints {got.strip()}, should be {want}'
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--arm64', action='store_true', help='also Linux ARM64, under qemu-aarch64')
    ap.add_argument('--seed', type=int, default=1)
    ap.add_argument('--programs', type=int, default=150)
    a = ap.parse_args()
    with tempfile.TemporaryDirectory(prefix='fire-rotate-') as d:
        work = Path(d)
        for arm64 in [False, True] if a.arm64 else [False]:
            here = 'ARM64 (qemu)' if arm64 else platform.machine()
            build(FIREC, FIXED, work, arm64)
            code = (work / 'm.o').read_bytes()
            if arm64 or platform.machine() in ('aarch64', 'arm64'):
                found = sum(int.from_bytes(code[i:i + 4], 'little') & 0x7fa00000 == 0x13800000 for i in range(0, len(code) - 3, 4))
            else:
                found = len(re.findall(rb'\xc1[\xc8-\xcf][\x01-\x3f]', code))
            assert found == 4, f'{here}: {found} rotate instructions instead of 4'
            bad = wrong(FIREC, a.seed, a.programs, work, arm64)
            if bad:
                sys.exit(f'{here}: program {bad[0]} of seed {a.seed} is wrong\n{bad[1]}')
            print(f'{a.programs} programs with rotations are right on {here}', flush=True)
        parts = sorted((ROOT / 'bootstrap').glob('*.fire'), key=lambda p: p.name.encode())
        source = ''.join(l for p in parts for l in p.read_text().splitlines(True) if not l.lstrip(' \t').startswith('--'))
        for name, old, new in BROKEN:
            assert source.count(old) == 1, f'{name}: the rule is not where this test expects it'
            with open(work / 'c.o', 'wb') as o:
                subprocess.run([FIREC, '--system'], input=source.replace(old, new).encode(), stdout=o, check=True)
            subprocess.run(['/bin/sh', ROOT / 'bootstrap/link.sh', 'compiler', work / 'c.o', work / 'firec'], check=True, cwd=ROOT)
            bad = wrong(work / 'firec', a.seed, a.programs, work)
            assert bad, f'{name}: not noticed'
            print(f'  noticed: {name} (program {bad[0]})', flush=True)


if __name__ == '__main__':
    main()
