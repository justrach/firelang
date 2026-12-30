"""Optional ARM64 function ranges must not change the resulting object."""
import os
from pathlib import Path
import re
import subprocess

FIREC = Path(__file__).resolve().parents[1] / '.fire-build/firec'
PROGRAM = b"""partial def next(x: u64) : u64 := if x = 0 then 7 else next(x - 1) + x
partial def main(x: u64) : u64 := next(x) * 3
"""


def compile_source(source, flags, setting=None):
    env = os.environ.copy()
    env.pop('FIRE_SYSTEM_MAP', None)
    if setting is not None:
        env['FIRE_SYSTEM_MAP'] = setting
    result = subprocess.run([FIREC, *flags], input=source, capture_output=True, env=env, timeout=60)
    return result.returncode, result.stdout, result.stderr


def check():
    for mode in (['--system'], ['--system', 'calculate'], ['--system-scalar']):
        flags = ['--macos-arm64', *mode]
        ref = compile_source(PROGRAM, flags)
        assert ref[0] == 0 and ref[1] and not ref[2], (flags, ref[2])
        assert compile_source(PROGRAM, flags, '0') == ref
        rc, obj, stderr = compile_source(PROGRAM, flags, '1')
        assert (rc, obj) == ref[:2], flags
        end, names = 0, []
        for line in stderr.splitlines():
            row = re.fullmatch(rb'fire-map ([0-9]+) ([0-9]+) (\S+)', line)
            assert row, line
            start, stop = map(int, row.groups()[:2])
            assert end <= start < stop <= len(obj) and start % 4 == stop % 4 == 0, row
            end = stop
            names.append(row[3])
        assert names == [b'next', b'main'], names
    for source, flags, success in (
            (b'def main() : u64 := 1\n', ['--macos-arm64', '--lib', 'one'], True),
            (PROGRAM, ['--macos-x64', '--system', 'calculate'], True),
            (b'partial def main(x: u64) : u64 :=\n', ['--macos-arm64', '--system'], False)):
        ref = compile_source(source, flags)
        assert (ref[0] == 0) == success, ref[2]
        assert compile_source(source, flags, '1') == ref, flags
    print('PASS ARM64 function ranges, object identity, checked and x64 output, invalid input')


if __name__ == '__main__':
    check()
