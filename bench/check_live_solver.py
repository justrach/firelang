#!/usr/bin/env python3
"""Check resident Z3 reset boundaries against the ordinary compiler."""
from pathlib import Path
import os
import sys
import tempfile
from unittest.mock import patch

from build_edits import ROOT, driver, resident_session
from check_front_cache import SERIES, workers
from check_resident import session
from tune_resident import request


def program(value, expected):
    # The integer abstraction leaves xor opaque. The bit-vector solver must
    # see the current definition even if its name and theorem are unchanged.
    return (f'def v() : u64 := {value}\n'
            f'theorem bit() : Bit.xor(v(), {expected}) = 0 := by decide\n'
            'def main() : u64 := v()\n')


def reuse(fire, target):
    start = program(5, 5)
    with session(fire, 'build', 1, start, '--target', target, library=True) as edit:
        cold = edit(start)
        warm = edit(program(6, 6))
        failed = edit(program(7, 6), error=b'cannot prove theorem')
        recovered = edit(program(8, 8))
        for solver in (b'int', b'bv'):
            key = b'resident solver: ' + solver
            assert key + b' created edit=1' in cold, cold
            assert key + b' reused edit=2' in warm, warm
            assert key + b' reused edit=3' in failed, failed
            assert key + b' created edit=4' in recovered, recovered
        # Fully cached builds must not manufacture a context call.
        assert b'resident solver:' not in edit(program(8, 8))
        edit('def broken(', error=b'expected an identifier')
        edit(program(9, 9))


def missing_reset(folder):
    # Damage the first script of the second edit inside this private host.
    # Refusing the frame must fail the build, retain the output and leave a
    # subsequent request able to use a fresh service.
    fire = driver(ROOT, folder / 'tree')
    header = fire.parent / 'bootstrap/live/solver.h'
    body = header.read_text()
    marker = 'script[q.bytes] = 0;'
    assert body.count(marker) == 1
    header.write_text(body.replace(marker, marker + '\n        if (q.edit == 2) script[0] = 0;'))
    src, out = folder / 'program.fire', folder / 'out.o'
    src.write_text(program(7, 7))
    cmd = [fire, 'build', '--resident', '--lib', 'trial', src, '-o', out]
    env = dict(os.environ, FIRE_CACHE_VERIFY='0', FIRE_JOBS='1')
    with resident_session(cmd, env, folder / 'messages') as active:
        status, _, detail = request(active)
        assert status == 'built\n', detail
        old = out.read_bytes()
        src.write_text(program(8, 8))
        status, _, detail = request(active)
        assert status == 'failed\n' and 'resident solver disconnected' in detail, detail
        assert old == out.read_bytes()
        status, _, detail = request(active)
        assert status == 'built\n' and 'int created edit=3' in detail, detail
        assert out.read_bytes() != old


def main():
    if sys.platform not in ('darwin', 'linux'):
        print('SKIP resident solver requires macOS or Linux')
        return
    with tempfile.TemporaryDirectory(prefix='fire-solver-') as tmp, patch.dict(
            os.environ, FIRE_LIVE_SOLVER='1', FIRE_LIVE_SOLVER_STATS='1', FIRE_CACHE_VERIFY='1'):
        folder = Path(tmp)
        for target in ('macos-arm64', 'linux-x64', 'windows-x64'):
            # Independent stores force both solvers to run on each target.
            reuse(driver(ROOT, folder / target / 'tree'), target)
        fire = driver(ROOT, folder / 'parallel' / 'tree')
        with session(fire, 'check', 4, SERIES) as edit:
            workers(edit)
        with patch.dict(os.environ, FIRE_LIVE_SOLVER='0'):
            with session(fire, 'check', 1, SERIES) as edit:
                assert b'resident solver:' not in edit(program(17, 17))
        missing_reset(folder / 'fault')
    print('Resident solver reuse, reset, mutation, recovery and worker isolation passed.')


if __name__ == '__main__':
    main()
