#!/usr/bin/env python3
"""examples/stdin.fire and the program with arguments in docs/native-cli-runtime.md work."""
from pathlib import Path
import os
import random
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FIREC = str(ROOT / ('firec.cmd' if os.name == 'nt' else 'firec'))


def build(source: Path, exe: Path) -> None:
    r = subprocess.run([FIREC, 'build', '--release', str(source), '-o', str(exe)], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def expected(data: bytes) -> bytes:
    numbers = bytes(c if 48 <= c <= 57 else 32 for c in data).split()
    return b'%d numbers, sum %d\n' % (len(numbers), sum(map(int, numbers)) % 2**64)


def main() -> None:
    runtime = (ROOT / 'docs/native-cli-runtime.md').read_text()
    start = runtime.index('def writeSome(s: Bytes)')
    with tempfile.TemporaryDirectory(prefix='fire-stdin-') as scratch:
        exe = Path(scratch) / ('main.exe' if os.name == 'nt' else 'main')
        build(ROOT / 'examples/stdin.fire', exe)
        rng = random.Random(20261222)
        cases = [b'', b'7', b'\n', b'12 x 30\n', b'18446744073709551615 1', b'9' * 4000, b' ' * 65535 + b'56',
                 bytes(range(256)), *(bytes(rng.choice(b'0123456789 -\n\x00\xff') for _ in range(rng.randrange(200000))) for _ in range(20))]
        for data in cases:
            r = subprocess.run([str(exe)], input=data, capture_output=True, timeout=60)
            assert (r.returncode, r.stdout) == (0, expected(data)), (data[:80], r)
        source = Path(scratch) / 'args.fire'
        source.write_text(runtime[start:runtime.index('```', start)])
        args = Path(scratch) / ('args.exe' if os.name == 'nt' else 'args')
        build(source, args)
        r = subprocess.run([str(args), 'a', 'b'], capture_output=True)
        assert (r.returncode, r.stdout) == (0, b'argc=3\n'), r
        if Path('/dev/full').exists():
            for command in (exe, args):
                with open('/dev/full', 'wb') as full:
                    r = subprocess.run([str(command)], input=b'1', stdout=full)
                assert r.returncode != 0, f'{command.name}: a failed write was reported as success'
        # A self-call reuses the frame that holds a slice of a slice.
        source.write_text('''partial def skip(s: Bytes, n: u64) : u64 :=
  if byteLen(s) = 0 then n else let t := byteSlice(s, 1, byteLen(s)); skip(t, n + 0)
''')
        r = subprocess.run([FIREC, 'check', str(source)], cwd=ROOT, capture_output=True, text=True)
        assert r.returncode != 0 and 'a loop cannot pass a part of a text to itself' in r.stderr, r.stderr
        source.write_text('''def f(s: Bytes, i: u64) : u64 := byteLen(s) - i
def g(s: Bytes, i: u64) : u64
  requires byteLen(s) >= 2
:= f(byteSlice(s, 0, byteLen(s) + i), 0)
''')
        r = subprocess.run([FIREC, 'check', str(source)], cwd=ROOT, capture_output=True, text=True)
        assert r.returncode != 0 and 'cannot prove' in r.stderr, r.stderr
    print(f'stdin example: {len(cases)} inputs, write errors, documentation and byteSlice limits OK')


if __name__ == '__main__':
    main()
