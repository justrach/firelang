#!/usr/bin/env python3
"""Check the optional integer solver against ordinary fresh compilation."""
import os
import random
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

from build_edits import ROOT, driver
from check_function_cache import PROOFS
from check_int_proof import ACCEPT
from check_live_parallel import BROKEN, FIRST, STATS
from check_live_solver import program
from check_resident import counts, reused, session


def exercise(fire, target):
    # xor is opaque in the integer image. Changing v invalidates the old
    # theorem, which the exact bit-vector check must still reject.
    start = program(5, 5)
    with session(fire, 'build', 8, start, '--target', target, library=True) as edit:
        edit(start)
        reused(edit(start))
        edit(program(6, 5), error=b'cannot prove theorem')
        edit(program(6, 6))
        cold = edit(FIRST)
        assert counts(STATS, cold)[2] > 0, cold
        edit(BROKEN, error=b'cannot prove postcondition')
        reused(edit(FIRST))
        # Exercise optional remainder rewrites and a nonlinear bound that
        # simplex can leave inconclusive. The ordinary solver proves it.
        rng = random.Random(17)
        cases = []
        for i in range(40):
            modulus = rng.randrange(7, 100000)
            upper = rng.randrange(1, 3 * modulus)
            cases.append(f'def m{i}(a: u64) : u64 requires a < {upper} '
                         f'ensures result < {modulus} := a % {modulus}\n')
        product = ACCEPT['bounded product of remainders'].split('#eval')[0]
        edit(''.join(cases) + product + 'def main() : u64 := f(1, 2, 3, 4)\n')

    # Restart with the same helper binary and persistent store. The proof
    # receipts of the two arithmetic engines must not be interchangeable.
    with patch.dict(os.environ, FIRE_LIVE_QUICK='0'):
        with session(fire, 'check', 1, start) as edit:
            assert counts(PROOFS, edit(start))[1] > 0
    with session(fire, 'check', 1, start) as edit:
        assert counts(PROOFS, edit(start))[1] == 0


def unknown(fire):
    # Only the private test host injects an inconclusive integer answer.
    # Execute the real script first so the incremental stack remains intact.
    header = fire.parent / 'bootstrap/live/solver.h'
    source = header.read_text()
    marker = '    if (change) Z3_global_param_set(key, "6");'
    assert source.count(marker) == 1
    probe = r"""
    if (getpid() == compiler_pid || !compiler_pid) _exit(1);
    const char *observed;
    if (change && (!Z3_global_param_get(key, &observed) || strcmp(observed, "2"))) _exit(1);
    if (change) {
        Z3_global_param_set(key, "6");
        if (!Z3_global_param_get(key, &observed) || strcmp(observed, "6")) _exit(1);
    }
    result = "unknown\n(:assertion-stack-levels 0)\n";
"""
    header.write_text(source.replace(marker, probe))
    with session(fire, 'check', 8, FIRST) as edit:
        info = edit(FIRST)
        snapshot, group, reused = counts(STATS, info)
        assert snapshot and group and not reused, info
        edit(BROKEN, error=b'cannot prove postcondition')
        edit(ACCEPT['bounded product of remainders'])


def main():
    if sys.platform not in ('darwin', 'linux'):
        print('SKIP resident arithmetic requires macOS or Linux')
        return
    with tempfile.TemporaryDirectory(prefix='fire-quick-') as tmp, patch.dict(
            os.environ, FIRE_LIVE_QUICK='1', FIRE_LIVE_PROOFS='1', FIRE_LIVE_PROOF_STATS='1',
            FIRE_LIVE_KEYS='1', FIRE_LIVE_SLICE='1', FIRE_CACHE_VERIFY='1'):
        for target in ('linux-x64', 'macos-arm64', 'windows-x64'):
            with patch.dict(os.environ, FIRE_LIVE_SOLVER='1' if target == 'macos-arm64' else '0'):
                exercise(driver(ROOT, Path(tmp) / target / 'tree'), target)
        unknown(driver(ROOT, Path(tmp) / 'unknown' / 'tree'))
    print('Resident integer arithmetic, worker proofs, exact fallback and cache separation passed.')


if __name__ == '__main__':
    main()
