"""Check goal-local proof routing when a source file uses native services.

Exercise scalar goals beside opaque service results and array-valued ones.
"""
from pathlib import Path
import os
import subprocess

ROOT = Path(__file__).resolve().parents[1]
COMPILER = ROOT / '.fire-build' / ('firec.exe' if os.name == 'nt' else 'firec')

RANGE = '''def residue(x: u64, width: u64) : u64
  requires 0 < width && width <= 4194304
  ensures result < width
  ensures x < width -> result = x
:= if x < width then x else x % width
'''

CLOCK = 'partial def tick() : u64 uses [Clock] := Clock.ns()\n'
STORE = 'partial def fresh() : u64 uses [Store] := Store.alloc(4)\n'
NAT = '''def remNat(x: nat, width: nat) : nat
  requires width > 0
  ensures result < width
:= x % width
'''


def check(source, error=None):
    proc = subprocess.run([COMPILER, '--check'], input=source, text=True,
                          capture_output=True, timeout=40)
    if error is None:
        ok = proc.returncode == 0
    else:
        ok = proc.returncode != 0 and error in proc.stderr
    if not ok:
        raise AssertionError(f'{source}\nexpected {error!r}, got {proc.returncode}\n{proc.stderr}')


def main():
    # Pure arithmetic should check identically before and after service use.
    check(RANGE)
    check(CLOCK + RANGE)
    check(RANGE + STORE)
    # A natural-number term cannot use the bit-vector tactic. Both alternate
    # routes need to replay their own goals and keep the following query sound.
    check(CLOCK + NAT + RANGE)
    bad = 'cannot prove postcondition'
    check(CLOCK + RANGE.replace('else x % width', 'else width'), bad)
    check(CLOCK + RANGE.replace('then x else', 'then 0 else'), bad)
    check(CLOCK + RANGE.replace('0 < width', '0 <= width'), 'cannot prove divisor is nonzero')
    check(CLOCK + NAT.replace(':= x % width', ':= width'), bad)
    check('def tick() : u64 uses [Clock] ensures result = 0 := Clock.ns()', bad)
    # The whole short-circuit expression returns the function result. Its
    # guarded operand must not get a separate binding or postcondition.
    reads = """def compare() : bool uses [Disk.Read] ensures result :=
    let a := Disk.read(4);
    let b := Disk.read(4);
    """
    for valid, invalid in [('a = b || b != a', 'a = b || b = a'),
                           ('a = a && b = b', 'a = b && b = b'),
                           ('a = b -> b = a', 'a = b -> b != a')]:
        check(reads + valid)
        check(reads + invalid, bad)
    print('PASS service, scalar and mixed-domain proofs with eight negative controls')


if __name__ == '__main__':
    main()
