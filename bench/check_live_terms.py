#!/usr/bin/env python3
"""Compare resident proof terms and batched writes with the original emitter."""
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from unittest.mock import patch

from build_edits import ROOT, driver
from check_resident import counts, session


LOCAL = re.compile(rb'^resident terms: local=(\d+)\n', re.MULTILINE)
PROGRAM = '''def left(x: u64, y: u64) : u64 requires x < y ensures result = x :=
  let z := x; let x := y; if x > z then z else x
def right(a: u64, b: u64) : u64 requires a < b ensures result = a :=
  let c := a; let a := b; if a > c then c else a
def main() : u64 := right(3, 8)
'''


def correctness(fire, target):
    with session(fire, 'build', 1, PROGRAM, '--target', target, library=True) as edit:
        cold = edit(PROGRAM)
        assert counts(LOCAL, cold)[0] > 0, cold
        edit(PROGRAM)
        moved = '-- moved declaration offsets\n' + PROGRAM
        edit(moved)
        # Same expression shape, different binding and therefore a different verdict.
        edit(moved.replace('then c else a', 'then a else c'), error=b'cannot prove postcondition')
        edit(moved.replace('result = a', 'result = b'), error=b'cannot prove postcondition')
        edit(moved)
        edit(moved.replace('right(3, 8)', 'right(8, 3)'), error=b'cannot prove call requirement')
        edit(PROGRAM)
    with patch.dict(os.environ, FIRE_LIVE_TERMS='0'):
        with session(fire, 'check', 1, PROGRAM) as edit:
            assert not LOCAL.search(edit(PROGRAM))


# Shake a small caller of the original Fire primitives. Capture bytes,
# return values, cursor movement and the error at the 8 MiB proof limit.
PROBE = '''
def item(s,n):=let start:=ce(151);let ptr:=a2(s);
let a:=sM(58)+smN(ptr-ce(150)-start)+sM(58);
let last:=aV(s,n);let tag:=sM(58)+smN(last)+sM(58);
let end:=smN(n);let z:=sM(58)+smN(end);sM(10)
def main(a,b):=let init:=rtSetRoot(neB(67108864));let text:=put(150,neB(8388640))+On(522);
let one:=item("",0)+item("~",10)+item("~~",99)+item("(~) ",100);
let two:=item("x~y~z~",18446744073709551615)+item("v",10000000000000);
let out:=sys_write(1,ce(150),ce(151));
let begin:=put(151,8388608-13);let edge:=a2("~");
if edge!=ce(150)+8388608||ce(151)!=8388608 then 2 else
if a=1 then 0 else let failure:=smN(1);3
'''

# Supply only the host declarations needed to compile the actual terms.h.
HOST = '''
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static struct { uint64_t proved; } *front;
static void *live_shared(size_t n) { return calloc(1, n); }
#include "terms.h"
'''


def bytes_and_limits(folder):
    boot = ROOT / 'bootstrap'
    program = folder / 'probe.fire'
    program.write_text(PROBE)
    host = folder / 'terms.c'
    host.write_text(HOST)
    results = []
    for batched in (False, True):
        extra = [boot / 'live/write_terms.fire'] if batched else []
        source = subprocess.check_output(['awk', '-f', boot / 'try/shake.awk', program,
                                          *extra, *sorted(boot.glob('*.fire'))])
        obj = folder / 'probe.o'
        obj.write_bytes(subprocess.check_output([ROOT / '.fire-build/firec', '--system'],
                                                input=source, timeout=30))
        exe = folder / 'probe'
        subprocess.run([os.environ.get('CC', 'cc'), '-O2', '-I', boot / 'live',
                        host, obj, '-o', exe], check=True, timeout=30)
        ok = subprocess.run([exe], capture_output=True, check=True, timeout=10)
        bad = subprocess.run([exe, 'overflow'], capture_output=True, timeout=10)
        assert bad.returncode == 1 and b'proof query too large' in bad.stderr, bad
        assert b'18446744073709551615' in ok.stdout
        results.append((ok.stdout, ok.stderr, bad.stdout, bad.stderr))
    assert results[0] == results[1], results


def main():
    if sys.platform not in ('darwin', 'linux'):
        print('SKIP resident proof terms require macOS or Linux')
        return
    os.environ.update(FIRE_LIVE_TERMS='1', FIRE_LIVE_TERM_STATS='1', FIRE_CACHE_VERIFY='1')
    with tempfile.TemporaryDirectory(prefix='fire-terms-') as tmp:
        root = Path(tmp)
        bytes_and_limits(root)
        fire = driver(ROOT, root / 'tree')
        for target in ('macos-arm64', 'linux-x64', 'windows-x64'):
            correctness(fire, target)
    print('Resident terms, scoped templates, batched proof text and limits passed.')


if __name__ == '__main__':
    main()
