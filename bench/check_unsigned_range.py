#!/usr/bin/env python3
"""Differential checks for the post-proof unsigned interval fold in fold.fire.

Compare generated objects with explicit wrapping subtraction on both CPUs.
Compare executable results against Python and the unoptimized backend. On
Apple Silicon pass --x64 for a second run under Rosetta. With --mutations
each broken guard must compile, run and return at least one wrong answer.
"""
import argparse
from pathlib import Path
import subprocess
import tempfile

from check_byte_masks import mutant
from check_inline import FIREC, ROOT, RUNTIME, variants


# Each form in a helper and in a loop. The width and the sense vary.
LOOP = '''def select(x: u64) : bool := {test}
partial def main(b: Bytes, i: u64, s: u64) : u64 :=
  if i >= byteLen(b) then s else main(b, i + 1, if select(byteGet(b, i)) then Bit.add(s, 1) else s)
'''
FOLDS = [
    ('x >= 48 && x <= 57', 'Bit.sub(x, 48) <= 9'),
    ('x < 48 || 57 < x', 'Bit.sub(x, 48) > 9'),
    ('64 < x && x < 91', 'Bit.sub(x, 65) <= 25'),
    ('x < 20 && 18 < x', 'Bit.sub(x, 19) <= 0'),
    ('x = 7 || x <= 1 || x >= 4095', 'x = 7 || Bit.sub(x, 2) > 4092'),
]
MUTATIONS = [
    ('strict lower bound', 'if q=19 then k+1 else', 'if q=19 then k else'),
    ('outside read as inside', 'if o=22 then 19 else 18', 'if o=22 then 18 else 18'),
    ('reversed bounds', 'if l=0||l>u then 0', 'if l=0 then 0'),
    ('different bindings', '||e7(a/16384)!=e7(v)', ' '),
    ('strict upper bound', 'if q=17 then k-1 else', 'if q=17 then k else'),
]


def shapes():
    for target in ('--linux-arm64', '--linux-x64'):
        def build(test):
            return subprocess.check_output([FIREC, target, '--lib', 'select_loop'], input=LOOP.format(test=test).encode())
        for test, folded in FOLDS:
            assert build(test) == build(folded), (target, test, folded)


def cases():
    tests = [
        # The prover can already see contradictory bounds on a single name.
        # This contradiction appears as a pair of comparisons only after inlining.
        ('bounds(x, x)', lambda x, y: False),
        ('x < 0 && x > 1', lambda x, y: False),
        ('x >= 19 && y <= 22', lambda x, y: x >= 19 and y <= 22),
        ('x >= 19 && x >= 22', lambda x, y: x >= 22),
        ('x >= 2 && x <= y', lambda x, y: 2 <= x <= y),
        ('x >= 0 && x <= 4096', lambda x, y: x <= 4096),
        ('x < 7 || x > 18446744073709551615', lambda x, y: x < 7),
        ('y = 1 || x <= 1 || x >= 4095', lambda x, y: y == 1 or x <= 1 or x >= 4095),
        ('y = 0 && 18 < x && x < 21', lambda x, y: y == 0 and 18 < x < 21),
    ]
    for lo in ('x > 17', 'x >= 18', '17 < x', '18 <= x'):
        for hi in ('x < 21', 'x <= 20', '21 > x', '20 >= x'):
            tests.append((f'{lo} && {hi}', lambda x, y: 18 <= x <= 20))
            tests.append((f'{hi} && {lo}', lambda x, y: 18 <= x <= 20))
            tests.append((f'{hi} || {lo}', lambda x, y: True))
    for lo in ('x < 18', 'x <= 17', '18 > x', '17 >= x'):
        for hi in ('x > 20', 'x >= 21', '20 < x', '21 <= x'):
            tests.append((f'{lo} || {hi}', lambda x, y: x < 18 or x > 20))
            tests.append((f'{hi} || {lo}', lambda x, y: x < 18 or x > 20))
    source, want = ['def bounds(x: u64, y: u64) : bool := x >= 19 && y <= 17'], []
    for i, (test, oracle) in enumerate(tests):
        source.append(f'def probe{i}(x: u64, y: u64) : u64 := if {test} then 1 else 0')
        for x in [0, 1, 2, *range(16, 24), 4094, 4095, 4096, 2**63, 2**64 - 1]:
            for y in (0, 1, 23):
                call = f'probe{i}({x}, {y})'
                source.append(f'#eval {call}')
                want.append(f'{call} = {int(oracle(x, y))}\n')
    return ('\n'.join(source) + '\n').encode(), ''.join(want).encode()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--x64', action='store_true')
    parser.add_argument('--mutations', action='store_true')
    args = parser.parse_args()
    shapes()
    source, want = cases()
    ways = list(variants(args.x64))
    with tempfile.TemporaryDirectory() as td:
        work = Path(td)
        obj, exe = work / 'probe.o', work / 'probe'

        def run(compiler, way, *extra):
            _, target, link, runner = way
            obj.write_bytes(subprocess.check_output([compiler, target, *extra], input=source, timeout=90))
            subprocess.run([*link, obj, *RUNTIME, '-pthread', '-lm', '-o', exe], check=True)
            return subprocess.check_output([*runner, exe], timeout=30)

        for way in ways:
            for options in ([], ['--reference']):
                got = run(FIREC, way, *options)
                assert got == want, (way[0], options, len(got), len(want), next(
                    ((g, w) for g, w in zip(got.splitlines(), want.splitlines()) if g != w), None))
            print(f'PASS {way[0]}: {len(want.splitlines())} unsigned interval evaluations and reference results')
        if args.mutations:
            files = {p.name: p.read_text() for p in sorted((ROOT / 'bootstrap').glob('*.fire'))}
            for name, old, new in MUTATIONS:
                compiler = mutant(FIREC, work, files, 'fold.fire', old, new)
                for way in ways:
                    assert run(compiler, way) != want, f'{way[0]} failed to catch {name}'
                print(f'caught {name}')


if __name__ == '__main__':
    main()
