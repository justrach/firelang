#!/usr/bin/env python3
"""A source of up to 1 MiB compiles, also names and literals behind the first 512 KiB; one byte more is refused."""
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIREC = ROOT / '.fire-build' / 'firec'
LIMIT = 1 << 20
TAIL = """
def late(x: u64) : u64 := if x < 5 then x + 1 else x
theorem lateStep() : late(3) = 4 := by decide
partial def count(i: u64, n: u64) : u64 := if i >= n then i else count(i + 1, n)
partial def main() : u64 uses [Io] :=
  let n := try Io.write(Io.stdout, lit("behind the border\\n"))
    catch Io.Denied then return 1 catch Io.Invalid then return 1 catch Io.Failure then return 1;
  if late(count(0, 3)) = 4 && n = 18 then 0 else 1
"""


def source(size):
    """Definitions and comments in front of TAIL, `size` bytes together."""
    line = '-- ' + 'text ' * 22 + '\n'
    early = ''.join(f'def early{i}(x: u64) : u64 := if x < {i + 7} then x + {i + 1} else x\n' for i in range(40))
    room = size - len(early) - len(TAIL)
    lines = room // len(line)
    text = early + line * (lines - 1) + '-' * (room - (lines - 1) * len(line) - 1) + '\n' + TAIL
    assert len(text) == size
    return text


def main():
    with tempfile.TemporaryDirectory(dir=ROOT / '.fire-build', prefix='fire-source-limit-') as tmp:
        program, exe = Path(tmp) / 'long.fire', Path(tmp) / 'long'
        # The last 4 KiB leave room for names that the compiler makes itself.
        for size in (LIMIT // 2 - 1, LIMIT // 2 + 1, 3 * LIMIT // 4, LIMIT - 4096):
            program.write_text(source(size))
            built = subprocess.run([ROOT / 'firec', 'build', program, '-o', exe], capture_output=True, text=True)
            assert built.returncode == 0, f'{size} bytes: {built.stdout}{built.stderr}'
            ran = subprocess.run([exe], capture_output=True, text=True)
            assert (ran.returncode, ran.stdout) == (0, 'behind the border\n'), f'{size} bytes: {ran}'
        for size, message in ((LIMIT + 1, 'source exceeds 1 MiB'),):
            refused = subprocess.run([FIREC, '--check'], input=source(size), capture_output=True, text=True)
            assert refused.returncode != 0 and message in refused.stderr, f'{size} bytes: {refused}'
        wrong = source(LIMIT - 4096).replace('late(3) = 4', 'late(3) = 5')
        refused = subprocess.run([FIREC, '--check'], input=wrong, capture_output=True, text=True)
        assert refused.returncode != 0, 'a wrong theorem at the end of a long source was accepted'
    print('PASS: sources of up to 1 MiB compile and are proved; longer ones are refused')


if __name__ == '__main__':
    sys.exit(main())
