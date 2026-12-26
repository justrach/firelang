#!/usr/bin/env python3
"""Compare resident SMT slices with full fresh builds, including failing edits.

The shared session checks complete object bytes and error messages, and
verifies that a failed build leaves the last good object untouched.
"""
import os
from pathlib import Path
import re
import sys
import tempfile
from unittest.mock import patch

from build_edits import ROOT, driver
from check_live_parallel import BROKEN, FIRST, STATS as WORKERS
from check_resident import counts, reused, session

SLICE = re.compile(rb'^resident slice: enabled=(\d+) original=(\d+) sent=(\d+)\n', re.MULTILINE)

# The first query precedes all user definitions. The literal declarations
# and length constraints are global, so only duplicate groups can be omitted.
LITERALS = '''theorem simple() : 2 < 3 := by decide
def measure(b: Bytes) : u64 := byteLen(b)
def main() : u64 :=
  if measure(lit("red")) = measure(lit("tan")) then measure(lit("sky")) else measure(lit("run"))
'''
LENGTHS = '''def measure(b: Bytes) : u64 := byteLen(b)
def left() : u64 := measure(lit("red"))
def right() : u64 := measure(lit("tan"))
def alt() : u64 := measure(lit("chart"))
def unused() : u64 := measure(lit("sky"))
theorem pause() : 5 < 7 := by decide
theorem seen() : right() = 3 := by decide
def main() : u64 ensures result = 8 := left() + alt()
'''
DISTINCT = '''def head(b: Bytes) : u64 := if byteLen(b) > 0 then byteGet(b, 0) else 0
theorem blend() : head(lit("red")) = head(lit("tan")) := by decide
def main() : u64 := 0
'''
CHAIN = '''def leaf() : u64 := 7
def middle() : u64 := leaf()
def top() : u64 := middle()
def unused() : u64 := 120
theorem one() : 3 < 5 := by decide
theorem later() : top() = 7 := by decide
theorem both() : Bit.xor(top(), 7) = 0 := by decide
def main() : u64 := top()
'''


def reduced(log):
    enabled, original, sent = counts(SLICE, log)
    assert enabled == 1 and 0 < sent < original, log


def exercise(fire, target, jobs):
    with session(fire, 'build', jobs, LITERALS, '--target', target, library=True) as edit:
        reduced(edit(LITERALS))
        # Force a new query. With all lengths different each group needs
        # its own witness, even though the query refers to none of them.
        unique = (LITERALS.replace('2 < 3', '9 < 10').replace('tan', 'teal')
                  .replace('sky', 'paper').replace('run', 'ribbon'))
        log = edit(unique)
        enabled, original, sent = counts(SLICE, log)
        assert enabled == 1 and original == sent and sent > 0, log

        # Observe a previous duplicate, then split its group. Equal lengths
        # cannot imply that the first bytes of two literals are equal.
        reduced(edit(LENGTHS))
        edit(DISTINCT, error=b'cannot prove theorem')
        edit(LENGTHS.replace('"tan"', '"tans"'), error=b'cannot prove theorem')
        longer = LENGTHS.replace('"red"', '"red!"')
        edit(longer, error=b'cannot prove postcondition')
        edit(longer.replace('result = 8', 'result = 9'))
        edit(LENGTHS)

        # The unrelated first theorem can defer all three definitions.
        # A later integer query needs the full chain, then xor forces BV.
        reduced(edit(CHAIN))
        reused(edit(CHAIN))
        changed = CHAIN.replace(':= 7', ':= 9')
        edit(changed, error=b'cannot prove theorem')
        edit(changed.replace('top() = 7', 'top() = 9'), error=b'cannot prove theorem')
        edit(CHAIN.replace('7', '9'))
        edit(CHAIN)

        if jobs > 1:
            parallel = edit(FIRST)
            reduced(parallel)
            assert counts(WORKERS, parallel)[2] > 0, parallel
            edit(BROKEN, error=b'cannot prove postcondition')
            reused(edit(FIRST))


def main():
    if sys.platform not in ('darwin', 'linux'):
        print('SKIP resident slicing requires macOS or Linux')
        return
    with tempfile.TemporaryDirectory(prefix='fire-slice-') as tmp, patch.dict(
            os.environ, FIRE_LIVE_SLICE='1', FIRE_LIVE_SLICE_STATS='1', FIRE_CACHE_VERIFY='1'):
        for jobs in (1, 4):
            enabled = '1' if jobs > 1 else '0'
            with patch.dict(os.environ, FIRE_LIVE_KEYS=enabled, FIRE_LIVE_PROOFS=enabled,
                            FIRE_LIVE_PROOF_STATS=enabled, FIRE_LIVE_SOLVER=enabled):
                for target in ('linux-x64', 'macos-arm64', 'windows-x64'):
                    # Each policy and target must actually ask the solver.
                    fire = driver(ROOT, Path(tmp) / str(jobs) / target / 'tree')
                    exercise(fire, target, jobs)
    print('Resident SMT slicing, literal witnesses and dependency mutations match fresh builds.')


if __name__ == '__main__':
    main()
