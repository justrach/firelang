#!/usr/bin/env python3
"""Check resident proof snapshots, including worker failure and divergence.

session compares the entire object or the diagnostic with a fresh compiler
and checks that an invalid edit preserves the previous output. No timings.
"""
import os
from pathlib import Path
import re
import sys
import tempfile
from unittest.mock import patch

from build_edits import ROOT, driver
from check_front_cache import bump
from check_resident import counts, session

STATS = re.compile(rb'^parallel proofs: snapshot=(\d+) first_group=(\d+) reused=(\d+)\n', re.MULTILINE)
MAIN = 'def main() : u64 := bump8(10, 1 < 2)\n'
PREFIX = ''.join(bump(i) for i in range(1, 81))
FIRST = PREFIX + MAIN
EXTENDED = PREFIX + ''.join(bump(i) for i in range(101, 201)) + MAIN
BROKEN = PREFIX + ''.join(bump(i) for i in range(301, 401)).replace('x + 400;', 'x + 401;') + MAIN


def snapshots(fire, target):
    with session(fire, 'build', 4, FIRST, '--target', target, library=True) as edit:
        cold = edit(FIRST)
        snapshot, group, reused = counts(STATS, cold)
        assert snapshot == 1 and group > 1 and reused > 0, cold
        hot = edit(FIRST)
        assert counts(STATS, hot) == (0, 0, 0), hot
        # The first 80 declarations and their obligations have been checked.
        changed = edit(EXTENDED)
        snapshot, group, reused = counts(STATS, changed)
        assert snapshot == 81 and group > 81 * 256 // 182 + 1 and reused > 0, changed
        edit(BROKEN, error=b'cannot prove postcondition')
        edit(EXTENDED)

    # With no parallel work requested the ordinary path must still run.
    with session(fire, 'check', 1, FIRST) as edit:
        assert not STATS.search(edit(FIRST))
    with patch.dict(os.environ, FIRE_LIVE_PROOFS='0'), session(fire, 'check', 4, FIRST) as edit:
        assert not STATS.search(edit(FIRST))


def faults(fire):
    # Override only the resident workers, leaving the independent reference
    # compiler and the parent's proof construction intact.
    fault = fire.parent / 'bootstrap/live/fault.fire'
    fault.write_text('def wDone():=sys__exit(1)\n')
    with session(fire, 'check', 4, FIRST) as edit:
        log = edit(FIRST)
        snapshot, group, reused = counts(STATS, log)
        assert snapshot == 1 and group > 1 and reused == 0, log
        edit(BROKEN, error=b'cannot prove postcondition')

    # A worker records a proof of true instead of the actual postcondition.
    # The unchanged query-text check must reject that answer, even late in
    # a run where earlier records from that worker have been consumed.
    fault.write_text('def smGoal(e,a):=let b:=bE();let c:=if ce(304)=1 then a2("true")else aD(e);bD(b,e,a)\n')
    with session(fire, 'check', 4, FIRST) as edit:
        log = edit(FIRST)
        assert counts(STATS, log)[2] > 0, log
        edit(BROKEN, error=b'cannot prove postcondition')
        edit(EXTENDED)


def main():
    if sys.platform not in ('darwin', 'linux'):
        print('SKIP resident proof workers require macOS or Linux')
        return
    with patch.dict(os.environ, FIRE_LIVE_PROOFS='1', FIRE_LIVE_PROOF_STATS='1', FIRE_CACHE_VERIFY='1'):
        for target in ('linux-x64', 'macos-arm64', 'windows-x64'):
            with tempfile.TemporaryDirectory(prefix='fire-par-') as tmp:
                snapshots(driver(ROOT, Path(tmp) / 'tree'), target)
        with tempfile.TemporaryDirectory(prefix='fire-workers-') as tmp:
            faults(driver(ROOT, Path(tmp) / 'tree'))
    print('Resident proof snapshots, worker results and fallbacks match fresh builds.')


if __name__ == '__main__':
    main()
