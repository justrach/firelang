#!/usr/bin/env python3
"""Division by constants, numbers of 128 bits and sorting, against Python.

x86-64 divides by a constant with a multiplication, and compiles `mulHigh` and `divWide` of the library to one
instruction. `--reference` compiles their bodies in Fire instead, and so does ARM64 for `divWide`. All of them have to
give what Python gives, for random numbers and for the ones at the edges.
"""
import argparse
import platform
import random
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIREC = ROOT / '.fire-build/firec'
RUNTIME = [ROOT / 'runtime' / f'{n}.c' for n in ('os', 'heap', 'float')]
M = 2**64
EDGES = [0, 1, 2, 3, 10, 2**32 - 1, 2**32, 2**32 + 1, 2**63 - 1, 2**63, 2**63 + 1, M - 1, M - 2, 10**19]
SORTS = '''
partial def fill(xs: ByteBuf, n: u64, x: u64, mask: u64) : ByteBuf :=
  if n = 0 then xs else fill(push64(xs, Bit.and(x / 65536, mask)), n - 1, x *% 6364136223846793005 +% 1442695040888963407, mask)
partial def sum(xs: Bytes, i: u64, t: u64) : u64 := if i >= count(xs) then t else sum(xs, i + 1, t *% 31 +% item(xs, i))
partial def sorts(n: u64, w: u64, mask: u64) : u64 := sum(sortRows(fill(byteBuf(0), n, n +% w, mask), w), 0, 0)
partial def found(n: u64, x: u64, mask: u64) : u64 := let xs := sort(fill(byteBuf(0), n, n, mask)); lowerBound(xs, x) *% 100000 +% upperBound(xs, x)
partial def wide(h: u64, l: u64) : u64 := let b := pushWide(byteBuf(0), h, l); let n := len(b); sum(pushMany(b, 0, 8 - n % 8), 0, 0)
'''


def sort_sum(n, w, mask):
    x, xs = (n + w) % M, []
    for _ in range(n):
        xs.append((x >> 16) & mask)
        x = (x * 6364136223846793005 + 1442695040888963407) % M
    end = n - n % w
    rows = sorted(tuple(xs[i:i + w]) for i in range(0, end, w))
    t = 0
    for v in [v for r in rows for v in r] + xs[end:]:
        t = (t * 31 + v) % M
    return t


def found(n, x, mask):
    y, xs = n, []
    for _ in range(n):
        xs.append((y >> 16) & mask)
        y = (y * 6364136223846793005 + 1442695040888963407) % M
    return sum(v < x for v in xs) * 100000 + sum(v <= x for v in xs)


def text_sum(s):
    s = s.encode() + bytes(8 - len(s) % 8)
    t = 0
    for i in range(0, len(s), 8):
        t = (t * 31 + int.from_bytes(s[i:i + 8], 'little')) % M
    return t


def cases(rng):
    """The definitions, and pairs of a call and its value."""
    defs, calls = [], []
    number = lambda: rng.choice(EDGES) if rng.random() < .35 else rng.getrandbits(rng.randint(1, 64))
    divisors = {3, 5, 6, 7, 9, 10, 11, 12, 100, 641, 1000, 10**9 + 7, 10**19, M - 1, M - 2, 2**63 + 1, 2**32 + 1}
    divisors |= {rng.getrandbits(rng.randint(2, 64)) | 3 for _ in range(60)}
    for i, d in enumerate(sorted(divisors)):
        text, value = rng.choice([
            ('x / {d}', lambda x, y: x // d), ('x % {d}', lambda x, y: x % d),
            ('x / {d} +% y *% (x % {d})', lambda x, y: x // d + y * (x % d)),
            ('let q := x / {d}; q *% 3 -% (y +% x % {d})', lambda x, y: x // d * 3 - y - x % d)])
        defs.append(f'def f{i}(x: u64, y: u64) : u64 := ' + text.replace('{d}', str(d)))
        for _ in range(3):
            x = min(M - 1, max(0, rng.randrange(M // d + 1) * d + rng.choice((-1, 0, 1, rng.randrange(d)))))
            y = number()
            calls.append((f'f{i}({x}, {y})', value(x, y) % M))
    for i in range(400):
        a, b, c = number(), number(), number()
        calls += [(f'mulHigh({a}, {b})', a * b >> 64), (f'divWide({a}, {b}, {c})', (a * M + b) // c % M if c else 0),
                  (f'modWide({a}, {b}, {c})', (a * M + b) % c if c else 0), (f'mulMod({a}, {b}, {c})', a * b % c if c else 0),
                  (f'leadingZeros({a})', 64 - a.bit_length()), (f'carry({a}, {b})', a + b >> 64)]
        if i < 60:
            calls += [(f'powMod({a}, {b}, {c})', pow(a, b, c) if c else 0), (f'wide({a}, {b})', text_sum(str(a * M + b)))]
    for n in (0, 1, 2, 3, 10, 100, 1000):
        for x in (0, 1, 3, 40, 63, 64, M - 1):
            calls.append((f'found({n}, {x}, 63)', found(n, x, 63)))
    for n in (0, 1, 2, 5, 255, 256, 257, 1000, 3001):
        for w in (1, 2, 3, 4):
            for mask in (0, 7, 0xff00, M - 1):
                calls.append((f'sorts({n}, {w}, {mask})', sort_sum(n, w, mask)))
    return defs, calls


MUTATIONS = {
    'DIV without the first division': ('let e:=a9(130)', 'let e:=a9(131)'),
    'no test for a zero divisor': ('let h:=a3(77,133,210)', 'let h:=a3(77,57,219)'),
    'the low half of the product': ('let b:=a3(72,247,224+bB(1));aF(0,2)', 'let b:=a3(72,247,224+bB(1));0'),
    'the remainder is the quotient': ('if a=13 then aF(0,2)else', 'if a<15 then aF(0,2)else'),
    'no extra bit for divisors like 7': ('if ce(290)<128 then', 'if true then'),
}


def run(flags, source, work, firec=FIREC):
    cross = '--linux-arm64' in flags and platform.machine() not in ('arm64', 'aarch64')
    r = subprocess.run([firec, *flags], input=source.encode(), capture_output=True)
    if r.returncode:
        raise SystemExit(f'FAIL {flags}: {r.stderr.decode()[:400]}')
    (work / 'a.o').write_bytes(r.stdout)
    cc = ['aarch64-linux-gnu-gcc', '-static'] if cross else ['cc', '-no-pie'] if platform.system() == 'Linux' else ['cc']
    subprocess.run([*cc, '-w', work / 'a.o', *RUNTIME, '-lm', '-pthread', '-o', work / 'a'], check=True)
    out = subprocess.run((['qemu-aarch64'] if cross else []) + [work / 'a'], capture_output=True, text=True).stdout
    # A crash may cut the last line in two.
    return [int(l.rpartition(' = ')[2] or -1) for l in out.splitlines() if ' = ' in l]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--arm64', action='store_true', help='also run the Linux ARM64 code (under qemu-aarch64 elsewhere)')
    ap.add_argument('--seed', type=int, default=1)
    a = ap.parse_args()
    defs, calls = cases(random.Random(a.seed))
    source = '\n'.join(defs) + SORTS + ''.join(f'#eval {c}\n' for c, _ in calls) + '#std\n' + (ROOT / 'std/std.fire').read_text()
    with tempfile.TemporaryDirectory() as d:
        for flags in [[], ['--reference']] + ([['--linux-arm64']] if a.arm64 else []):
            got = run(flags, source, Path(d))
            wrong = [f'{c}: {g}, not {w}' for (c, w), g in zip(calls, got) if g != w]
            if wrong or len(got) != len(calls):
                raise SystemExit(f'FAIL {flags or "default"}: {len(wrong)} wrong of {len(calls)}\n  ' + '\n  '.join(wrong[:5]))
        print(f'{len(calls)} divisions, wide numbers, searches and sorts OK, also with --reference{" and on ARM64" if a.arm64 else ""}')
        if platform.system() != 'Linux' or platform.machine() != 'x86_64':
            return
        parts = sorted((ROOT / 'bootstrap').glob('*.fire'), key=lambda p: p.name.encode())
        text = ''.join(l for p in parts for l in p.read_text().splitlines(True) if not l.lstrip(' \t').startswith('--'))
        for name, (old, new) in MUTATIONS.items():
            assert text.count(old) == 1, f'{name}: the rule is not where this test expects it'
            obj = subprocess.run([FIREC, '--system'], input=text.replace(old, new).encode(), stdout=subprocess.PIPE, check=True).stdout
            (Path(d) / 'c.o').write_bytes(obj)
            subprocess.run(['/bin/sh', ROOT / 'bootstrap/link.sh', 'compiler', Path(d) / 'c.o', Path(d) / 'firec'], check=True, cwd=ROOT)
            got = run([], source, Path(d), Path(d) / 'firec')
            assert got != [w for _, w in calls], f'{name}: not noticed'
            print(f'  noticed: {name}')


if __name__ == '__main__':
    main()
