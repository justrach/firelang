"""Check the experimental Metal line counter from the checkout root."""
import argparse
from pathlib import Path
from random import Random
import subprocess
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('binary', type=Path)
    binary = parser.parse_args().binary.resolve()

    def run(*args):
        return subprocess.run([binary, *args], stdin=subprocess.DEVNULL, capture_output=True, timeout=120)

    def check(path, *patterns):
        lines = path.read_bytes().split(b'\n')
        expected = b''.join(b'%d\n' % sum(p in line for line in lines) for p in patterns)
        result = run(path, *patterns)
        if result.returncode or result.stdout != expected:
            raise AssertionError(f'{path.name} {patterns!r} expected {expected!r}, got {result!r}')

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / 'input'
        path.write_bytes(b'')
        check(path, b'a', b'never')
        path.write_bytes(b'\n\naaaaa\nabaaba\nab\nabc\r\nA.a\nababa')
        check(path, b'aa', b'aba', b'ab', b'.', b'c\r', b'ababc', b'a', b'aba')
        path.write_bytes(b'a\x00b\xff\n\xffab\x00ab\n\x80a\x00ab\n\x00')
        check(path, b'ab', b'ba', b'\xff', b'a', b'b')

        for size in (32, 1024):
            path.write_bytes(b'.' * (size - 3) + b'END')
            check(path, b'END', b'END.', b'D')
            path.write_bytes(b'.' * (size - 1) + b'XYZ\n' + b'.' * (size - 5) + b'!\nZ')
            check(path, b'XYZ', b'.XY', b'!Z', b'Z')

        longest = 'é'.encode() * 128
        path.write_bytes(b'x' * 1009 + longest + b'x' * 70001 + longest + b'\n' + longest[:-1])
        check(path, longest, longest[:-2], b'x' * 256, b'xx', b'xy')
        rng = Random(147)
        path.write_bytes(bytes(rng.choices(b'abcaa\n\x00\xff', k=262147)))
        check(path, b'a', b'abc', b'aaa', b'aa', b'c', b'bba', b'\xff', b'cabac')
        source = Path('examples/tools/pure/fgrep.fire')
        check(source, b'partial def', b'byteGet64', b'()', b'--', b'byteFind2(', b'no such literal @@')

        large = path.with_name('too-large')
        with large.open('wb') as f:
            f.truncate(1 << 32)
        for args in ((), (path,), (tmp, b'x'), (large, b'x'), (path.with_name('missing'), b'x'), (path, b''),
                     (path, b'x', b'bad\npattern'), (path, longest + b'x')):
            result = run(*args)
            if result.returncode <= 0 or not result.stderr or result.stdout:
                raise AssertionError(f'expected an error for {args!r}, got {result!r}')
    print('Metal line count checks passed')


if __name__ == '__main__':
    main()
