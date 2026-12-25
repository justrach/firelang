#!/usr/bin/env python3
"""Integer-first proving (bootstrap/proofint.fire) must keep every verdict.

Word operators are compared with their exact values at the edges of u64, and
obligations that are only true over Int, or only true over words, are checked
for the exact diagnostic.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
FIREC = os.environ.get('FIRE_COMPILER', str(ROOT / '.fire-build' / 'firec'))
M = 1 << 64


def check(source):
    r = subprocess.run([FIREC, '--check'], input=source, capture_output=True, text=True, timeout=300)
    return r.returncode, r.stderr.strip()


def accept(name, source):
    rc, err = check(source)
    assert rc == 0, f'{name}: rejected a true program: {err}\n{source}'


def reject(name, source, message):
    rc, err = check(source)
    assert rc != 0, f'{name}: accepted a false program\n{source}'
    assert message in err, f'{name}: expected {message!r}, got {err!r}'


OPS = {
    'add': lambda a, b: (a + b) % M, 'sub': lambda a, b: (a - b) % M, 'mul': lambda a, b: a * b % M,
    'and': lambda a, b: a & b, 'or': lambda a, b: a | b, 'xor': lambda a, b: a ^ b,
}
EDGE = [0, 1, 2, 7, 255, 256, (1 << 32) - 1, 1 << 32, (1 << 63) - 1, 1 << 63, M - 1]


def edges():
    """Every operator at the edges, with symbolic arguments pinned by a hypothesis."""
    truths, lies = [], []

    def fact(expr, a, b, value):
        # An image with any other value here would prove the second claim.
        for out, claim in ((truths, '='), (lies, '!=')):
            out.append(f'theorem t{len(out)}(a: u64, b: u64) : a != {a} || b != {b} || {expr} {claim} {value} := by decide\n')

    for name, op in OPS.items():
        for a in EDGE:
            for b in EDGE:
                if a >= b or name == 'sub':
                    fact(f'Bit.{name}(a, b)', a, b, op(a, b))
    for a in EDGE:
        for b in (0, 1, 2, 31, 32, 63):
            fact('(if b < 64 then Bit.shl(a, b) else 0)', a, b, (a << b) % M)
            fact('(if b < 64 then Bit.shr(a, b) else 0)', a, b, a >> b)
        for b in EDGE[1:]:
            fact('(if b > 0 then a / b else 0)', a, b, a // b)
            fact('(if b > 0 then a % b else 0)', a, b, a % b)
    accept('edge values', ''.join(truths))
    with ThreadPoolExecutor(os.cpu_count()) as pool:
        list(pool.map(lambda lie: reject('edge values', lie, 'cannot prove theorem'), lies))
    return len(truths), len(lies)


FITS = 'def f(a: u64, b: u64) : u64\n  requires {}\n:= {}\n'
ACCEPT = {
    'bounded product of remainders': '''def limit(x: u64, most: u64) : u64 := if x < most then x else most
def f(a: u64, b: u64, c: u64, d: u64) : u64 :=
  let w := limit(a, 48) % 49;
  let x := limit(b, 32) % 33;
  let y := limit(c, 4) % 5;
  let z := limit(d, 3) % 4;
  2 * (3 + z) * y * w * (x * (2 * z + 1) + 1)
#eval f(1, 2, 3, 4)
''',
    'product fits': FITS.format('a <= 4294967295 && b <= 4294967297', 'a * b'),
    'sum fits': FITS.format('a <= 9223372036854775807 && b <= 9223372036854775808', 'a + b'),
    'scaled quotient': FITS.format('b > 0 && a <= 1000000000000', '(a / b) * b + a % b'),
    'modular product': 'def f(a: u64, b: u64, m: u64) : u64\n  requires m > 0 && m <= 4294967296\n  ensures result < m\n:= ((a % m) * (b % m)) % m\n',
    # True for words, unknown or false over opaque integers: the fallback decides.
    'and is idempotent': 'theorem t(x: u64) : Bit.and(x, x) = x := by decide\n',
    'xor cancels': 'theorem t(x: u64, y: u64) : Bit.xor(Bit.xor(x, y), y) = x := by decide\n',
    'parity of or': 'theorem t(x: u64) : Bit.or(x, 1) % 2 = 1 := by decide\n',
    'wrapping sum': 'theorem t(x: u64, y: u64) : Bit.sub(Bit.add(x, y), y) = x := by decide\n',
    'map keeps range': 'type Digit := u64 where self <= 9\ndef g(p: u64) : u64\n  ensures result <= 9\n:= p % 10\ndef f(b: Buffer) : Buffer\n  ensures all(result, Digit)\n:= parMapInPlace(b, g)\n',
}
REJECT = {
    'product by one': (FITS.format('a <= 4294967296 && b <= 4294967296', 'a * b'), 'cannot prove multiplication fits u64'),
    # 2^32 * 2^32 wraps to zero, so testing the wrapped product would accept it.
    'product wraps to zero': (FITS.format('a = 4294967296 && b = 4294967296', 'a * b'), 'cannot prove multiplication fits u64'),
    'sum by one': (FITS.format('a <= 9223372036854775808 && b <= 9223372036854775808', 'a + b'), 'cannot prove addition fits u64'),
    'difference': (FITS.format('a >= b || b = 1', 'a - b'), 'cannot prove subtraction stays nonnegative'),
    'zero divisor': (FITS.format('b <= 5', 'a / b'), 'cannot prove divisor is nonzero'),
    'quotient bound': ('def f(a: u64, b: u64) : u64\n  requires b > 1\n  ensures result < a\n:= a / b\n', 'cannot prove postcondition'),
    'xor is not or': ('theorem t(x: u64, y: u64) : Bit.xor(x, y) = Bit.or(x, y) := by decide\n', 'cannot prove theorem'),
    'words wrap': ('theorem t(x: u64) : Bit.add(x, 1) > x := by decide\n', 'cannot prove theorem'),
    'buffer index': ('def f(b: Buffer, i: u64) : u64\n  requires i <= len(b)\n:= get(b, i)\n', 'cannot prove buffer index < length'),
    'word range is not byte range': ('type Byte := u64 where self <= 255\ndef f(b: Buffer) : Buffer\n  ensures all(result, Byte)\n:= b\n', 'cannot prove postcondition'),
    # Holds for the empty buffer only. A binder that also ranged over negative
    # indices would turn this requirement into a contradiction.
    'empty buffer': ('type Never := u64 where self > 5 && self < 5\ndef f(b: Buffer) : u64\n  requires all(b, Never)\n  ensures result = 1\n:= 0\n', 'cannot prove postcondition'),
    # The integer image can have models for a mask or an opaque operation
    # that no 64-bit inputs satisfy. Check the fallback even within a binder.
    'impossible mask': ('def f(a: u64) : u64\n  requires Bit.and(a, 2) = 1\n:= a\n',
                        'no input satisfies these requirements'),
    'impossible predicate': ('def odd(x: u64) : bool := Bit.xor(x, x) = 1\n'
                             'def f(b: View) : u64\n  requires len(b) > 0 && all(b, odd)\n  ensures false\n:= 0\n',
                             'no input satisfies these requirements'),
    'vacuous requirement': (FITS.format('a > 5 && a < 5', 'a'), 'no input satisfies these requirements'),
}


# Symbolic counterexamples from PR #114 exercise wrapping and opaque operations.
FALSE_LAWS = [
    'Bit.add(a, b) >= a', 'Bit.sub(a, b) <= a', 'Bit.or(a, b) <= b',
    'Bit.and(a, b) = 0', 'Bit.xor(a, b) <= a', 'Bit.and(a, 7) < 7',
    'b < 64 && a > 0 -> Bit.shr(a, b) < a', 'Bit.shl(a, 3) >= a', 'ctz(a) < 64',
    'a < 9223372036854775808',
]


def main():
    # A fast run of the bounded product alone cannot catch wall-clock cutoffs.
    for name in ('proof.fire', 'proofint.fire'):
        source = (ROOT / 'bootstrap' / name).read_text()
        assert '(set-option :timeout' not in source, f'{name}: time-based proof limit'
        assert '(set-option :rlimit ' in source, f'{name}: missing solver work limit'
    truths, lies = edges()
    for name, source in ACCEPT.items():
        accept(name, source)
    for name, (source, message) in REJECT.items():
        reject(name, source, message)
    for claim in FALSE_LAWS:
        reject(claim, f'theorem claim(a: u64, b: u64) : {claim} := by decide\n', 'cannot prove theorem')
    print(f'integer-first proofs: {truths} edge values proved, {lies} false ones rejected, '
          f'{len(ACCEPT)} programs accepted, {len(REJECT) + len(FALSE_LAWS)} rejected')


if __name__ == '__main__':
    sys.exit(main())
