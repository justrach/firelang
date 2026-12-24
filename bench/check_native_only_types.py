"""Portable commands report native-only types instead of crashing. Run python3 -B bench/check_native_only_types.py."""
from pathlib import Path
import subprocess
import sys
import tempfile

FIRE = Path(__file__).resolve().parents[1] / 'fire'
ACTIONS = ['lint', 'verify', 'emit-c', 'wasm']
CASES = {
    'Words': 'partial def scan(xs: Words, i: u64) : u64 := if i >= wordLen(xs) then i else scan(xs, i + 1)',
    'MutWords': 'def keep(xs: MutWords, n: u64) : u64 := n',
}


def main():
    with tempfile.TemporaryDirectory(prefix='fire-native-only-') as temp:
        src = Path(temp) / 'case.fire'
        for ty, program in CASES.items():
            src.write_text(program + '\n')
            for action in ACTIONS:
                result = subprocess.run([sys.executable, '-B', FIRE, action, src],
                                        capture_output=True, text=True, timeout=60)
                if result.returncode != 1 or f"'{ty}' is native-only" not in result.stdout + result.stderr:
                    raise RuntimeError(f'{action} {ty}: expected a native-only diagnostic, got {result!r}')
    print(f'PASS: {len(ACTIONS)} portable commands report {len(CASES)} native-only types')


if __name__ == '__main__':
    main()
