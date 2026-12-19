"""fire lint reports native-only types instead of crashing. Run python3 -B bench/check_lint_native_types.py."""
from pathlib import Path
import subprocess
import sys
import tempfile

FIRE = Path(__file__).resolve().parents[1] / 'fire'
CASES = {
    'Words': 'partial def scan(xs: Words, i: u64) : u64 := if i >= wordLen(xs) then i else scan(xs, i + 1)',
    'MutWords': 'def keep(xs: MutWords, n: u64) : u64 := n',
}


def main():
    with tempfile.TemporaryDirectory(prefix='fire-lint-') as temp:
        src = Path(temp) / 'case.fire'
        for ty, program in CASES.items():
            src.write_text(program + '\n')
            result = subprocess.run([sys.executable, '-B', FIRE, 'lint', src], capture_output=True, text=True, timeout=60)
            if result.returncode != 1 or f"error[E001]: '{ty}' needs the native compiler" not in result.stdout:
                raise RuntimeError(f'{ty}: expected E001, got {result!r}')
    print(f'PASS: lint reports {len(CASES)} native-only types')


if __name__ == '__main__':
    main()
