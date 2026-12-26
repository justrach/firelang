#!/usr/bin/env python3
"""Check token records, scanner effects, checkpoint reads and executable bytes."""
import os
from pathlib import Path
import random
import re
import subprocess
import sys
import tempfile

from build_edits import ROOT, driver
from check_front_cache import BUFFER, SERIES
from resident_profile import overlay
from check_resident import session

# Expose the actual Fire lexer before and after the override. Read through
# Be, including EOF, and disclose cursor, arena, operator and highest read.
# Scan mode instead discloses the ByteBuf declaration list and final state.
PROBE = '''
def emitWord(k):=let z:=put(900,k);sys_write(1,rtRoot()+7200,8)
def tokenLoop():=
let t:=ce(50);let z:=emitWord(ce(1))+emitWord(t)+emitWord(ce(t))+emitWord(e1(t))+emitWord(e2(t))+emitWord(ce(51))+emitWord(ce(52))+emitWord(ce(500));
let b:=emitWord(if pKe(t)then 1 else 0)+emitWord(if stWo(t)then 1 else 0)+emitWord(if Se(t)then 1 else 0);
if e2(t)=0 then 0 else let next:=Be();tokenLoop()
def main(a,b):=
let z:=rtSetRoot(neB(67108864));let u:=jA(1,1024,4,if a=3 then 1 else 0);
let d:=put(2,neB(1048577));let f:=put(3,reSo(d,0,1048576));let y:=On(500);
if a=1 then(let x:=stFinds(0);let l:=ce(343);let k:=emitWord(ce(1))+emitWord(ce(52))+emitWord(ce(500))+emitWord(l);if l=0 then 0 else let m:=sys_write(1,rtRoot()+l*8,(8388608-l)*8);0)
else let w:=put(50,leN(0));tokenLoop()
'''
# No controller snapshot is available in this standalone probe. Set the
# checkpoint distance explicitly so a run also crosses scan boundaries.
SCAN = '''
def scanBoundary(i):=let k:=emitWord(i)+emitWord(ce(500))+emitWord(ce(343));let n:=put(501,i+4096);i
'''
HARNESS = '''
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
enum { INPUT_LIMIT = 1114113 };
static struct { uint64_t parsed; } *front;
static void *live_shared(size_t n) { return calloc(1,n); }
#include "parse.h"
'''


def compile_probe(work, name, source):
    boot = ROOT / 'bootstrap'
    main = work / f'{name}.fire'
    main.write_text(PROBE + SCAN + source)
    shaken = subprocess.check_output(['awk', '-f', boot / 'try/shake.awk', main, *sorted(boot.glob('*.fire'))])
    obj = work / f'{name}.o'
    obj.write_bytes(subprocess.check_output([ROOT / '.fire-build/firec', '--system'], input=shaken, timeout=30))
    host = work / 'lexer.c'
    host.write_text(HARNESS)
    program = work / name
    subprocess.run([os.getenv('CC', 'cc'), '-std=c11', '-O2', '-I', boot / 'live', host, obj, '-o', program],
                   check=True, timeout=30)
    return program


def probe(work):
    # Use the lexical definitions from the candidate. The probe has a
    # single-purpose C host, so use original spelling lookups for both.
    live = (ROOT / 'bench/resident_variants/front.fire').read_text().split('-- Use the current source')[0]
    live += (ROOT / 'bootstrap/live/parse.fire').read_text()
    live = live.replace('sys_fire_parse_scan(rtRoot(),off)', 'scanBoundary(off)')
    # The reference retains read tracking but runs the original token,
    # keyword and statement scan functions with the same boundary checks.
    reference = '\n'.join(line for line in live.splitlines() if line.startswith(('def src(', 'def leTo(')))
    statement = (ROOT / 'bootstrap/stmt.fire').read_text().splitlines()
    original = next(line for line in statement if line.startswith('def stFinds('))
    reference += '\n' + original.replace('stFinds(i):=', 'stFinds(off):=let i:=if off<ce(501)then off else scanBoundary(off);')
    baseline = compile_probe(work, 'original', reference)
    candidate = compile_probe(work, 'resident', live)

    def compare(data, *args):
        def run(exe):
            p = subprocess.run([exe, *args], input=data, capture_output=True, timeout=10)
            return p.returncode, p.stdout, p.stderr
        expected = run(baseline)
        assert expected[0] in (0, 1), (args, data[:80], expected[0])
        result = run(candidate)
        assert expected == result, (args, data[:80], expected[0], result[0], expected[2][:100], result[2][:100])

    words = re.findall(r'"([^"]+)"', ' '.join(line for line in statement +
                       (ROOT / 'bootstrap/parse.fire').read_text().splitlines()
                       if line.startswith(('def pKe(', 'def stWo(', 'def Se('))))
    rng = random.Random(561)
    tokens = ('z Z z_0 3000 0x42 99_241 0x4_f "a" #eval #std := -> += -= *= /= %= +% -% *% +%= -%= *%= '
              '|| | && & ^ << >> != <= >= = == < > + - * / % ( ) , : ; ! @ . [ ] { } ≤ ≥ ≠ → ∧ ∨').split()
    tokens += words + [w + 'x' for w in words if w.isalpha()]
    source = ' '.join(tokens + rng.choices(tokens, k=4000)).encode()
    for tail in (b'v', b'12', b'!', b' =', b' -- comment', b' 0x', b' 4foo', b' 99_', b'\xc2\xa0xyz',
                 b" 'x'", b' "broken', b' \x00', b' \xff', b' // hidden', b' \x1cx\r\ny\t1'):
        compare(source + b' ' + tail, 'checked')
        compare(source + b' ' + tail, 'system', 'checked')
    for text in (source, BUFFER.encode(), b'let t := f"{f(1)}"; // def fake(a: ByteBuf):ByteBuf\n',
                 b'-- def fake(a: ByteBuf): ByteBuf\nfn p.g(a:ByteBuf):ByteBuf := a',
                 b'def bad() := 0x_', b'def a() := "bad\n'):
        compare(text)
    for n in range(4089, 4099):
        compare(b'z ' * 2044 + b' ' * (n - 4088) + BUFFER.encode() * 36)


def main():
    if sys.platform not in ('darwin', 'linux'):
        print('SKIP resident lexing requires macOS or Linux')
        return
    with tempfile.TemporaryDirectory(prefix='fire-lexer-') as tmp:
        work = Path(tmp)
        probe(work)
        fire = driver(ROOT, work / 'tree')
        overlay('front', fire.parent / 'bootstrap/live')
        for target in ('macos-arm64', 'linux-x64', 'windows-x64'):
            with session(fire, 'build', 1, SERIES, '--target', target, library=True) as edit:
                edit(SERIES)
                edit(SERIES.replace('<= 107', '≤ 107'))
                edit(SERIES.replace('<= 107', '< 107'), error=b'cannot prove postcondition')
                edit(SERIES.replace('x + 8', 'x + 8_'), error=b'invalid decimal integer')
                edit(SERIES.replace('bump8(', 'continue(', 1), error=b'reserved word')
                edit(SERIES)
                edit(BUFFER)
    print('Resident lexical records, prescan, lookahead, diagnostics and objects match fresh builds.')


if __name__ == '__main__':
    main()
