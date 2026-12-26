#!/usr/bin/env python3
"""Check resident proof batches against independent checked builds.

session compares whole objects and first diagnostics, and requires a failed
edit to leave the previous output intact. No timings or tool execution.
"""
import os
from pathlib import Path
import re
import sys
import tempfile
from unittest.mock import patch

from build_edits import ROOT, driver
from check_function_cache import PROOFS
from check_live_parallel import STATS as PARALLEL
from check_resident import counts, reused, session

BATCH = re.compile(rb'^resident batch: active=(\d+) groups=(\d+) reused=(\d+)\n', re.MULTILINE)
IDLE = (0, 0, 0)
PREFIX = 'def stable(x: u64) : u64 requires x < 50 ensures result > x := x + 1\n'


def program(delta, *, broken=False, mixed=False, prefix=PREFIX):
    # One declaration, below the old 64-miss threshold. Each bound is
    # independently provable. Only the last one fails if the body adds one
    # too many, after the parent has consumed earlier groups.
    limits = (bound + delta + (64 if mixed and bound % 2 == 0 else 0)
              for bound in range(121, 98, -1))
    bounds = ''.join(f'  ensures result <= {limit}\n' for limit in limits)
    return prefix + (f'def main(x: u64) : u64 requires x < 100\n{bounds}'
            f'  := x + {delta + int(broken)}\n')


def no_work(log):
    reused(log)
    assert counts(BATCH, log) == IDLE, log
    assert counts(PARALLEL, log) == IDLE, log


def batches(log, *, worker_exit=False):
    active, groups, used = counts(BATCH, log)
    _, misses = counts(PROOFS, log)
    assert active == 1 and 1 < groups <= 256, log
    if worker_exit:
        assert used == 0, log
    else:
        assert 0 < used <= misses, log
    return groups


def exercise(fire, target, jobs):
    first, changed = program(3), program(140)
    with session(fire, 'build', jobs, first, '--target', target, library=True) as edit:
        cold = edit(first)
        assert counts(BATCH, cold) == IDLE, cold
        no_work(edit(first))
        # No evidence of reuse before the first miss. Leave the ordinary
        # declaration scheduler in charge of the unrelated replacement.
        unrelated = edit(program(333, prefix='').replace('x < 100', 'x < 93'))
        assert counts(BATCH, unrelated) == IDLE, unrelated
        full = batches(edit(changed))
        no_work(edit(changed))
        # Interleave cached and new questions within the same declaration.
        mixed = edit(program(140, mixed=True))
        assert counts(PROOFS, mixed)[0] > 0 and batches(mixed) < full, mixed
        edit(program(285, broken=True), error=b'cannot prove postcondition')
        batches(edit(program(285)))
        no_work(edit(program(285)))


def boundaries(fire):
    # The integer image leaves xor opaque. Its bit-vector fallback must
    # stay with the question that caused it, also on a failed edit.
    def xor(delta, wrong=False):
        test = f'  ensures Bit.xor(result, x + {delta + int(wrong)}) = 0\n'
        return program(delta).replace('  :=', test + '  :=')

    with session(fire, 'check', 3, program(3)) as edit:
        edit(program(3))
        batches(edit(xor(140)))
        edit(xor(285, wrong=True), error=b'cannot prove postcondition')
        edit(xor(285))
        no_work(edit(xor(285)))

        # More than 8,032 misses reach the final group, which must also
        # process a late failure. Earlier groups widen in powers of two.
        long = ''.join(program(1000 + 100 * i, prefix='').replace('def main(', f'def limit{i}(')
                       for i in range(345))
        early = edit(PREFIX + long[:long.index('def limit5(')] + program(19, prefix=''))
        assert batches(early) == 76, early  # 32 + 64 + 12 * 4 = 144
        tail = edit(PREFIX + long + program(20, prefix=''))
        assert batches(tail) == 256, tail
        changed = long.replace('requires x < 100', 'requires x < 99')
        edit(PREFIX + changed + program(21, broken=True, prefix=''), error=b'cannot prove postcondition')


def remainders(fire):
    # Optional lowering can choose either comparison or retain division.
    # Both the checked objects and a mandatory divisor failure must match.
    def code(limit, guard='y > 0'):
        return PREFIX + (f'def main(x: u64, y: u64) : u64 requires {guard} && x < {limit}\n'
                '  := let a := x % y; let b := a % y; let c := b % y; c % y\n')
    with session(fire, 'build', 3, code(27), '--target', 'linux-x64', library=True) as edit:
        edit(code(27))
        batches(edit(code(95)))
        edit(code(156, 'y >= 0'), error=b'cannot prove divisor is nonzero')
        edit(code(156, 'y > 160'))


def first_bit_vector(fire):
    # Simulate an inherited integer GAVE_UP with no cached BV verdict.
    # No request was sent for this hit, so the helper needs no proofTell.
    live = fire.parent / 'bootstrap/live'
    ask, = (line for line in (live / 'queries.fire').read_text().splitlines()
            if line.startswith('def proofAsk('))
    head, body = ask.split(':=', 1)
    (live / 'fault.fire').write_text(
        head + ':=if ce(529)!=0&&ce(509)!=0&&m=300000&&sys_fire_batch_ready()!=0 then 1 else ' + body + '\n')
    with session(fire, 'check', 3, program(3)) as edit:
        edit(program(3))
        batches(edit(program(140)))
        edit(program(285, broken=True), error=b'cannot prove postcondition')


def disabled(fire):
    # A single process, or disabling proof workers, must leave the ordinary
    # solver in charge even with a warm table and new obligations.
    settings = ((1, '1', '1'), (3, '0', '1'), (3, '1', '0'))
    for i, (jobs, proofs, batch) in enumerate(settings):
        with patch.dict(os.environ, FIRE_LIVE_PROOFS=proofs, FIRE_LIVE_BATCH=batch):
            with session(fire, 'check', jobs, program(3)) as edit:
                edit(program(3))
                changed = edit(program(400 + i))
                assert counts(PROOFS, changed)[1] > 0, changed
                assert counts(BATCH, changed) == IDLE, changed
                edit(program(600, broken=True), error=b'cannot prove postcondition')


def faults(fire, override, *, worker_exit):
    # Override the resident compiler only. The reference compiler and the
    # parent's postconditions stay intact. Even a valid earlier answer from
    # the same worker cannot vouch for a different final query.
    (fire.parent / 'bootstrap/live/fault.fire').write_text(override)
    # Compare the resident verdict directly. The driver's verification
    # mode would itself abort on a false positive before session sees it.
    with patch.dict(os.environ, FIRE_CACHE_VERIFY='0'), session(fire, 'check', 3, program(3)) as edit:
        edit(program(3))
        batches(edit(program(140)), worker_exit=worker_exit)
        edit(program(285, broken=True), error=b'cannot prove postcondition')
        edit(program(285))
        no_work(edit(program(285)))


def main():
    if sys.platform not in ('darwin', 'linux'):
        print('SKIP resident proof workers require macOS or Linux')
        return
    with tempfile.TemporaryDirectory(prefix='fire-batch-') as tmp, patch.dict(
            os.environ, FIRE_LIVE_BATCH='1', FIRE_LIVE_BATCH_STATS='1',
            FIRE_LIVE_PROOFS='1', FIRE_LIVE_PROOF_STATS='1', FIRE_CACHE_VERIFY='1'):
        def fresh(name):
            return driver(ROOT, Path(tmp) / name / 'tree')

        for target, jobs in (('linux-x64', 2), ('macos-arm64', 3), ('windows-x64', 4)):
            exercise(fresh(target), target, jobs)
        boundaries(fresh('boundaries'))
        remainders(fresh('remainder'))
        first_bit_vector(fresh('bit-vector'))
        disabled(fresh('disabled'))
        faults(fresh('exit'), 'def wDone():=sys__exit(1)\n', worker_exit=True)
        divergent = ('def smGoal(e,a):=let b:=bE();'
                     'let c:=if ce(8)=0&&e5(e)=0 then a2("true")else aD(e);bD(b,e,a)\n')
        faults(fresh('divergent'), divergent, worker_exit=False)
    print('Resident proof batches, serial fallback and worker fault checks passed.')


if __name__ == '__main__':
    main()
