#!/usr/bin/env python3
"""Compare relocated declarations with fresh compiler objects and diagnostics."""
import os
from pathlib import Path
import re
import sys
import tempfile
from unittest.mock import patch

from build_edits import ROOT, driver
from check_front_cache import BUFFER, LITERALS, SERIES, bump, custom_errors, dependencies
from check_resident import counts, session
from resident_profile import overlay

SCAN = re.compile(rb'^resident reparse: hits=(\d+) shifted=(\d+)\n', re.MULTILINE)


def shifted(log):
    hits, moved = counts(SCAN, log)
    assert hits >= moved > 0, log


def relocate(edit):
    assert counts(SCAN, edit(SERIES)) == (0, 0)
    shifted(edit('-- heading\n' + SERIES))
    shifted(edit(bump(31) + SERIES))
    shifted(edit(SERIES))
    edit(bump(31) + SERIES.replace('x + 8', 'x + 9'), error=b'cannot prove postcondition')
    edit(bump(31) + SERIES.replace('x + 8', 'x - 8'),
         error=b'cannot prove subtraction stays nonnegative')
    edit(bump(31) + SERIES.replace('x + 8', 'a + 8'), error=b'unknown variable')
    edit(SERIES.replace('def main', 'deff main'), error=b"expected 'def'")
    shifted(edit(bump(32) + SERIES))

    # Appending a continuation changes the last user declaration's
    # lookahead, even with the same standard library following it.
    shifted(edit(SERIES + ' + 1\n'))
    shifted(edit('-- restored\n' + SERIES))
    edit(SERIES + ' + missing\n', error=b'unknown variable')

    # Move the final literal both ways relative to a preceding literal.
    edit(LITERALS)
    shifted(edit(LITERALS.replace('A\\nB', 'A longer text')))
    shifted(edit(LITERALS))
    # A changed forward declaration invalidates the old query, even when
    # both the source and arena positions of its caller move.
    edit(BUFFER)
    edit(bump(33) + BUFFER.replace('change(b: ByteBuf) : ByteBuf := b',
                                  'change(b: ByteBuf) : u64 := 0')
         .replace('second(b: ByteBuf) : u64 := 0', 'second(b: ByteBuf) : ByteBuf := b'))
    edit(BUFFER)
    dependencies(edit)
    custom_errors(edit)


def end_of_input(edit, library):
    # The driver appends #std and the library. Change its private copy so
    # these edits reach the true end of the parser input.
    original = library.read_bytes()
    tail = b'\ndef lastDeclaration(x: u64) : u64 := x   \n    \n'
    try:
        library.write_bytes(tail)
        edit(SERIES)
        library.write_bytes(tail + b' + missing\n')
        edit(SERIES, error=b'unknown variable')  # prefix candidate
        edit(bump(34) + SERIES, error=b'unknown variable')  # relocated candidate
        library.write_bytes(tail)
        shifted(edit(bump(34) + SERIES))
    finally:
        library.write_bytes(original)


def main():
    if sys.platform not in ('darwin', 'linux'):
        print('SKIP resident sessions require macOS or Linux')
        return
    with tempfile.TemporaryDirectory(prefix='fire-replay-') as tmp:
        fire = driver(ROOT, Path(tmp) / 'tree')
        overlay('front-arena', fire.parent / 'bootstrap/live')
        with patch.dict(os.environ, FIRE_LIVE_REPARSE='1', FIRE_LIVE_REPARSE_STATS='1'):
            for target in ('linux-x64', 'macos-arm64', 'windows-x64'):
                with session(fire, 'build', 1, SERIES, '--target', target, library=True) as edit:
                    relocate(edit)
                    end_of_input(edit, fire.parent / 'std/std.fire')
    print('Resident declaration replay matches fresh runs across source and arena shifts.')


if __name__ == '__main__':
    main()
