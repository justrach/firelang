#!/usr/bin/env python3
"""Compare resident name and scope traversal with ordinary compilation."""
import os
from pathlib import Path
import sys
import tempfile

from build_edits import ROOT, driver
from resident_profile import overlay
from check_resident import session


# qaaa and qaqn both land in bucket 486 of the 509-bucket declaration
# table. The full spellings and the current scope decide all lookups.
COLLISION = '''def qaaa(x: u64) : u64 := x
def qaqn(x: u64) : u64 := x / 2
def min(x: u64, y: u64) : u64 := x
def nested(outer: u64, flag: bool) : u64 :=
  let keep := outer; let outer := flag; if outer then qaaa(keep) else qaqn(keep)
theorem shadow() : min(8, 2) = 8 && std.min(8, 2) = 2 := by decide
theorem distinct() : nested(10, false) = 5 && nested(10, true) = 10 := by decide
def main() : u64 := nested(24, true)
'''

# The case-sensitive operators differ in a single character. Check
# multiple positions in the six-way literal dispatch and bit flag tables.
OPS = '''def mix(x: u64) : u64 := Bit.shl(Bit.xor(x, 3), 1)
theorem checkMix() : mix(7) = 8 := by decide
def flags() : u64 := Io.O_NOFOLLOW +% Io.O_CLOEXEC
def main() : u64 := Bit.or(flags(), mix(15))
'''


def differential(fire, target):
    with session(fire, 'build', 1, COLLISION, '--target', target, library=True) as edit:
        edit(COLLISION)
        edit(COLLISION.replace('qaaa(keep)', 'qaqn(keep)'), error=b'cannot prove theorem')
        edit(COLLISION.replace('qaqn(keep)', 'qaqm(keep)'), error=b'unknown function')
        edit(COLLISION.replace('let outer := flag', 'let outer := keep'), error=b'expected bool')
        edit(COLLISION.replace('std.min(8, 2)', 'min(8, 2)'), error=b'cannot prove theorem')
        edit(COLLISION.replace('def qaqn', 'def qaaa'), error=b'duplicate declaration')
        edit(COLLISION)
        edit(OPS)
        edit(OPS.replace('Bit.shl', 'Bit.shr'), error=b'cannot prove theorem')
        edit(OPS.replace('Bit.xor', 'Bit.Xor'), error=b'unknown function')
        edit(OPS.replace('Io.O_NOFOLLOW', 'Io.O_DIRECTORY'))
        edit(OPS)
        edit(COLLISION)


def main():
    if sys.platform not in ('darwin', 'linux'):
        print('SKIP resident checking requires macOS or Linux')
        return
    os.environ['FIRE_CACHE_VERIFY'] = '1'
    with tempfile.TemporaryDirectory(prefix='fire-lookup-') as tmp:
        fire = driver(ROOT, Path(tmp) / 'tree')
        overlay('front', fire.parent / 'bootstrap/live')
        for target in ('macos-arm64', 'linux-x64', 'windows-x64'):
            differential(fire, target)
    print('Resident aliases, shadowing, literal dispatch and collision checks passed.')


if __name__ == '__main__':
    main()
