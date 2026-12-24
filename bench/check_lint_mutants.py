"""fire lint --mutants flags specifications a wrong body still passes. Run python3 -B bench/check_lint_mutants.py."""
from pathlib import Path
import subprocess
import sys
import tempfile

FIRE = Path(__file__).resolve().parents[1] / 'fire'
RING = 'def next(i: u64, n: u64) : u64 requires i < n ensures result < n := (i + 1) % n\n'
SMALL = 'def small(x: u64) : bool := x < 10\ntheorem zero() : small(0) := by decide\n'
# Each program with the wrong body that must be reported, or None when its specification rejects them all.
CASES = {
    'weak': (RING, '0'),
    'exact': (RING + 'theorem wraps(n: u64) : n > 0 → next(n - 1, n) = 0 := by decide\n'
              'theorem advances(i: u64, n: u64) : i < n → i + 1 < n → next(i, n) = i + 1 := by decide\n', None),
    'indirect': (RING + 'def same(x: u64) : u64 := x\n'
                 'def twice(i: u64, n: u64) : u64 requires i < n := next(next(i, n), n)\n'
                 'theorem two(n: u64) : n > 2 → twice(0, n) = 2 := by decide\n', None),
    'parameter': ('def midpoint(lo: u64, hi: u64) : u64 requires lo ≤ hi ensures lo ≤ result ∧ result ≤ hi'
                  ' := lo + (hi - lo) / 2\n', 'lo'),
    'bool': (SMALL, 'true'),
    'exact_bool': (SMALL + 'theorem ten() : !small(10) := by decide\n', None),
    'unspecified': ('def double(x: u64) : u64 requires x < 1000 := x + x\n', None),
    'effect': ('def show(x: u64) : u64 uses [Console.Write] ensures result = result := printWord(x)\n', None),
}


def main():
    with tempfile.TemporaryDirectory(prefix='fire-mutants-') as temp:
        src = Path(temp) / 'case.fire'
        for name, (program, body) in CASES.items():
            src.write_text(program, encoding='utf8')
            for flags, want in ([], None), (['--mutants'], body):
                result = subprocess.run([sys.executable, '-B', FIRE, 'lint', *flags, src],
                                        capture_output=True, text=True, timeout=120)
                found = 'warning[F401]' in result.stdout
                if result.returncode or found != bool(want) or (want and f'could return {want} ' not in result.stdout):
                    raise RuntimeError(f'{name} {flags}: expected {want}, got {result!r}')
    print(f'PASS: lint --mutants on {len(CASES)} specifications')


if __name__ == '__main__':
    main()
