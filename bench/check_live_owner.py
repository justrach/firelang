#!/usr/bin/env python3
"""Exercise requirement checks in speculative batches, including failures."""
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

from build_edits import ROOT, driver
from check_function_cache import PROOFS
from check_live_batch import PREFIX, batches
from check_live_share import STATS
from check_resident import counts, reused, session


COUNT = 40
COLD = PREFIX + 'def main() : u64 := stable(1)\n'


def version(offset, *, impossible=False, broken=False):
    # A cached prefix, then an integer miss, then interleaved satisfiability
    # and postcondition checks. The last guard is the mutation target.
    src = PREFIX + f'def start(x: u64) : u64 ensures result <= {offset} := {offset}\n'
    for i in range(COUNT):
        bound = offset + i
        extra = f' && x >= {bound}' if impossible and i == COUNT - 1 else ''
        body = '1' if broken and i == COUNT - 1 else 'x'
        src += (f'def item{i}(x: u64) : u64 requires x < {bound}{extra} '
                f'ensures result = x := {body}\n')
    return src + 'def main() : u64 := item0(1)\n'


def exercise(fire, target, *, worker_exit=False):
    if worker_exit:
        (fire.parent / 'bootstrap/live/fault.fire').write_text('def wDone():=sys__exit(1)\n')
    elif target == 'linux-x64':
        # The parent can finish before a non-owner finishes its last
        # speculative solve. In the two count probes only, drain replies
        # before sampling. Batch owners publish groups 1..256, so waiting
        # for group zero reads through EOF when all writers have exited.
        (fire.parent / 'bootstrap/live/count.fire').write_text(
            'def liveProofStats():=if ce(530)!=0&&ce(304)=3 then wW(0)else 0\n')
    with session(fire, 'build', 4, COLD, '--target', target, library=True) as edit:
        edit(COLD)
        log = edit(version(100))
        batches(log, worker_exit=worker_exit)
        reused(edit(version(100)))
        edit(version(200, impossible=True), error=b'no input satisfies these requirements')
        edit(version(300, broken=True), error=b'cannot prove postcondition')
        edit(version(400))
        # The first miss can be a bit-vector question before any integer
        # claim exists. Only the parent can issue the final diagnostic.
        edit(PREFIX + 'def main(x: u64) : u64 requires x < 7 && x >= 7 := x\n',
             error=b'no input satisfies these requirements')
        edit(version(500))
        return counts(PROOFS, log), counts(STATS, log)[1]


def main():
    if sys.platform not in ('darwin', 'linux'):
        print('SKIP resident proof workers require macOS or Linux')
        return
    with tempfile.TemporaryDirectory(prefix='fire-owner-') as tmp, patch.dict(
            os.environ, FIRE_LIVE_BATCH='1', FIRE_LIVE_BATCH_STATS='1', FIRE_LIVE_PROOFS='1',
            FIRE_LIVE_OWNER='1', FIRE_LIVE_QUEUE='0', FIRE_LIVE_SHARE='1', FIRE_LIVE_SHARE_STATS='1',
            FIRE_LIVE_KEYS='1', FIRE_LIVE_SLICE='1', FIRE_CACHE_VERIFY='0'):
        def fresh(name):
            return driver(ROOT, Path(tmp) / name / 'tree')

        for target in ('linux-x64', 'macos-arm64', 'windows-x64'):
            checks, worker_calls = exercise(fresh(target), target)
            if target == 'linux-x64':
                with patch.dict(os.environ, FIRE_LIVE_OWNER='0'):
                    baseline, all_calls = exercise(fresh('baseline'), target)
                # The 40 uncached requirements each have one owner. The
                # three other workers previously solved them as well.
                observed = checks, baseline, worker_calls, all_calls
                assert checks == baseline and worker_calls == checks[1], observed
                assert all_calls == worker_calls + 3 * COUNT, observed
                print(f'Worker solves with ownership {worker_calls}, without {all_calls}.')
        exercise(fresh('exit'), 'linux-x64', worker_exit=True)
    print('Resident requirement checks, owner-only evaluation, mutations and worker fallback passed.')


if __name__ == '__main__':
    main()
