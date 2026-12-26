#!/usr/bin/env python3
"""Check the actual worker dispatch bytes, including the resident wakeup.

The process writing the claims must be able to finish before anyone reads
the pipe. Drain it in the test so that an oversized dispatch fails by size
even on a machine with large pipes. Replies stay on a separate channel.
"""
import argparse
import os
from pathlib import Path
import re
import struct
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]

# Reuse the compiler's worker record layout with stdin for the claims
# and stdout for either the claims or the 16-byte completion records.
# Seed the scratch word with nonzero high bytes to catch wide loads.
# Asking for 257 completes the final owned group, then wIn exits at EOF.
PROBE = """
def claimWalk(g,live):=
if g>257 then 2 else
let step:=if live=0 then wNext(g)else liveClaim(g);
if ce(304)!=1||ce(306)!=g then 3 else claimWalk(g+1,live)

def main(argc,argv):=
let init:=rtSetRoot(neB(67108864));
let f:=neB(4096);
let io:=sB(f,4,1)+sB(f,12,1)+rtStore(f+16,65535);
let start:=sys_atoi(rtLoad(argv+8));
if argc=2 then
(let sent:=wCl(f,start);let closed:=sys_write(1,"!",1);0)
else
let worker:=put(302,f)+put(301,17)+put(304,2);
let wake:=if sys_atoi(rtLoad(argv+24))=1 then wIn(f)else 0;
claimWalk(start,sys_atoi(rtLoad(argv+16)))
"""


def build_probe(compiler, work, source, name):
    obj = work / (name + '.o')
    exe = work / name
    with obj.open('wb') as output:
        subprocess.run([compiler, '--system'], input=source.encode(), stdout=output, check=True, timeout=120)
    subprocess.run(['sh', ROOT / 'bootstrap/link.sh', 'compiler', obj, exe], check=True, timeout=60)
    return exe


def check_claims(compiler, work):
    source = ''.join(line for path in sorted((ROOT / 'bootstrap').glob('*.fire'))
                     for line in path.read_text().splitlines(True) if not line.lstrip().startswith('--'))
    batch = (ROOT / 'bootstrap/live/batch.fire').read_text()
    claim = re.search(r'(?ms)^def liveClaim\(.*?(?=^def |\Z)', batch)
    assert claim and source.count('def main(') == 1
    source = source.replace('def main(', 'def originalMain(') + '\n' + claim[0] + PROBE
    probe = build_probe(compiler, work, source, 'claim-probe')

    for first in (0, 1, 2, 127, 128, 129, 255, 256, 257):
        wire = subprocess.check_output([probe, str(first)], timeout=10)
        expected = bytes((group - 1) % 256 for group in range(first, 257))
        assert len(wire) <= 512, f'group {first}: {len(wire)} bytes can block a 512-byte pipe'
        assert wire == expected, f'group {first}: expected {len(expected)} claim bytes, got {wire[:12]!r}'
        # Zero is used only for batch wakeup. A deferred worker can
        # instead consume a real starting group as its wakeup.
        for wake in ((1,) if first == 0 else (0, 1) if first < 257 else (0,)):
            start = first + wake
            replies = b''.join(struct.pack('=QQ', g, 17 + 2 * (g - start)) for g in range(start, 257))
            for live in (0, 1):
                got = subprocess.check_output([probe, str(start), str(live), str(wake)], input=wire, timeout=10)
                assert got == replies, f'first={first} wake={wake} live={live}: {len(got)} reply bytes'

    # Restore the original wide claim stream in a disposable compiler only.
    # It must be too large even with no wakeup. Never depend on a real hang.
    old = 'def wCl(f,i):=let a:=rtStore(f+16,i);if i>256 then sys_P_close(rtWord(f+4))else let b:=sys_write(rtWord(f+4),f+16,8);wCl(f,i+1)\n'
    mutant, count = re.subn(r'(?ms)^def wCl\(.*?(?=^def )', old, source)
    assert count == 1
    wide = build_probe(compiler, work, mutant, 'word-claims')
    for first in (0, 1):
        data = subprocess.check_output([wide, str(first)], timeout=10)
        assert len(data) == 8 * (257 - first) > 512
    print('PASS: groups 1..256 round-trip through both readers, up to 257 bytes with wakeup; old claims exceed 512 bytes')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--compiler', type=Path, default=ROOT / '.fire-build/firec')
    args = parser.parse_args()
    if os.name == 'nt':
        print('SKIP: Windows proves in one process')
        return
    with tempfile.TemporaryDirectory(prefix='fire-claims-') as folder:
        check_claims(args.compiler.resolve(), Path(folder))


if __name__ == '__main__':
    main()
