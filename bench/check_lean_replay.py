#!/usr/bin/env python3
"""`fire verify`: Lean has to confirm what Z3 proved, also for goals about Bool, and no false claim.

Goals about Bool with calls of Fire functions once failed in Lean, because nothing put the bodies in
place of the calls (issue 128). Needs lean and z3 on PATH, but no built compiler.
"""
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

DEFS = '''def or2(a: bool, b: bool) : bool := a || b
def and2(a: bool, b: bool) : bool := a && b
def xor2(a: bool, b: bool) : bool := (a && !b) || (!a && b)
def same(a: bool, b: bool) : bool := a = b
def choose(c: bool, a: bool, b: bool) : bool := if c then a else b
def most(a: bool, b: bool, c: bool) : bool := (a && b) || (a && c) || (b && c)
def pick(c: bool) : u64 := if c then 1 else 0
def between(x: u64, a: u64, b: u64) : bool := a <= x && x < b
def leap(y: u64) : bool := y % 4 = 0 && (y % 100 != 0 || y % 400 = 0)
'''
TRUE = [
    ('a: bool, b: bool', '!a || or2(a, b)'),
    ('a: bool, b: bool', 'or2(a, b) = or2(b, a)'),
    ('a: bool, b: bool', '!or2(a, b) = and2(!a, !b)'),
    ('a: bool, b: bool, c: bool', 'xor2(a, xor2(b, c)) = xor2(xor2(a, b), c)'),
    ('a: bool, b: bool', 'same(a, b) || same(a, !b)'),
    ('a: bool, b: bool, c: bool', 'same(same(a, b), c) = same(a, same(b, c))'),
    ('a: bool, b: bool, c: bool', 'choose(c, a, b) = ((c && a) || (!c && b))'),
    ('a: bool, b: bool, c: bool', 'most(!a, !b, !c) = !most(a, b, c)'),
    ('c: bool', 'pick(c) <= 1'),
    ('x: u64, a: u64, b: u64', '!between(x, a, b) || a < b'),
    ('y: u64', '!leap(y) || y % 4 = 0'),
]
# The same goals with a mistake, as Lean statements. Z3 refuses them first in `fire verify`, so they
# go to Lean directly: the tactic must not prove one, and the audit must notice.
FALSE = ['(!arg_a) || (fn_or2 (!arg_a) arg_b)', '(fn_or2 arg_a arg_b) == (arg_a && arg_b)',
         '(decide (arg_x < (BitVec.ofNat 64 10))) || (fn_or2 arg_a arg_b)', 'decide ((arg_x + (BitVec.ofNat 64 1)) > arg_x)']


def true(i: int, params: str, goal: str, work: Path) -> None:
    source = work / f'{i}.fire'
    source.write_text(f'{DEFS}theorem t({params}) : {goal} := by decide\n')
    r = subprocess.run([ROOT / 'fire', 'verify', source], capture_output=True, text=True)
    assert r.returncode == 0 and re.search(r'Verified: Z3 \+ Lean=[1-9]', r.stdout), f'{goal}: {r.stdout[-300:]}{r.stderr[-300:]}'


def false(goal: str) -> None:
    lean = (ROOT / 'proofs/Replay.lean').read_text() + f'''
namespace FireReplay
@[simp] def fn_or2 (arg_a : Bool) (arg_b : Bool) : Bool := (arg_a || arg_b)
theorem obligation_1 (arg_a : Bool) (arg_b : Bool) (arg_x : BitVec 64) : ({goal}) = true := by fire_prove
end FireReplay
run_cmd FireReplay.audit 1
'''
    r = subprocess.run(['lean', '--stdin'], input=lean, capture_output=True, text=True, timeout=120)
    assert r.returncode and 'obligation_1 depends on forbidden axiom' in r.stdout and 'audited' not in r.stdout, f'{goal}: {r.stdout}'


def main() -> None:
    if missing := [x for x in ('lean', 'z3') if not shutil.which(x)]:
        sys.exit(f'NOT RUN: {" and ".join(missing)} not on PATH')
    with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(4) as pool:
        jobs = [pool.submit(true, i, *t, Path(tmp)) for i, t in enumerate(TRUE)] + [pool.submit(false, g) for g in FALSE]
        for j in jobs:
            j.result()
    print(f'Lean confirms {len(TRUE)} theorems and refuses {len(FALSE)} false claims')


if __name__ == '__main__':
    main()
