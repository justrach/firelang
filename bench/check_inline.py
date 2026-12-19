"""Checked helper inlining on ARM64 and x64, adapted from Fire PR #9.

Regression for a self-tail loop that called a four-instruction helper and was
compiled on the stack-frame path: the call survived and every loop variable
lived in memory. Run from the checkout root on Apple Silicon:

    python3 -B bench/check_inline.py
    python3 -B bench/check_inline.py --x64  # Rosetta on Apple Silicon
"""
import argparse
import json
from pathlib import Path
import platform
import re
import subprocess as sp
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FIREC = ROOT/'.fire-build/firec'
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
# Over the helper node budget (16), so the call must survive.
LARGE = '''def halves(a: u64, b: u64) : u64 := a / 2 / 2 / 2 / 2 / 2 / 2 / 2 / 2 / 2 / 2 / 2 / 2 / 2 / 2 / 2 / 2 + b / 2

def twice(a: u64, b: u64) : u64 := halves(a, b) / 2 + halves(b, a) / 2
'''
# A compound argument used once is substituted (a+a is not duplicated).
COMPOUND = '''def bump(a: u64) : u64
  requires a < 1000
:= a * 3 + 1

def outer(a: u64) : u64
  requires a < 500
:= bump(a + a)
'''


def spin(k, n, i=0, acc=0):
    for _ in range(k):
        i = (i + 1) % n
        acc = (acc + i) % M
    return acc


# name, source, calls copied, [(call text, expected value)]
CASES = [
    ('ring', RING, 1, [(f'spin({k}, 0, {n}, 0)', spin(k, n))
                       for k, n in [(0, 1), (1, 1), (9, 1), (7, 8), (8, 8), (1000, 7), (100000, 1000003),
                                    (5, 18446744073709551615)]] + [
        (f'spin(4, {i}, {n}, {M-1})', spin(4, n, i, M-1))
        for i, n in [(M-2, M+3), (2**64-3, 2**64-1)]]),
    ('bool', BELOW, 1, [(f'pick({a}, {b})', min(a, b))
                        for a, b in [(0, 0), (1, 2), (2, 1), (18446744073709551615, 0), (7, 18446744073709551615)]]),
    ('large', LARGE, 0, [(f'twice({a}, {b})',
                          ((a // (1 << 16) + b // 2) // 2 + (b // (1 << 16) + a // 2) // 2))
                         for a, b in [(0, 0), (9, 5), (18446744073709551615, 18446744073709551615)]]),
    ('compound', COMPOUND, 1, [(f'outer({a})', (a + a) * 3 + 1) for a in [0, 1, 499]]),
]


def calls(obj):
    text = sp.check_output(['/usr/bin/otool', '-tv', obj], text=True)
    return len(re.findall(r'\t(?:bl|callq)\t', text)), text


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--x64', action='store_true')
    args = parser.parse_args()
    if platform.system() != 'Darwin':
        raise SystemExit('check_inline requires macOS otool')
    arch = 'x64' if args.x64 or platform.machine() == 'x86_64' else 'arm64'
    compiler = [FIREC, '--macos-' + arch]
    report = {}
    with tempfile.TemporaryDirectory() as tmp:
        for name, body, copied, evals in CASES:
            source = body + ''.join(f'#eval {call}\n' for call, _ in evals)
            obj, exe = Path(tmp)/'case.o', Path(tmp)/'case'
            obj.write_bytes(sp.check_output(compiler, input=source.encode(), timeout=60))
            sp.run(['cc', '-arch', 'x86_64' if arch == 'x64' else arch, obj, '-o', exe], check=True)
            out = sp.check_output([exe], text=True, timeout=30)
            want = ''.join(f'{call} = {value}\n' for call, value in evals)
            assert out == want, f'{name}: got {out!r}, want {want!r}'
            optimized, text = calls(obj)
            obj.write_bytes(sp.check_output([*compiler, '--reference'], input=source.encode(), timeout=60))
            reference, _ = calls(obj)
            assert reference - optimized == copied, f'{name}: {reference} reference calls, {optimized} optimized'
            report[name] = dict(evals=len(evals), reference_calls=reference, optimized_calls=optimized)
            if name == 'ring':
                # ARM64 prepends console routines. Inspect the actual back edge,
                # not the first return in the object or the #eval data.
                blocks = re.split(r'\tretq?\n', text)
                back = '\tjne\t' if arch == 'x64' else '\tcbnz\tx0,'
                loop = next(block for block in blocks if back in block and 'sp' not in block)
                assert not re.search(r'\t(?:bl|callq|udiv|divq|pushq)\t', loop), loop
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
